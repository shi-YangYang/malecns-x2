"""GNOME exhibit login: one Chrome kiosk per assigned physical output."""
import http.client
import os
import signal
from pathlib import Path
import subprocess
import sys
import time

from gi.repository import Gio

ORIGIN = "http://127.0.0.1:8765"
PROFILES = Path.home() / ".local/share/malecns-x2/kiosk"


def screens(logical, touch, wall):
    result = {}
    for x, y, _, _, _, members, _ in logical:
        ports = {spec[0] for spec in members}
        # A cloned desktop cannot show different pages. Never stack the wall over the player.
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


def main(touch, wall):
    display = Gio.DBusProxy.new_for_bus_sync(
        Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None, "org.gnome.Mutter.DisplayConfig",
        "/org/gnome/Mutter/DisplayConfig", "org.gnome.Mutter.DisplayConfig", None)
    windows = {}
    def stop(*_):
        raise SystemExit
    signal.signal(signal.SIGTERM, stop)
    try:
        supervise(display, windows, touch, wall)
    finally:
        for process in windows.values():
            if process.poll() is None:
                process.terminate()
        for process in windows.values():
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()


def supervise(display, windows, touch, wall):
    retry = {}
    while True:
        logical = display.call_sync("GetCurrentState", None, Gio.DBusCallFlags.NONE, 3000, None).unpack()[2]
        assigned = screens(logical, touch, wall)
        for role, process in list(windows.items()):
            if role not in assigned and process.poll() is None:
                process.terminate()
            if process.poll() is not None:
                del windows[role]
        for role, (x, y) in assigned.items():
            if role in windows or time.monotonic() < retry.get(role, 0):
                continue
            retry[role] = time.monotonic() + 5
            if page_ready(role):
                profile = PROFILES / role
                profile.mkdir(parents=True, exist_ok=True, mode=0o700)
                if role == "wall":
                    options = ["--ozone-platform=x11"]  # Place the read-only secondary window.
                else:
                    # On GNOME 42 the GTK 4 IM context raises the system OSK; GTK 3
                    # can leave it below the screen even when the field has focus.
                    options = ["--gtk-version=4"]
                    if os.environ.get("XDG_SESSION_TYPE") == "x11":
                        options.append("--ozone-platform=x11")
                windows[role] = subprocess.Popen([
                    "/usr/bin/google-chrome", *options, "--no-first-run", "--no-default-browser-check", "--force-renderer-accessibility",
                    f"--user-data-dir={profile}", f"--window-position={x+16},{y+16}", "--window-size=800,600",
                    # An unattended login has no unlocked keyring. Visitor credentials
                    # must not be saved to this dedicated kiosk profile.
                    "--incognito", "--password-store=basic", "--kiosk", f"--app={ORIGIN}/{role}"])
                print(f"Opened {role} at {x},{y}", flush=True)
        time.sleep(2)


if __name__ == "__main__":
    main(*sys.argv[1:])
