"""GNOME exhibit login: one Chrome kiosk per assigned physical output."""
import http.client
import json
import os
import signal
from pathlib import Path
import subprocess
import sys
import time

from gi.repository import Gio, GLib

from venue_watch import (
    TouchMap, WindowGuard, bind_outputs, link_state, log, resolve_outputs, resources, snapshot,
)

ORIGIN = "http://127.0.0.1:8765"
BINDINGS = Path.home() / ".config/malecns-x2/displays.json"
PROFILES = Path.home() / ".local/share/malecns-x2/kiosk"


def screens(logical, touch, wall):
    result = {}
    for x, y, _, _, _, members, _ in logical:
        ports = {spec[0] for spec in members}
        # Wait for TouchMap to split a cloned desktop before opening the player.
        if len(ports) != 1:
            continue
        if touch in ports:
            result["control"] = (x, y)
        elif wall in ports:
            result["wall"] = (x, y)
    return result


def page_ready(page):
    connection = http.client.HTTPConnection("127.0.0.1", 8765, timeout=2)
    try:
        connection.request("GET", "/" + page)
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def display_state(display):
    return display.call_sync("GetCurrentState", None, Gio.DBusCallFlags.NONE, 3000, None).unpack()


def main(*args):
    display = Gio.DBusProxy.new_for_bus_sync(
        Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None, "org.gnome.Mutter.DisplayConfig",
        "/org/gnome/Mutter/DisplayConfig", "org.gnome.Mutter.DisplayConfig", None)
    if args:
        if len(args) != 3 or args[0] != "--bind":
            raise SystemExit("usage: venue-kiosk.py [--bind TOUCH_OUTPUT WALL_OUTPUT]")
        roles = bind_outputs(display_state(display)[1], *args[1:])
        BINDINGS.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temp = BINDINGS.with_suffix(".tmp")
        temp.write_text(json.dumps(roles) + "\n")
        temp.replace(BINDINGS)
        if roles["wall"] is None:
            log("Only the touchscreen is paired. Run --bind again with both displays connected.")
        return

    roles = json.loads(BINDINGS.read_text())
    windows = {}
    notifications = Gio.Settings.new("org.gnome.desktop.notifications")
    banners = notifications.get_user_value("show-banners")
    def stop(*_):
        raise SystemExit
    signal.signal(signal.SIGTERM, stop)
    try:
        notifications.set_boolean("show-banners", False)
        Gio.Settings.sync()
        supervise(display, windows, roles)
    finally:
        if banners is None:
            notifications.reset("show-banners")
        else:
            notifications.set_value("show-banners", banners)
        Gio.Settings.sync()
        for guard in windows.values():
            if guard.process.poll() is None:
                guard.process.terminate()
        for guard in windows.values():
            try:
                guard.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                guard.process.kill()


def hide_overview(shell):
    active = shell.get_cached_property("OverviewActive")
    if active and active.get_boolean():
        shell.call("org.freedesktop.DBus.Properties.Set",
                   GLib.Variant("(ssv)", ("org.gnome.Shell", "OverviewActive", GLib.Variant("b", False))),
                   Gio.DBusCallFlags.NONE, 1000, None, None)


def x11_screen():
    if os.environ.get("XDG_SESSION_TYPE") != "x11":
        return None
    try:
        import gi
        gi.require_version("Wnck", "3.0")
        from gi.repository import Wnck
    except (ImportError, ValueError):
        print("Wnck unavailable; watching browser processes only", flush=True)
        return None
    return Wnck.Screen.get_default()


def launch(role, position):
    x, y = position
    profile = PROFILES / role
    profile.mkdir(parents=True, exist_ok=True, mode=0o700)
    options = ["--gtk-version=4"] if role == "control" else []
    if role == "wall" or os.environ.get("XDG_SESSION_TYPE") == "x11":
        options.append("--ozone-platform=x11")
    process = subprocess.Popen([
        "/usr/bin/google-chrome", *options, "--no-first-run", "--no-default-browser-check",
        "--hide-crash-restore-bubble", "--disable-background-mode", "--force-renderer-accessibility",
        f"--user-data-dir={profile}", f"--window-position={x+16},{y+16}", "--window-size=800,600",
        "--incognito", "--password-store=basic", "--kiosk", f"--app={ORIGIN}/{role}#venue-kiosk"])
    log(f"Opened {role} at {x},{y}")
    return WindowGuard(process, role, position, time.monotonic())


def supervise(display, windows, roles):
    shell = Gio.DBusProxy.new_for_bus_sync(
        Gio.BusType.SESSION, Gio.DBusProxyFlags.DO_NOT_AUTO_START, None,
        "org.gnome.Shell", "/org/gnome/Shell", "org.gnome.Shell", None)
    Gio.bus_own_name_on_connection(shell.get_connection(), "org.malecns.Kiosk", Gio.BusNameOwnerFlags.NONE)
    screen = x11_screen()
    mapping = topology = None
    context = GLib.MainContext.default()
    retry, failures, started = {}, {}, {}
    next_status = next_sample = next_map = 0
    state = links = None
    waiting = False
    while True:
        now = time.monotonic()
        try:
            serial, monitors, logical, _ = display_state(display)
        except GLib.Error:
            if not waiting:
                log("Waiting for GNOME display configuration")
                waiting = True
            time.sleep(2)
            continue
        waiting = False
        touch, wall = resolve_outputs(monitors, roles)
        if topology != (serial, touch, wall):
            topology = serial, touch, wall
            log(f"Display roles: touch={touch} wall={wall}")
            mapping = TouchMap(touch, wall) if screen is not None and (touch or wall) else None
            next_map = 0
        assigned = screens(logical, touch, wall)
        if mapping and now >= next_map:
            next_map = now + 6
            try:
                mapping.sync(now)
            except (OSError, subprocess.SubprocessError) as exc:
                log(f"Touch mapping deferred: {type(exc).__name__}")
                next_map = now + 30
        if now >= next_status:
            next_status = now + 8
            state = snapshot()
            current = link_state(state)
            if current != links:
                log(current)
                links = current
        if screen is not None:
            screen.force_update()
        for role, guard in list(windows.items()):
            if guard.process.poll() is not None:
                del windows[role]
                if assigned.get(role) == guard.position:
                    failures[role] = 0 if now - started[role] > 120 else failures.get(role, 0) + 1
                    retry[role] = now + (0, 0, 5, 20, 60, 180)[min(failures[role], 5)]
                continue
            if guard.position != assigned.get(role):
                guard.stop(now, "display layout changed")
            elif screen is not None:
                guard.observe(screen.get_windows(), now, bool(state))
        for role, position in assigned.items():
            if role not in windows and now >= retry.get(role, 0):
                retry[role] = now + 5
                if page_ready(role):
                    windows[role] = launch(role, position)
                    started[role] = now
        if now >= next_sample:
            next_sample = now + 60
            resources(windows, now, state)
        # Keep the session bus and X11 responsive between display checks.
        for _ in range(8):
            while context.pending():
                context.iteration(False)
            if windows:
                hide_overview(shell)
            time.sleep(.25)


if __name__ == "__main__":
    main(*sys.argv[1:])
