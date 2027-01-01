"""NiceGUI front end: header with the connection, then one tab per view."""

import asyncio
import logging
import time

from nicegui import app, ui

from . import config_file
from .session import PanelSession, State

logger = logging.getLogger("grownupware")

session = PanelSession()

STATE_COLORS = {
    State.DISCONNECTED: "grey",
    State.CONNECTING: "orange",
    State.CONNECTED: "positive",
    State.DISCONNECTING: "orange",
    State.ERROR: "negative",
}
PARTITION_COMMANDS = [
    ("Arm", "arm", "lock", "negative"),
    ("Stay", "arm_stay", "home", "warning"),
    ("Sleep", "arm_sleep", "bedtime", "warning"),
    ("Disarm", "disarm", "lock_open", "positive"),
]
ZONE_FLAGS = [
    # (property, label, color when set)
    ("open", "Open", "orange"),
    ("bypassed", "Bypassed", "blue-grey"),
    ("tamper", "Tamper", "negative"),
    ("low_battery", "Low battery", "warning"),
    ("presently_in_alarm", "In alarm", "negative"),
    ("generated_alarm", "Alarm memory", "deep-orange"),
]
# Names as in PAI's EVO zone definition
ZONE_OPTIONS = {
    "auto_zone_shutdown_enabled": "Auto zone shutdown",
    "bypass_enabled": "Can be bypassed",
    "stay_zone": "Stay zone (left out when armed in Stay)",
    "force_zone": "Force zone (can be open when arming)",
    "intellizone": "Intellizone",
    "delay_before_transmission": "Delay before transmission",
}
ALARM_TYPES = ["steady_alarm", "pulsed_alarm", "silent_alarm", "report_only"]


def nice(key: str) -> str:
    text = key.replace("_", " ")
    for suffix in (" trouble",):
        text = text.removesuffix(suffix)
    return text[:1].upper() + text[1:]


async def run_command(what: str, coro):
    try:
        ok = await coro
    except Exception as e:
        logger.exception("%s failed", what)
        ui.notify(f"{what}: {e}", type="negative")
        return
    if ok:
        ui.notify(f"{what}: accepted", type="positive")
    else:
        ui.notify(f"{what}: refused by the panel (see the log)", type="negative")
    session.refresh()


def partition_state(p: dict) -> tuple:
    if p.get("audible_alarm"):
        return "ALARM", "negative"
    if p.get("exit_delay"):
        return "Exit delay", "orange"
    if p.get("arm_stay"):
        return "Armed stay", "warning"
    if p.get("arm_sleep"):
        return "Armed sleep", "warning"
    if p.get("arm_away") or p.get("arm"):
        return "Armed", "negative"
    if p.get("ready_status") is False:
        return "Disarmed, not ready", "grey"
    return "Disarmed, ready", "positive"


def not_connected():
    with ui.column().classes("w-full items-center q-pa-xl text-grey"):
        ui.icon("link_off", size="xl")
        ui.label("Not connected. Stop PAI, then press Connect.")


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------
@ui.refreshable
def header_view():
    color = STATE_COLORS.get(session.state, "grey")
    with ui.row().classes("items-center gap-3 w-full no-wrap"):
        ui.badge(session.state.upper(), color=color).classes("text-sm")
        if session.state in (State.CONNECTING, State.DISCONNECTING):
            ui.spinner(size="sm", color="white")
        if session.connected:
            system = session.system
            date = system.get("date", {}).get("time")
            power = system.get("power", {})
            if date:
                ui.label(f"Panel clock {date:%Y-%m-%d %H:%M}").classes("text-sm")
            if power:
                ui.label(
                    f"Battery {power.get('battery', '?')} V · AC {power.get('ac', '?')} V"
                ).classes("text-sm")
            if session.connected_at:
                minutes = int((time.monotonic() - session.connected_at) // 60)
                ui.label(f"Session {minutes} min").classes("text-sm opacity-70")
        if session.message:
            ui.label(session.message).classes("text-sm text-yellow-2")
        ui.space()
        if session.connected:
            ui.button(
                "Refresh", icon="refresh", on_click=session.refresh
            ).props("flat color=white")
            ui.button(
                "Disconnect", icon="link_off", on_click=session.disconnect
            ).props("color=white text-color=primary")
        elif session.state == State.CONNECTING:
            ui.button(
                "Cancel", icon="close", on_click=session.disconnect
            ).props("color=white text-color=primary")
        elif session.state != State.DISCONNECTING:
            ui.button(
                "Connect", icon="link", on_click=session.connect
            ).props("color=white text-color=primary")


@ui.refreshable
def overview_view():
    if not session.connected:
        not_connected()
        return
    if session.panel_info:
        ui.label(session.panel_info).classes("text-caption text-grey")
    with ui.row().classes("w-full gap-4"):
        for pid, p in sorted(session.container("partition").items()):
            state, color = partition_state(p)
            with ui.card().classes("min-w-[320px]"):
                with ui.row().classes("items-center w-full"):
                    ui.label(p.get("label", f"Partition {pid}")).classes("text-h6")
                    ui.space()
                    ui.badge(state, color=color).classes("text-sm")
                with ui.row().classes("gap-2"):
                    for text, command, icon, bcolor in PARTITION_COMMANDS:
                        ui.button(
                            text,
                            icon=icon,
                            color=bcolor,
                            on_click=lambda c=command, i=pid, t=text: run_command(
                                f"{t} {session.container('partition')[i].get('label')}",
                                session.partition(i, c),
                            ),
                        ).props("dense")
                zones = session.container("zone")
                open_zones = [
                    z["label"]
                    for z in zones.values()
                    if z.get("open") and (z.get("partition") or pid) & pid
                ]
                if open_zones:
                    ui.label("Open: " + ", ".join(open_zones)).classes(
                        "text-caption text-orange"
                    )

        troubles = active_troubles()
        with ui.card().classes("min-w-[320px]"):
            ui.label("Troubles").classes("text-h6")
            if troubles:
                for key in troubles:
                    with ui.row().classes("items-center gap-2"):
                        ui.icon("warning", color="negative")
                        ui.label(nice(key))
            else:
                with ui.row().classes("items-center gap-2"):
                    ui.icon("check_circle", color="positive")
                    ui.label("No trouble")

    with ui.row().classes("w-full gap-4 q-mt-md"):
        zones = session.container("zone")
        flagged = [
            z for z in zones.values() if any(z.get(f) for f, _, _ in ZONE_FLAGS)
        ]
        with ui.card().classes("min-w-[320px]"):
            ui.label(f"Zones needing attention ({len(flagged)}/{len(zones)})").classes(
                "text-h6"
            )
            for z in flagged:
                with ui.row().classes("items-center gap-1"):
                    ui.label(f"{z['id']:02} {z['label']}").classes("min-w-[180px]")
                    zone_badges(z)
            if not flagged:
                ui.label("All zones closed, nothing bypassed").classes("text-grey")


def active_troubles():
    troubles = session.system.get("troubles", {})
    return [k for k, v in sorted(troubles.items()) if v is True and k != "trouble"]


def zone_badges(z: dict):
    for prop, label, color in ZONE_FLAGS:
        if z.get(prop):
            ui.badge(label, color=color)


@ui.refreshable
def zones_view(open_zone_options):
    if not session.connected:
        not_connected()
        return
    zones = session.container("zone")
    with ui.element("table").classes("w-full gw-table"):
        with ui.element("tr"):
            for h in ("#", "Label", "Definition", "Partition", "Status", ""):
                with ui.element("th"):
                    ui.label(h)
        for zid, z in sorted(zones.items()):
            if "label" not in z:
                continue  # not in use: PAI loads the definitions of all EVO zones
            part = z.get("partition")
            part_text = session.area_text(part)
            with ui.element("tr"):
                with ui.element("td"):
                    ui.label(f"{zid:02}")
                with ui.element("td"):
                    ui.label(z.get("label", ""))
                with ui.element("td"):
                    ui.label(nice(str(z.get("definition", ""))))
                with ui.element("td"):
                    ui.label(part_text)
                with ui.element("td"):
                    with ui.row().classes("gap-1"):
                        if not any(z.get(f) for f, _, _ in ZONE_FLAGS):
                            ui.badge("Closed", color="positive").props("outline")
                        zone_badges(z)
                with ui.element("td"):
                    if z.get("bypassed"):
                        ui.button(
                            "Clear bypass",
                            on_click=lambda i=zid, z=z: run_command(
                                f"Clear bypass {z['label']}",
                                session.zone(i, "clear_bypass"),
                            ),
                        ).props("dense flat color=primary")
                    else:
                        ui.button(
                            "Bypass",
                            on_click=lambda i=zid, z=z: run_command(
                                f"Bypass {z['label']}", session.zone(i, "bypass")
                            ),
                        ).props("dense flat color=primary")
                    if session.can_set_zone_options and "options" in z:
                        ui.button(
                            "Options", on_click=lambda i=zid: open_zone_options(i)
                        ).props("dense flat color=primary")


@ui.refreshable
def modules_view():
    if not session.connected:
        not_connected()
        return
    rows = []
    for elem_type in ("keypad", "repeater", "siren"):
        serials = session.module_serials.get(elem_type, {})
        for mid, m in sorted(session.container(elem_type).items()):
            rows.append(
                {
                    "key": f"{elem_type}-{mid}",
                    "type": elem_type.title(),
                    "index": mid,
                    "label": m.get("label", ""),
                    "serial": serials.get(mid, "?"),
                }
            )
    ui.label(f"Console: {session.panel_info or '?'}").classes("text-subtitle1")
    ui.table(
        rows=rows,
        row_key="key",
        columns=[
            {"name": "type", "label": "Type", "field": "type", "align": "left", "sortable": True},
            {"name": "index", "label": "#", "field": "index", "align": "left"},
            {"name": "label", "label": "Label", "field": "label", "align": "left"},
            {"name": "serial", "label": "Serial", "field": "serial", "align": "left"},
        ],
    ).classes("w-full")
    if not rows:
        ui.label("No keypad, repeater or siren enrolled").classes("text-grey")


@ui.refreshable
def users_view():
    if not session.connected:
        not_connected()
        return
    rows = [
        {"id": uid, "label": u.get("label", "")}
        for uid, u in sorted(session.container("user").items())
    ]
    ui.table(
        rows=rows,
        columns=[
            {"name": "id", "label": "#", "field": "id", "align": "left"},
            {"name": "label", "label": "Label", "field": "label", "align": "left"},
        ],
    ).classes("w-full max-w-xl")
    ui.label("User codes are not read from the panel.").classes("text-caption text-grey")


@ui.refreshable
def outputs_view():
    if not session.connected:
        not_connected()
        return
    for oid, o in sorted(session.container("pgm").items()):
        with ui.row().classes("items-center gap-2"):
            ui.label(f"{oid:02} {o.get('label', '')}").classes("min-w-[200px]")
            for command in ("on", "off", "pulse", "release"):
                ui.button(
                    command.title(),
                    on_click=lambda c=command, i=oid, o=o: run_command(
                        f"{o.get('label')} {c}", session.output(i, c)
                    ),
                ).props("dense outline")
    ui.label("Output states are not decoded from the panel.").classes(
        "text-caption text-grey q-mt-md"
    )


@ui.refreshable
def active_troubles_view():
    if not session.connected:
        not_connected()
        return
    troubles = active_troubles()
    if not session.system.get("troubles"):
        ui.label("No trouble status received yet").classes("text-grey")
    elif troubles:
        with ui.row().classes("gap-2"):
            for key in troubles:
                ui.chip(nice(key), icon="warning", color="negative").props(
                    "text-color=white"
                )
    else:
        with ui.row().classes("items-center gap-2"):
            ui.icon("check_circle", color="positive")
            ui.label("No trouble")


@ui.refreshable
def trouble_table_view():
    troubles = session.system.get("troubles", {}) if session.connected else {}
    rows = [
        {"key": k, "name": nice(k), "active": "ACTIVE" if v else ""}
        for k, v in sorted(troubles.items(), key=lambda kv: (kv[1] is not True, kv[0]))
        if isinstance(v, bool) and k != "trouble"
    ]
    table = ui.table(
        rows=rows,
        row_key="key",
        columns=[
            {"name": "name", "label": "Trouble", "field": "name", "align": "left"},
            {"name": "active", "label": "State", "field": "active", "align": "left"},
        ],
        pagination=0,
    ).classes("w-full max-w-2xl")
    table.add_slot(
        "body-cell-active",
        '<q-td :props="props"><q-badge v-if="props.value" color="negative">'
        "{{ props.value }}</q-badge><span v-else class='text-grey'>ok</span></q-td>",
    )
    ui.label(
        "Bits marked as unverified in PAI may be misnamed (see mg6250/panel.py TROUBLES)."
    ).classes("text-caption text-grey")


# As BabyWare: alarms and troubles in red. PAI gives alarms the CRITICAL level,
# troubles, tampers and supervision losses WARN; their restores are INFO.
LEVEL_CLASSES = {
    "CRITICAL": "text-negative text-weight-bold",
    "ERROR": "text-negative text-weight-bold",
    "WARN": "text-negative",
}
# Colors a whole row from its "cls" field.
ROW_SLOT = """
<q-tr :props="props" :class="props.row.cls">
  <q-td v-for="col in props.cols" :key="col.name" :props="props">{{ col.value }}</q-td>
</q-tr>
"""


def colored(rows):
    return [dict(r, cls=LEVEL_CLASSES.get(r.get("level"), "")) for r in rows]


EVENT_COLUMNS = [
    {"name": "time", "label": "Time", "field": "time", "align": "left"},
    {"name": "source", "label": "Source", "field": "source", "align": "left"},
    {"name": "message", "label": "Event", "field": "message", "align": "left"},
]
LOG_COLUMNS = [
    {"name": "number", "label": "#", "field": "number", "align": "left"},
    {"name": "time", "label": "Time", "field": "time", "align": "left"},
    {"name": "area", "label": "Area", "field": "area", "align": "left"},
    {"name": "message", "label": "Event", "field": "message", "align": "left"},
    {"name": "code", "label": "Code", "field": "code", "align": "left"},
]


def events_tab():
    ui.label("Active troubles").classes("text-h6")
    active_troubles_view()
    # Outside the refreshable views, so that it stays open across refreshes
    with ui.expansion("All trouble states", icon="list").classes("w-full q-mt-sm"):
        trouble_table_view()

    ui.separator().classes("q-my-md")
    ui.label("Live activity (this session)").classes("text-h6")
    activity = ui.table(rows=[], columns=EVENT_COLUMNS, pagination=15).classes("w-full")
    activity.add_slot("body", ROW_SLOT)

    ui.separator().classes("q-my-md")
    with ui.row().classes("items-center gap-3"):
        ui.label("Panel event log").classes("text-h6")
        count = ui.select([50, 100, 250, 500, 1000], value=100, label="Last").classes(
            "w-28"
        )
        load = ui.button("Read from panel", icon="download")
    log_table = ui.table(rows=[], columns=LOG_COLUMNS, pagination=25).classes("w-full")
    log_table.add_slot("body", ROW_SLOT)
    status = ui.label("").classes("text-caption text-grey")

    async def read_log():
        if not session.connected:
            ui.notify("Not connected", type="warning")
            return
        load.props("loading")
        status.text = "Reading..."
        try:
            events = await session.read_event_log(int(count.value))
        except Exception as e:
            logger.exception("Event log read failed")
            ui.notify(f"Event log: {e}", type="negative")
            status.text = ""
            return
        finally:
            load.props(remove="loading")
        for e in events:
            e["code"] = f"{e['major']}/{e['minor']}"
        log_table.rows = colored(events)
        log_table.update()
        status.text = f"{len(events)} events read"

    load.on_click(read_log)

    def update_activity():
        activity.rows = colored(dict(r, id=i) for i, r in enumerate(session.activity))
        activity.update()

    return update_activity


# ---------------------------------------------------------------------------
# Zone options (EVO)
# ---------------------------------------------------------------------------
def zone_options_dialog():
    """Outside the refreshable views, so that a status poll does not close it."""
    with ui.dialog() as dialog, ui.card().classes("w-[420px] max-w-full"):
        title = ui.label().classes("text-h6")
        ui.label("Written to the panel's programming.").classes("text-caption text-grey")
        inputs = {key: ui.switch(label) for key, label in ZONE_OPTIONS.items()}
        inputs["alarm_type"] = ui.select(
            {key: nice(key) for key in ALARM_TYPES}, label="Alarm type"
        ).classes("w-full")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dialog.close).props("flat")
            write_button = ui.button("Write to panel", icon="save")

    async def write():
        zone_id, before = dialog.zone
        changes = {k: e.value for k, e in inputs.items() if e.value != before[k]}
        dialog.close()
        if not changes:
            ui.notify("No change")
            return
        await run_command(
            f"{title.text}: {', '.join(changes)}",
            session.set_zone_options(zone_id, changes),
        )

    write_button.on_click(write)

    def open_dialog(zone_id):
        zone = session.container("zone")[zone_id]
        title.text = f"{zone_id:02} {zone['label']}"
        before = {k: zone["options"][k] for k in inputs}
        before["alarm_type"] = str(before["alarm_type"])
        dialog.zone = zone_id, before
        for key, element in inputs.items():
            element.value = before[key]
        dialog.open()

    return open_dialog


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
def config_dialog():
    """The PAI settings grownupware uses, saved to the PAI config file."""
    inputs = {}
    with ui.dialog() as dialog, ui.card().classes("w-[600px] max-w-full"):
        with ui.row().classes("items-center w-full"):
            ui.label("Configuration").classes("text-h6")
            ui.space()
            ui.button(icon="close", on_click=dialog.close).props("flat round dense")
        ui.label(f"File: {config_file.path()}").classes("text-caption text-grey")
        connected_note = ui.label(
            "Disconnect from the panel to change the configuration."
        ).classes("text-warning")

        group = None
        connection_type = None
        with ui.scroll_area().classes("w-full h-[60vh]"):
            for f in config_file.FIELDS:
                if f.group != group:
                    group = f.group
                    ui.label(group).classes("text-subtitle1 text-primary q-mt-sm")
                with ui.column().classes("w-full gap-0 q-mb-sm") as box:
                    if f.kind == "bool":
                        element = ui.switch(f.label)
                    elif f.kind == "choice":
                        options = {
                            ("" if o is None else o): ("Automatic" if o is None else str(o))
                            for o in f.options
                        }
                        element = ui.select(options, label=f.label).classes("w-full")
                    elif f.kind in ("int", "float"):
                        element = ui.number(f.label).classes("w-full")
                    else:
                        element = ui.input(
                            f.label,
                            password=f.kind == "password",
                            password_toggle_button=f.kind == "password",
                        ).classes("w-full")
                    if f.help:
                        ui.label(f.help).classes("text-caption text-grey")
                inputs[f.key] = element
                if f.key == "CONNECTION_TYPE":
                    connection_type = element
                elif f.show_for:
                    box.bind_visibility_from(
                        connection_type, "value", backward=lambda v, t=f.show_for: v == t
                    )

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dialog.close).props("flat")
            save_button = ui.button("Save", icon="save")

    def load():
        values = config_file.current_values()
        for key, element in inputs.items():
            f = config_file.FIELDS_BY_KEY[key]
            value = values[key]
            if f.kind == "choice" and value not in element.options:
                element.options[value] = str(value)  # a value set by hand
                element.update()
            element.value = value
        connected_note.set_visibility(session.state != State.DISCONNECTED
                                      and session.state != State.ERROR)
        save_button.set_enabled(not connected_note.visible)

    def save():
        form = {key: element.value for key, element in inputs.items()}
        try:
            updates = config_file.save(form)
        except (ValueError, OSError) as e:
            ui.notify(f"Not saved: {e}", type="negative", multi_line=True,
                      close_button=True, timeout=0)
            return
        if not updates:
            ui.notify("No change")
        else:
            session.reset_connection()
            ui.notify(
                f"Saved {', '.join(updates)} to {config_file.path()} "
                "(the previous file is kept as .bak)",
                type="positive",
                multi_line=True,
            )
        dialog.close()

    save_button.on_click(save)

    def open_dialog():
        load()  # the values in effect now
        dialog.open()

    return open_dialog


# ---------------------------------------------------------------------------
# Theme
# ---------------------------------------------------------------------------
# name: (dark_mode value, icon, next name). None follows the OS setting.
THEMES = {
    "auto": (None, "brightness_auto", "dark"),
    "dark": (True, "dark_mode", "light"),
    "light": (False, "light_mode", "auto"),
}


def theme_name() -> str:
    # Saved in .nicegui/ next to where grownupware runs, so it survives restarts.
    name = app.storage.general.get("theme", "auto")
    return name if name in THEMES else "auto"


def theme_button(dark):
    def tooltip_text(name):
        return f"Theme: {name} (click for {THEMES[name][2]})"

    def cycle():
        name = THEMES[theme_name()][2]
        app.storage.general["theme"] = name
        value, icon, _ = THEMES[name]
        dark.set_value(value)
        button.props(f"icon={icon}")
        tooltip.text = tooltip_text(name)

    name = theme_name()
    button = ui.button(icon=THEMES[name][1], on_click=cycle).props(
        "flat round color=white"
    )
    with button:
        tooltip = ui.tooltip(tooltip_text(name))


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------
@ui.page("/")
def index():
    ui.add_css(
        """
        .gw-table { border-collapse: collapse; }
        .gw-table th { text-align: left; padding: 6px 8px; color: #666;
                       border-bottom: 1px solid #ddd; font-weight: 500; }
        .gw-table td { padding: 4px 8px; border-bottom: 1px solid #f0f0f0; }
        .body--dark .gw-table th { color: #aaa; border-bottom-color: #444; }
        .body--dark .gw-table td { border-bottom-color: #2c2c2c; }
        """
    )
    dark = ui.dark_mode(THEMES[theme_name()][0])
    with ui.header().classes("items-center"):
        ui.label("Grownupware").classes("text-h6 q-mr-md")
        with ui.element("div").classes("grow"):
            header_view()
        open_settings = config_dialog()
        ui.button(icon="settings", on_click=open_settings).props(
            "flat round color=white"
        ).tooltip("Configuration")
        theme_button(dark)

    with ui.tabs().classes("w-full") as tabs:
        t_overview = ui.tab("Overview", icon="dashboard")
        t_zones = ui.tab("Zones", icon="sensors")
        t_modules = ui.tab("Modules", icon="memory")
        t_users = ui.tab("Users", icon="group")
        t_outputs = ui.tab("Outputs", icon="toggle_on")
        t_events = ui.tab("Troubles & events", icon="history")

    with ui.tab_panels(tabs, value=t_overview).classes("w-full"):
        with ui.tab_panel(t_overview):
            overview_view()
        with ui.tab_panel(t_zones):
            zones_view(zone_options_dialog())
        with ui.tab_panel(t_modules):
            modules_view()
        with ui.tab_panel(t_users):
            users_view()
        with ui.tab_panel(t_outputs):
            outputs_view()
        with ui.tab_panel(t_events):
            update_activity = events_tab()

    seen = {"version": None, "minute": None}
    views = (
        header_view,
        overview_view,
        zones_view,
        modules_view,
        users_view,
        outputs_view,
        active_troubles_view,
        trouble_table_view,
    )

    def tick():
        minute = int(time.monotonic() // 60)
        if session.version == seen["version"] and minute == seen["minute"]:
            return
        seen["version"], seen["minute"] = session.version, minute
        for view in views:
            view.refresh()
        update_activity()

    ui.timer(0.5, tick)


SHUTDOWN_TIMEOUT = 10  # seconds; Ctrl-C must never hang


async def _shutdown():
    # Always log out, or the panel refuses the next login until a power cycle.
    try:
        await asyncio.wait_for(session.disconnect(), SHUTDOWN_TIMEOUT)
    except asyncio.TimeoutError:
        logger.warning("Logout did not finish in %d s, quitting anyway", SHUTDOWN_TIMEOUT)


app.on_shutdown(_shutdown)
