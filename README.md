# Grownupware

A web console for the Paradox panels, built on [PAI](https://github.com/ParadoxAlarmInterface/pai). It uses PAI for everything that talks to the panel and [NiceGUI](https://nicegui.io) for
the interface.

## Works like BabyWare: one session at a time

The panel accepts a single PC session, and it keeps that session after a disconnect.

1. **Stop other PAI daemon** (for example `docker stop pai`).
2. Start grownupware and press **Connect**.
3. Press **Disconnect**, or quit with Ctrl-C, when you are done. Both log out, so the
   next login is not refused as busy.

## Install

You need [uv](https://docs.astral.sh/uv/). It installs PAI from the `dev` branch of the
[PAI repository](https://github.com/ParadoxAlarmInterface/pai), because the MG6250 driver is
not released on PyPI yet (see `[tool.uv.sources]` in `pyproject.toml`).

```bash
uv sync
```

## Run

```bash
uv run grownupware --config pai.conf          # http://127.0.0.1:8080
uv run grownupware --config pai.conf --show   # also opens the browser
uv run grownupware --config pai.conf --host 0.0.0.0 --port 8080
```

`uv run` syncs the environment first, so `uv sync` is only needed once.

`uv.lock` pins the PAI commit. To move to the latest `dev`:

```bash
uv sync --upgrade-package paradox-alarm-interface
```

`pai.conf` is your PAI config file; start from PAI's
[`pai.conf.example`](https://github.com/ParadoxAlarmInterface/pai/blob/dev/config/pai.conf.example).
grownupware uses the connection settings in it (`CONNECTION_TYPE`,
`IP_CONNECTION_*`, `PASSWORD`, `MG6250_*`). It turns MQTT and the IP interface off.

There is no login page. Keep it on `127.0.0.1` unless your network is trusted, because
anyone who can open the page can disarm the alarm.

## What it does

| Tab | What it shows | Actions |
|---|---|---|
| Overview | Partition state, active troubles, zones that are open, bypassed or in alarm | Arm, stay, sleep, disarm |
| Zones | Label, definition, partition, open / bypassed / tamper / low battery / alarm | Bypass, clear bypass; on EVO panels also the zone options |
| Modules | Console firmware, enrolled keypads, repeaters and sirens with their serials | |
| Users | User labels (codes are not read) | |
| Outputs | PGM labels (state not decoded) | On, off, pulse, release |
| Troubles & events | Active troubles, the state of every trouble PAI decodes, the live activity of this session and the panel's event log (last 50 to 1000 events). As in BabyWare, alarms are in bold red, and troubles, tampers and supervision losses in red | Read the log |

The header shows the panel clock, battery and AC voltage. Status is polled every
`KEEP_ALIVE_INTERVAL` seconds (PAI's setting). **Refresh** polls at once.

Programming (writing zones, users, enrollment) is not done yet, except for the zone
options of EVO panels.

## EVO panels: zone options

**Options** in the Zones tab changes the options of one zone: stay zone, force zone, bypass,
intellizone, auto shutdown, transmission delay and alarm type. This writes to the panel's
programming, without BabyWare or a keypad.

- The zone is read again first. If it is no longer as shown, for example after a change at
  a keypad, nothing is written.
- Only the zone's own two bytes are written. They are then read back, and that read-back
  decides whether the change is reported as accepted.

The write command was tried on an EVO192 only. On EVO panels the event log and the module
serials are not available.

## Configuration

The gear button in the header opens the settings grownupware uses from the PAI config
file: connection (IP or serial, host, port, bare TCP, serial port and protocol), panel
login (PC password, MG6250 user name, session file) and behaviour (poll interval, I/O
timeout, output pulse, label encoding, clock sync). Disconnect from the panel first: Save
is disabled while connected.

**Save** writes only the settings you changed back into the file given with `--config`:

- In a `.conf` file each value is replaced where it is assigned, so comments and layout
  stay. A setting the file does not have yet is added at the end, under
  `# Set by grownupware`.
- The new file is checked with PAI's own validation first, and nothing is written if
  PAI would refuse it.
- The previous file is kept as `<file>.bak`.
- The new settings apply at the next **Connect**.

MQTT and the IP interface are always off in grownupware, whatever the file says. The
file is the one PAI uses too, so these changes also apply to PAI.

## Theme

The round button at the right of the header switches the theme: auto (follows the
system), dark or light. The choice is saved in `.nicegui/` in the folder grownupware runs
from.

## Testing without the panel

Use the [MG6250 emulator](https://github.com/sylvainpelissier/mg6250-emulator).

Run `uv run grownupware --config emulator.conf`, where `emulator.conf` is a PAI config with:
 
```conf
CONNECTION_TYPE = 'IP'
IP_CONNECTION_HOST = '127.0.0.1'
IP_CONNECTION_PORT = 16638
IP_CONNECTION_BARE = True
PASSWORD = 'admin'
```
