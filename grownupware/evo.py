"""Writing EVO panel settings: the EEPROM write command, which PAI does not have.

The packets follow Paradox's "EVO Upload/Download Protocol" (2007), except that the
confirmation has the control byte before the bus address, as in PAI's recorded read
replies. An EVO192 confirmed writes in this format.
"""

import asyncio
from contextlib import contextmanager
from itertools import chain
import logging

from construct import (
    BitsInteger,
    BitStruct,
    Bytes,
    Const,
    ConstructError,
    Default,
    ExprSymmetricAdapter,
    Flag,
    Int8ub,
    Int16ub,
    Nibble,
    Padding,
    RawCopy,
    Rebuild,
    Struct,
    obj_,
)
from paradox.hardware.common import PacketChecksum, PacketLength
from paradox.hardware.evo import parsers
from paradox.hardware.evo.panel import Panel_EVOBase

logger = logging.getLogger("grownupware")

WRITE = 0x6
ERROR = 0x7
MAX_WRITE = 64  # bytes in one packet
ZONE = parsers.DefinitionsParserMap["zone"]  # two bytes: type and area, then options

WriteEEPROM = Struct(
    "fields"
    / RawCopy(
        parsers.EvoEEPROMAddressAdapter(
            Struct(
                "po"
                / BitStruct("command" / Const(WRITE, Nibble), "block" / Default(Nibble, 0)),
                "packet_length" / Rebuild(Int8ub, lambda x: len(x.data) + 7),
                "control"
                / BitStruct(
                    "ram_access" / Default(Flag, False),
                    "_not_used" / Padding(5),
                    "_eeprom_address_bits" / Default(BitsInteger(2), 0),
                ),
                "bus_address" / Default(Int8ub, 0),  # the panel itself
                "address" / ExprSymmetricAdapter(Int16ub, obj_ & 0xFFFF),
                "data" / Bytes(lambda x: x.packet_length - 7),
            )
        )
    ),
    "checksum" / PacketChecksum(Bytes(1)),
)

WriteEEPROMResponse = Struct(
    "fields"
    / RawCopy(
        parsers.EvoEEPROMAddressAdapter(
            Struct(
                "po" / BitStruct("command" / Const(WRITE, Nibble), "status" / Nibble),
                "packet_length" / PacketLength(Int8ub),
                "control"
                / BitStruct(
                    "ram_access" / Flag,
                    "_not_used" / Padding(5),
                    "_eeprom_address_bits" / BitsInteger(2),
                ),
                "bus_address" / Int8ub,
                "address" / ExprSymmetricAdapter(Int16ub, obj_ & 0xFFFF),
            )
        )
    ),
    "checksum" / PacketChecksum(Bytes(1)),
)


def is_evo(panel) -> bool:
    return isinstance(panel, Panel_EVOBase)


def zone_address(panel, zone_id: int) -> int:
    addresses = panel.mem_map["definitions"]["zone"]["addresses"]
    return list(chain.from_iterable(addresses))[zone_id - 1]


@contextmanager
def _write_replies(panel):
    """PAI drops the confirmation of a write as unknown: decode it meanwhile."""
    original = panel.parse_message

    def parse_message(message, direction="topanel"):
        if direction == "frompanel" and message and message[0] >> 4 == WRITE:
            try:
                return WriteEEPROMResponse.parse(message)
            except ConstructError as e:
                logger.warning("Bad reply to a write: %s", e)
                return None
        return original(message, direction)

    panel.parse_message = parse_message
    try:
        yield
    finally:
        del panel.parse_message


async def read_eeprom(alarm, address: int, length: int) -> bytes:
    def expected(message):
        value = message.fields.value
        return (
            value.po.command == 0x5
            and not value.control.ram_access
            and value.address == address
        )

    reply = await alarm.send_wait(
        parsers.ReadEEPROM,
        dict(address=address, length=length),
        reply_expected=expected,
    )
    data = bytes(reply.fields.value.data)
    if len(data) != length:
        raise RuntimeError("The panel sent a short reply")
    return data


async def write_eeprom(alarm, address: int, data: bytes) -> bytes:
    """Write panel settings, then read them back.

    Returns what the panel holds afterwards. Only that tells whether the write
    worked: a confirmation can get lost, and the panel can refuse.
    """
    last = address + len(data) - 1
    if not 1 <= len(data) <= MAX_WRITE:
        raise ValueError("A write is 1 to 64 bytes")
    if address < 0 or last > 0x3FFFF or address >> 16 != last >> 16:
        raise ValueError("EEPROM address out of range")

    def expected(message):
        value = message.fields.value
        return value.po.command == ERROR or (
            value.po.command == WRITE and value.address == address
        )

    with _write_replies(alarm.panel):
        try:
            reply = await alarm.send_wait(
                WriteEEPROM, dict(address=address, data=data), reply_expected=expected
            )
            if reply.fields.value.po.command != WRITE:
                logger.error("Write at 0x%05x: the panel sent an error", address)
        except asyncio.TimeoutError:
            logger.error("Write at 0x%05x: no confirmation", address)
    try:
        return await read_eeprom(alarm, address, len(data))
    except asyncio.TimeoutError:
        raise RuntimeError(
            "No answer after the write, so its result is unknown. "
            "Reconnect to see what the panel holds"
        ) from None
