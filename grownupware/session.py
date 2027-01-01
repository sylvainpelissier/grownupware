"""One panel session through PAI, opened and closed on demand like BabyWare.

The MG6250 accepts a single PC session and keeps it after a disconnect, so the
PAI daemon must be stopped while grownupware is connected. Always disconnect
(the button, or quitting the app) so the panel gets the logout.
"""

import asyncio
from collections import deque
import datetime
import logging
import time
import typing

from paradox.config import config as cfg
from paradox.data.memory_storage import MemoryStorage
from paradox.event import ChangeEvent, Event, LiveEvent
from paradox.hardware.mg6250 import panel as mg
from paradox.lib import ps
from paradox.lib.encodings import register_encodings
from paradox.lib.utils import construct_free
from paradox.paradox import Paradox

from . import evo

logger = logging.getLogger("grownupware")

LOG_CHUNK = 16  # events per event-log read request
MODULE_OBJECTS = {
    "keypad": mg.OBJ_KEYPAD,
    "repeater": mg.OBJ_REPEATER,
    "siren": mg.OBJ_SIREN,
}


class State:
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DISCONNECTING = "disconnecting"
    ERROR = "error"


class PanelSession:
    def __init__(self):
        self.alarm: typing.Optional[Paradox] = None
        self.state = State.DISCONNECTED
        self.message = ""  # last error or information, for the header
        self.version = 0  # bumped on every change; the UI redraws when it moves
        self.activity: deque = deque(maxlen=500)  # live events, newest first
        self.module_serials: typing.Dict[str, typing.Dict[int, str]] = {}
        self.panel_info = ""
        self.connected_at: typing.Optional[float] = None
        self._loop_task: typing.Optional[asyncio.Task] = None
        self._connect_task: typing.Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()
        register_encodings()  # the label encodings (paradox-en, ...)
        ps.subscribe(self._on_change, "changes")
        ps.subscribe(self._on_event, "events")

    # -- data -------------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self.state == State.CONNECTED

    def container(self, name: str) -> dict:
        if self.alarm is None:
            return {}
        return self.alarm.storage.get_container(name)

    @property
    def system(self) -> dict:
        return self.container("system")

    def area_text(self, area) -> str:
        """The area (partition) of a zone, by label when there is one."""
        if area == 3 and not evo.is_evo(getattr(self.alarm, "panel", None)):
            return "1 + 2"
        label = self.container("partition").get(area, {}).get("label")
        return label or str(area)

    def bump(self):
        self.version += 1

    def _on_change(self, change):
        self.bump()

    def _on_event(self, event: Event):
        if not isinstance(event, (LiveEvent, ChangeEvent)):
            return
        if isinstance(event, ChangeEvent) and event.type == "system":
            if event.property in ("time", "date"):
                return  # the clock, every poll
        try:
            message = event.message
        except Exception:
            message = repr(event)
        if not message:
            return
        ts = event.timestamp
        if isinstance(ts, (int, float)):
            ts = datetime.datetime.fromtimestamp(ts)
        self.activity.appendleft(
            {
                "time": ts.strftime("%Y-%m-%d %H:%M:%S") if ts else "",
                "source": "panel log" if isinstance(event, LiveEvent) else "status",
                "level": getattr(event.level, "name", str(event.level)),
                "message": message,
            }
        )
        self.bump()

    # -- connection -------------------------------------------------------
    async def connect(self) -> bool:
        async with self._lock:
            if self.state in (State.CONNECTING, State.CONNECTED):
                return self.connected
            if self.alarm is None:
                self.alarm = Paradox()
            self.alarm.storage = MemoryStorage()  # fresh view for each session
            self.module_serials = {}
            self.panel_info = ""
            self.state, self.message = State.CONNECTING, ""
            self.bump()
            # A task, so that disconnect() can cancel it: when the panel does not
            # answer, PAI keeps probing other panel types for minutes.
            self._connect_task = asyncio.create_task(self.alarm.full_connect())
            try:
                ok = await self._connect_task
            except asyncio.CancelledError:
                ok, self.message = False, "Connection cancelled"
            except Exception as e:
                logger.exception("Connection failed")
                ok, self.message = False, str(e)
            finally:
                self._connect_task = None
            if not ok:
                self.state = State.ERROR
                self.message = self.message or (
                    "Connection failed. Is PAI still running, or is the panel busy "
                    "with a previous session (see the log)?"
                )
                await self._close()
                self.bump()
                return False

            try:
                await self._load_extras()
            except Exception:
                logger.exception("Could not read module serials")
            self.state, self.message = State.CONNECTED, ""
            self.connected_at = time.monotonic()
            self._loop_task = asyncio.create_task(self._run_loop())
            self.bump()
            return True

    async def disconnect(self):
        # Stop a connection attempt first: connect() holds the lock meanwhile.
        if self._connect_task is not None and not self._connect_task.done():
            logger.info("Cancelling the connection attempt")
            self._connect_task.cancel()
        async with self._lock:
            if self.alarm is None or self.state == State.DISCONNECTED:
                return
            was_connected = self.connected
            self.state = State.DISCONNECTING
            self.bump()
            await self._close()
            self.alarm.request_status_refresh()  # wake the loop so it sees STOP
            if self._loop_task is not None:
                try:
                    await asyncio.wait_for(self._loop_task, 5)
                except (asyncio.TimeoutError, Exception):
                    self._loop_task.cancel()
                self._loop_task = None
            self.state = State.DISCONNECTED
            if was_connected:
                self.message = "Disconnected (logged out)"
            self.connected_at = None
            self.bump()

    def reset_connection(self):
        """Use the configuration again at the next connect: PAI builds the
        connection (serial or IP, host, port) once and keeps it."""
        if self.alarm is not None and not self.connected:
            self.alarm._connection = None

    async def _close(self):
        try:
            await self.alarm.disconnect()
        except Exception:
            logger.exception("Error while disconnecting")

    async def _run_loop(self):
        try:
            await self.alarm.loop()
        except ConnectionError as e:
            logger.error("Connection lost: %s", e)
            self.message = f"Connection lost: {e}"
        except Exception as e:
            logger.exception("Polling loop failed")
            self.message = f"Polling failed: {e}"
        if self.state == State.CONNECTED:
            # Not asked for: the loop stopped by itself (lost communication).
            self.state = State.ERROR
            self.message = self.message or "Lost communication with the panel"
            await self._close()
            self.bump()

    async def _load_extras(self):
        panel = self.alarm.panel
        if evo.is_evo(panel):
            return  # the serials below are read through an MG6250 service
        if panel.identify is not None:
            self.panel_info = mg.describe_identify(panel.identify)
        elif panel.panel_serial:
            self.panel_info = f"serial {panel.panel_serial.hex()}"
        for elem_type, obj in MODULE_OBJECTS.items():
            enrolled = sorted(self.container(elem_type))
            if not enrolled:
                continue
            objects = await panel.read_objects(obj, enrolled, (mg.FIELD_SERIAL,))
            self.module_serials[elem_type] = {
                index: fields.get(mg.FIELD_SERIAL, b"").hex()
                for index, fields in objects.items()
            }

    # -- controls ---------------------------------------------------------
    def _require(self):
        if not self.connected:
            raise RuntimeError("Not connected")

    async def partition(self, partition_id: int, command: str) -> bool:
        self._require()
        return await self.alarm.control_partition(partition_id, command)

    async def zone(self, zone_id: int, command: str) -> bool:
        self._require()
        return await self.alarm.control_zone(zone_id, command)

    async def output(self, pgm_id: int, command: str) -> bool:
        self._require()
        return await self.alarm.control_output(pgm_id, command)

    # -- programming ------------------------------------------------------
    @property
    def can_set_zone_options(self) -> bool:
        return self.connected and evo.is_evo(self.alarm.panel)

    async def set_zone_options(self, zone_id: int, options: dict) -> bool:
        """Change some options of a zone. True when the panel holds them."""
        self._require()
        if not self.can_set_zone_options:
            raise RuntimeError("Zone options can be changed only on EVO panels")
        async with self._lock:  # a disconnect waits for the read-back
            self._require()
            storage = self.alarm.storage
            shown = storage.get_container_object("zone", zone_id)
            if shown is None or "options" not in shown:
                raise ValueError(f"Unknown zone: {zone_id}")
            unknown = set(options) - set(shown["options"])
            if unknown:
                raise ValueError(f"Unknown zone options: {', '.join(sorted(unknown))}")

            address = evo.zone_address(self.alarm.panel, zone_id)
            raw = await evo.read_eeprom(self.alarm, address, evo.ZONE.sizeof())
            zone = evo.ZONE.parse(raw)
            now = construct_free(zone)
            if any(shown.get(key) != value for key, value in now.items()):
                storage.update_container_object("zone", zone_id, now)
                raise RuntimeError(
                    "Not written: the zone was changed on the panel. Check it again"
                )
            zone.options.update(options)
            new = evo.ZONE.build(zone)
            if new == raw:
                return True
            held = await evo.write_eeprom(self.alarm, address, new)
            logger.log(
                logging.INFO if held == new else logging.ERROR,
                "Zone %d at 0x%05x: %s -> %s, the panel holds %s",
                zone_id, address, raw.hex(), new.hex(), held.hex(),
            )
            storage.update_container_object(
                "zone", zone_id, construct_free(evo.ZONE.parse(held))
            )
            return held == new

    def refresh(self):
        if self.connected:
            self.alarm.request_status_refresh()

    # -- event log --------------------------------------------------------
    async def read_event_log(self, count: int = 100) -> typing.List[dict]:
        """The last `count` events saved in the panel, newest first."""
        self._require()
        panel = self.alarm.panel
        if evo.is_evo(panel):
            raise RuntimeError("The event log can be read only on the MG6250")
        log_range = await panel._log_range(0)
        if log_range is None:
            raise RuntimeError("The panel did not return the event log range")
        last = log_range.last
        start = max(log_range.first, last - count + 1)
        events = {}
        while start <= last:
            end = min(start + LOG_CHUNK - 1, last)
            fragments = await panel.transact(
                mg.SERVICE_EVENT_LOG,
                mg.build_log_request(mg.LOG_OP_READ, start, end),
            )
            got = [
                event
                for fragment in fragments
                for record in mg.parse_log_records(fragment)
                if record.op == mg.LOG_OP_READ
                for event in record.events
            ]
            if not got:
                break
            for event in got:
                events[event.number] = event
            start = max(e.number for e in got) + 1
        return [self._format_log_event(events[n]) for n in sorted(events, reverse=True)]

    def _format_log_event(self, event) -> dict:
        panel = self.alarm.panel
        raw = panel._log_event_message(event)
        value = raw.fields.value
        try:
            live = LiveEvent(
                event=raw,
                event_map=panel.event_map,
                label_provider=self.alarm.get_label,
            )
            message, level = live.message, live.level.name
        except AssertionError:
            label = bytes(event.label).rstrip(b"\0 ").decode(
                cfg.LABEL_ENCODING, "replace"
            )
            message, level = f"Event {event.major}/{event.minor} {label}", "?"
        return {
            "number": event.number,
            "time": value.time.strftime("%Y-%m-%d %H:%M"),
            "area": event.area,
            "major": event.major,
            "minor": event.minor,
            "level": level,
            "message": message,
        }

