"""EVO zone options, against a simulated EVO192 that answers with real packets."""

import asyncio

import pytest
from paradox.hardware import create_panel
from paradox.hardware.evo import parsers
from paradox.hardware.parsers import StartCommunicationResponse
from paradox.lib.utils import construct_free
from paradox.paradox import Paradox

from grownupware import evo
from grownupware.session import PanelSession, State

ZONE_2 = 0x01F2
ZONE_97 = 0x60B7  # the first zone of the second block
RECORD = b"\x11\x0a"  # entry delay 1, area 1, bypass and force enabled


def packet(text: str) -> bytes:
    raw = bytes.fromhex(text)
    return raw + bytes([sum(raw) & 0xFF])


class FakeEvo:
    """Paradox.send_wait and the panel's EEPROM behind it."""

    def __init__(self, panel):
        self.panel = panel
        self.memory = {}
        self.writes = []
        self.on_write = None  # replaces the confirmation of a write

    def put(self, address, data):
        for i, value in enumerate(data):
            self.memory[address + i] = value

    def get(self, address, length):
        return bytes(self.memory.get(address + i, 0) for i in range(length))

    async def send_wait(self, message_type=None, args=None, reply_expected=None, **_):
        raw = message_type.build(dict(fields=dict(value=args)))
        address = (raw[2] & 3) << 16 | raw[4] << 8 | raw[5]
        head = f"{raw[2]:02x}00{raw[4]:02x}{raw[5]:02x}"
        if raw[0] >> 4 == 5:
            data = self.get(address, raw[6])
            reply = packet(f"52{7 + len(data):02x}{head}{data.hex()}")
        else:
            data = raw[6:-1]
            self.writes.append((address, data))
            if self.on_write is not None:
                reply = self.on_write(address, data)
            else:
                self.put(address, data)
                reply = packet(f"6207{head}")
        message = self.panel.parse_message(reply, direction="frompanel")
        if message is None or not reply_expected(message):
            raise asyncio.TimeoutError()
        return message


@pytest.fixture
def fake():
    session = PanelSession()
    alarm = Paradox()
    reply = b"\x00\x00\x00\x00\x05" + b"\x00" * 31 + b"\x05"  # an EVO192
    alarm.panel = create_panel(alarm, StartCommunicationResponse.parse(reply))
    fake = FakeEvo(alarm.panel)
    alarm.send_wait = fake.send_wait
    session.alarm, session.state = alarm, State.CONNECTED
    zones = {}
    for zone, address in ((2, ZONE_2), (97, ZONE_97)):
        fake.put(address, RECORD)
        zones[zone] = dict(
            construct_free(evo.ZONE.parse(RECORD)),
            id=zone,
            key=f"Zone_{zone}",
            label=f"Zone {zone}",
        )
    alarm.storage.get_container("zone").deep_merge(zones)
    fake.session = session
    return fake


def set_options(fake, zone=2, **options):
    return asyncio.run(fake.session.set_zone_options(zone, options))


def options(fake, zone=2):
    return fake.session.container("zone")[zone]["options"]


def test_write_packets():
    def build(address, data):
        args = dict(address=address, data=data)
        return evo.WriteEEPROM.build(dict(fields=dict(value=args)))

    assert build(ZONE_2, RECORD) == packet("6009000001f2110a")
    # The example of Paradox's protocol document: 64 bytes at 0x0010
    assert build(0x10, bytes(64)) == packet("604700000010" + "00" * 64)
    # Address bits 17 and 16 are in the control byte
    assert build(0x2ABCD, RECORD) == packet("60090200abcd110a")


def test_every_zone_record_survives_decoding():
    for value in range(0x10000):
        raw = value.to_bytes(2, "big")
        assert evo.ZONE.build(evo.ZONE.parse(raw)) == raw


def test_option_changes_only_its_own_bit(fake, caplog):
    caplog.set_level("INFO", "grownupware")
    assert set_options(fake, stay_zone=True)
    assert "Zone 2 at 0x001f2: 110a -> 110e, the panel holds 110e" in caplog.text
    assert fake.session.container("zone")[2]["label"] == "Zone 2"
    assert fake.writes == [(ZONE_2, b"\x11\x0e")]
    assert fake.get(ZONE_2, 2) == b"\x11\x0e"
    assert options(fake)["stay_zone"] is True  # no reconnect needed
    assert options(fake)["force_zone"] is True


def test_alarm_type(fake):
    assert set_options(fake, alarm_type="silent_alarm")
    assert options(fake)["alarm_type"] == "silent_alarm"
    (_, data), = fake.writes
    assert evo.ZONE.parse(data).options.alarm_type == "silent_alarm"
    assert evo.ZONE.parse(data).options.force_zone


def test_zone_of_the_second_block(fake):
    assert set_options(fake, zone=97, stay_zone=True)
    assert fake.writes == [(ZONE_97, b"\x11\x0e")]


def test_nothing_is_written_without_a_change(fake):
    assert set_options(fake, stay_zone=False, force_zone=True)
    assert fake.writes == []


@pytest.mark.parametrize("raw", [b"\x11\x0b", b"\x12\x0a", b"\x41\x0a"])
def test_zone_changed_elsewhere_is_not_overwritten(fake, raw):
    fake.put(ZONE_2, raw)  # a keypad changed it after the connection
    with pytest.raises(RuntimeError, match="changed on the panel"):
        set_options(fake, stay_zone=True)
    assert fake.writes == []
    shown = fake.session.container("zone")[2]
    now = construct_free(evo.ZONE.parse(raw))
    assert {k: shown[k] for k in now} == now  # shown as it is now


def test_refused_by_the_panel(fake, caplog):
    fake.on_write = lambda address, data: packet("720400")
    assert not set_options(fake, stay_zone=True)
    assert "the panel sent an error" in caplog.text
    assert options(fake)["stay_zone"] is False


def test_read_back_differs(fake):
    fake.on_write = lambda address, data: packet("6207000001f2")  # but not stored
    assert not set_options(fake, stay_zone=True)
    assert options(fake)["stay_zone"] is False


def test_lost_confirmation_of_a_write_that_worked(fake):
    def store_but_confirm_another_address(address, data):
        fake.put(address, data)
        return packet("620700000010")

    fake.on_write = store_but_confirm_another_address
    assert set_options(fake, stay_zone=True)  # the read-back decides
    assert options(fake)["stay_zone"] is True


def test_no_answer_after_a_write(fake):
    def go_silent(address, data):
        fake.get = lambda address, length: b""
        raise asyncio.TimeoutError()

    fake.on_write = go_silent
    with pytest.raises(RuntimeError, match="short reply|unknown"):
        set_options(fake, stay_zone=True)


def test_unknown_option(fake):
    with pytest.raises(ValueError, match="stay_zoen"):
        set_options(fake, stay_zoen=True)
    assert fake.writes == []


@pytest.mark.parametrize("zone", [0, -1, 3, 193])
def test_unknown_zone(fake, zone):
    with pytest.raises(ValueError, match="Unknown zone"):
        set_options(fake, zone=zone, stay_zone=True)
    assert fake.writes == []


@pytest.mark.parametrize(
    "address, data",
    [
        (ZONE_2, b""),
        (ZONE_2, bytes(65)),
        (-1, RECORD),
        (0x0FFFF, RECORD),  # over the edge of a 64 KiB block
        (0x3FFFF, RECORD),
    ],
)
def test_bad_range_is_not_sent(fake, address, data):
    with pytest.raises(ValueError):
        asyncio.run(evo.write_eeprom(fake.session.alarm, address, data))
    assert fake.writes == []


def test_write_replies_are_decoded_only_during_a_write(fake):
    set_options(fake, stay_zone=True)
    assert "parse_message" not in vars(fake.panel)


def test_other_panels_are_refused(fake):
    fake.session.alarm.panel = object()
    assert not fake.session.can_set_zone_options
    with pytest.raises(RuntimeError, match="only on EVO"):
        set_options(fake, stay_zone=True)


def test_evo_has_no_mg6250_extras(fake):
    """These read through MG6250 services that the EVO driver does not have."""
    asyncio.run(fake.session._load_extras())
    with pytest.raises(RuntimeError, match="only on the MG6250"):
        asyncio.run(fake.session.read_event_log())


def test_area_names(fake):
    fake.session.container("partition").deep_merge(
        {i: {"label": f"Area {i}"} for i in (1, 2, 3)}
    )
    assert fake.session.area_text(3) == "Area 3"
    fake.session.alarm.panel = object()
    assert fake.session.area_text(3) == "1 + 2"  # MG6250: both partitions
