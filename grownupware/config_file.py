"""Edit the PAI configuration file that grownupware runs with.

Only the values that changed are written. In a .conf / .py file each one is
replaced where it is assigned, so comments and layout stay; a setting the file
does not have yet is added at the end. JSON and YAML files are rewritten (YAML
comments are lost). Before writing, the new file is loaded by PAI's own
validation; the previous file is kept as <file>.bak.
"""

import ast
import json
import os
import shutil
import tempfile
import typing
from dataclasses import dataclass

from paradox.config import Config, config as cfg


@dataclass
class Field:
    key: str
    label: str
    kind: str  # text, password, int, float, bool, choice
    group: str
    options: typing.Optional[list] = None  # for choice
    optional: bool = False  # an empty value is saved as None
    help: str = ""
    show_for: typing.Optional[str] = None  # only for this CONNECTION_TYPE


FIELDS = [
    Field("CONNECTION_TYPE", "Connection type", "choice", "Connection",
          options=["IP", "Serial"],
          help="IP: IP150 or a TCP serial bridge (ESP32). Serial: a local serial port."),
    Field("IP_CONNECTION_HOST", "Host", "text", "Connection", show_for="IP"),
    Field("IP_CONNECTION_PORT", "Port", "int", "Connection", show_for="IP"),
    Field("IP_CONNECTION_BARE", "Bare TCP (serial bridge, e.g. ESP32)", "bool",
          "Connection", show_for="IP",
          help="On for a serial-over-TCP bridge, off for an IP150 module."),
    Field("IP_CONNECTION_PASSWORD", "IP150 password", "password", "Connection",
          optional=True, show_for="IP", help="Only for an IP150 module."),
    Field("SERIAL_PORT", "Serial port", "text", "Connection", show_for="Serial"),
    Field("SERIAL_BAUD", "Baud rate", "choice", "Connection", show_for="Serial",
          options=[9600, 19200, 38400, 57600, 115200]),
    Field("SERIAL_PROTOCOL", "Serial protocol", "choice", "Connection",
          show_for="Serial", options=[None, "plain", "aes", "e0fe"], optional=True,
          help="Automatic: follows SERIAL_ENCRYPTED."),
    Field("PASSWORD", "PC password", "password", "Panel", optional=True,
          help="BabyWare: panel properties, PC Communication."),
    Field("MG6250_USERNAME", "MG6250 user name", "text", "Panel"),
    Field("MG6250_SESSION_FILE", "MG6250 session file", "text", "Panel",
          optional=True,
          help="Saved session, resumed when the panel says busy. Empty: none."),
    Field("KEEP_ALIVE_INTERVAL", "Status poll interval (s)", "int", "Behaviour"),
    Field("IO_TIMEOUT", "I/O timeout (s)", "float", "Behaviour"),
    Field("OUTPUT_PULSE_DURATION", "Output pulse duration (s)", "float", "Behaviour"),
    Field("LABEL_ENCODING", "Label encoding", "text", "Behaviour",
          help="paradox-en, paradox-fr, ... or a Python codec."),
    Field("SYNC_TIME", "Synchronize the panel clock", "bool", "Behaviour"),
    Field("SYNC_TIME_TIMEZONE", "Panel time zone", "text", "Behaviour",
          help="Empty: the time zone of this computer."),
]
FIELDS_BY_KEY = {f.key: f for f in FIELDS}

# grownupware only talks to the panel: no MQTT, no IP interface for other clients.
OVERRIDES = {"MQTT_ENABLE": False, "IP_INTERFACE_ENABLE": False}


def apply_overrides():
    for key, value in OVERRIDES.items():
        setattr(cfg, key, value)


def path() -> str:
    return cfg.CONFIG_FILE_LOCATION


def current_values() -> dict:
    """The values in effect, as the form shows them."""
    values = {}
    for f in FIELDS:
        value = getattr(cfg, f.key, None)
        if isinstance(value, bytes):
            value = value.decode("utf-8", "replace")
        if f.kind in ("text", "password") and value is not None:
            value = str(value)
        if f.optional and value is None:
            value = ""  # the form shows None as empty (choice: "Automatic")
        values[f.key] = value
    return values


def convert(f: Field, raw) -> typing.Any:
    """Form value -> value written to the file. Raises ValueError."""
    if f.kind == "bool":
        return bool(raw)
    if f.kind == "choice":
        return None if raw in ("", None) and f.optional else raw
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        if f.optional:
            return None
        if f.kind in ("text", "password"):
            return ""
        raise ValueError(f"{f.label}: a value is needed")
    if f.kind == "int":
        number = float(raw)
        if number != int(number):
            raise ValueError(f"{f.label}: a whole number is needed")
        return int(number)
    if f.kind == "float":
        number = float(raw)
        return int(number) if number == int(number) else number
    return str(raw)


def changes(form: dict) -> dict:
    """The settings whose value differs from the one in effect."""
    old = current_values()
    result = {}
    for key, raw in form.items():
        f = FIELDS_BY_KEY[key]
        new = convert(f, raw)
        before = old[key]
        if f.optional and before == "":
            before = None
        if new != before and not (
            new is not None and before is not None and str(new) == str(before)
            and f.kind in ("text", "password")
        ):
            result[key] = new
    return result


def _python_text(text: str, updates: dict) -> str:
    """Assign `updates` in Python source, in place where possible."""
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    # Last top-level assignment of each key: that is the one exec keeps.
    found = {}
    for node in ast.parse(text).body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id in updates
        ):
            found[node.targets[0].id] = node
    appended = []
    # Bottom-up, so the line numbers of the nodes still to edit stay valid
    for key, node in sorted(found.items(), key=lambda kv: -kv[1].lineno):
        value = repr(updates[key])
        first, last = node.lineno - 1, node.end_lineno - 1
        if first == last:
            line = lines[first]
            # col offsets count UTF-8 bytes
            raw = line.encode("utf-8")
            start, end = node.value.col_offset, node.value.end_col_offset
            lines[first] = (raw[:start] + value.encode() + raw[end:]).decode("utf-8")
        else:
            lines[first : last + 1] = [f"{key} = {value}\n"]
    for key in updates:
        if key not in found:
            appended.append(f"{key} = {updates[key]!r}\n")
    if appended:
        lines.append("\n# Set by grownupware\n")
        lines.extend(appended)
    return "".join(lines)


def new_text(file: str, updates: dict) -> str:
    with open(file, encoding="utf-8") as f:
        text = f.read()
    extension = os.path.splitext(file)[1]
    if extension in (".conf", ".py"):
        return _python_text(text, updates)
    if extension == ".json":
        data = json.loads(text) if text.strip() else {}
        data.update(updates)
        return json.dumps(data, indent=2) + "\n"
    if extension == ".yaml":
        import yaml

        data = yaml.safe_load(text) or {}
        data.update(updates)
        return yaml.safe_dump(data, sort_keys=False)
    raise ValueError(f"Unsupported configuration file type: {file}")


def validate(file: str, text: str):
    """Load `text` with PAI's checks, as if it were `file`. Raises ValueError."""
    extension = os.path.splitext(file)[1]
    with tempfile.TemporaryDirectory() as directory:
        candidate = os.path.join(directory, "candidate" + extension)
        with open(candidate, "w", encoding="utf-8") as f:
            f.write(text)
        try:
            Config().load(candidate)
        except Exception as e:
            raise ValueError(str(e) or type(e).__name__) from e


def save(form: dict) -> dict:
    """Write the changed settings, reload them; returns what changed."""
    updates = changes(form)
    if not updates:
        return {}
    file = path()
    text = new_text(file, updates)
    validate(file, text)
    shutil.copy2(file, file + ".bak")
    with open(file, "w", encoding="utf-8") as f:  # keeps the file's permissions
        f.write(text)
    cfg.load(file)
    apply_overrides()
    return updates
