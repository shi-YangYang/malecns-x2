"""Desktop-only checks for the two exhibition windows. No input or robot commands."""
from collections import deque
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


def log(message):
    print(message, flush=True)


def snapshot():
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=2)
    try:
        conn.request("GET", "/api/state?view=wall")
        r = conn.getresponse()
        if r.status == 200:
            state = json.load(r)
            if isinstance(state, dict):
                return state
    except (OSError, ValueError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    return None


def idle(state):
    op, current = state.get("operation") or {}, state.get("current") or {}
    return (op.get("mode") == "manual" and op.get("phase") == "idle"
            and not state.get("face_busy") and current.get("phase") not in
            ("stimulus", "decoded", "sent", "measured", "stopping"))


def command(*args):
    return subprocess.check_output(args, text=True, timeout=4, env={**os.environ, "LC_ALL":"C"}, stderr=subprocess.DEVNULL)


def bind_outputs(monitors, touch, wall):
    """Use connector names only for explicit enrollment, not for routing."""
    devices = {spec[0]: list(spec[1:]) for spec, _, _ in monitors}
    if touch not in devices:
        raise ValueError(f"Connect the touchscreen to {touch} before pairing")
    roles = {"touch": devices[touch], "wall": devices.get(wall)}
    if resolve_outputs(monitors, roles) != (touch, wall if wall in devices else None):
        raise ValueError("Displays must have distinct monitor identities")
    return roles


def resolve_outputs(monitors, roles):
    """Mutter reports (connector, vendor, product, serial) even for disabled outputs."""
    if roles["touch"] == roles["wall"]:
        return None, None

    def match(identity):
        ports = [spec[0] for spec, _, _ in monitors if list(spec[1:]) == identity]
        return ports[0] if len(ports) == 1 else None

    return match(roles["touch"]), match(roles["wall"])


def outputs(text):
    ports = {}
    for line in text.splitlines():
        m = re.match(r'^(\S+) connected(?: primary)?(?: (\d+)x(\d+)\+(\d+)\+(\d+))?', line)
        if m:
            ports[m[1]] = tuple(map(int, m.groups()[1:])) if m[2] else None
    return ports


def extend(ports, touch, wall):
    if touch not in ports or wall not in ports:
        return False
    a, b = ports[touch], ports[wall]
    return not a or not b or a[2:] == b[2:]


class TouchMap:
    """Use the actual XRandR geometry, including a left-hand wall or a USB reconnect."""
    def __init__(self, touch, wall):
        self.touch, self.wall = touch, wall
        self.last = None
        self.next_extend = 0

    def sync(self, now):
        # Mutter reports hotplug changes. Probing HDMI on each poll can stall X11 for a second.
        query = command("xrandr", "--current", "--query")
        ports = outputs(query)
        if extend(ports, self.touch, self.wall):
            if now < self.next_extend:
                return
            self.next_extend = now + 60
            command("xrandr", "--output", self.touch, "--auto", "--primary", "--pos", "0x0",
                    "--output", self.wall, "--auto", "--right-of", self.touch)
            self.last = None
            return
        single = self.touch or self.wall
        if single in ports and not ports[single] and now >= self.next_extend:
            self.next_extend = now + 60
            command("xrandr", "--output", single, "--auto")
        if not ports.get(self.touch):
            self.last = None
            return
        if not any(line.startswith(f"{self.touch} connected primary ") for line in query.splitlines()):
            command("xrandr", "--output", self.touch, "--primary")
        devices = command("xinput", "list", "--short")
        # A fast USB reconnect can reuse the same XInput ID between polls.
        nodes = Path("/dev/input")
        key = (ports, devices, nodes.stat().st_mtime_ns if nodes.exists() else None)
        if self.last == key:
            return
        # Only direct touch panels, not mice, touchpads or keyboard devices.
        for device in re.findall(r'id=(\d+)\s+\[slave\s+pointer', devices):
            if "Touch mode: direct" in command("xinput", "list", "--long", device):
                command("xinput", "map-to-output", device, self.touch)
                log(f"Mapped touchscreen {device} to {self.touch}")
        self.last = key


class WindowGuard:
    def __init__(self, process, role, position, now):
        self.process, self.role, self.position = process, role, position
        self.visible_until = now + 20
        self.misplaced_since = None
        self.frame_until = now + 65
        self.pulse = None
        self.stopping = None
        self.samples = deque(maxlen=6)

    def stop(self, now, reason):
        if self.stopping is None:
            log(f"Closing {self.role}: {reason}")
            self.process.terminate()
            self.stopping = now
        elif now - self.stopping >= 8:
            self.process.kill()

    def observe(self, windows, now, ready):
        if self.stopping is not None:
            self.stop(now, "closing")
            return
        # One profile/PID per output; on-screen navigation changes the URL.
        for window in windows:
            if window.get_pid() != self.process.pid:
                continue
            if not (window.get_class_instance_name() or "").startswith("127.0.0.1__"):
                continue
            self.visible_until = now + 6
            if window.is_minimized():
                window.unminimize(0)
            if not window.is_fullscreen():
                window.set_fullscreen(True)
            # Mutter may move the surviving window when the other output
            # reconnects, even if this output kept its logical origin.
            x, y, _, _ = window.get_geometry()
            if window.is_fullscreen() and not window.is_minimized() and (x, y) != self.position:
                if self.misplaced_since is None:
                    self.misplaced_since = now
                elif now - self.misplaced_since >= 8:
                    self.stop(now, "wrong output")
                    return
            else:
                self.misplaced_since = None
            m = re.search(r'\[mx:(\d+)\]', window.get_name() or "")
            if m and m[1] != self.pulse:
                self.pulse = m[1]
                self.frame_until = now + 40
            if not ready:
                self.frame_until = now + 45
            elif now >= self.frame_until:
                self.stop(now, "stale rendering heartbeat")
            return
        if now >= self.visible_until:
            self.stop(now, "missing app window")

    def memory(self, now, mib, available, can_recycle):
        self.samples.append(mib)
        if (can_recycle and available < 1500 and len(self.samples) == self.samples.maxlen
                and min(self.samples) > 2000 and mib - self.samples[0] > 512):
            self.stop(now, "sustained browser growth under memory pressure")


def browser_memory(pid):
    # Proportional memory avoids double counting Chrome's shared pages.
    pending, seen, kb = [pid], set(), 0
    while pending:
        child = pending.pop()
        if child in seen:
            continue
        seen.add(child)
        root = Path("/proc") / str(child)
        try:
            pending.extend(map(int, (root / "task" / str(child) / "children").read_text().split()))
            with (root / "smaps_rollup").open() as stream:
                for line in stream:
                    if line.startswith("Pss:"):
                        kb += int(line.split()[1])
                        break
        except OSError:
            continue
    return kb // 1024


def resources(windows, now, state):
    free = int(next(s for s in Path("/proc/meminfo").read_text().splitlines()
                    if s.startswith("MemAvailable:")).split()[1]) // 1024
    temperatures = []
    for sensor in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
        try:
            temperatures.append(int(sensor.read_text()) // 1000)
        except (OSError, ValueError):
            pass
    disk = min(shutil.disk_usage(p).free for p in ("/", Path.home())) // 2**20
    peak = max(temperatures, default=0)
    trend = {}
    for role, guard in windows.items():
        mib = browser_memory(guard.process.pid)
        trend[role] = mib
        guard.memory(now, mib, free, bool(state and idle(state)))
    level = "warning" if free < 1500 or disk < 4096 or peak >= 90 else "sample"
    log(f"{level}: free={free}MiB disk={disk}MiB peak={peak}C ChromePssMiB={trend}")


def link_state(state):
    online = False
    for p in Path("/sys/class/net").glob("[ew]*/operstate"):
        try:
            online |= p.read_text().strip() == "up"
        except OSError:  # Device unplugged between listing and reading.
            continue
    receiver = "unknown" if not state else "connected" if state.get("wireless_connected") else "offline"
    return f"network={'up' if online else 'down'} backend={'up' if state else 'down'} receiver={receiver}"
