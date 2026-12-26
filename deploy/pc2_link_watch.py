"""Recover the PC2 onboard r8125 RX stall, not individual camera or DDS outages."""
from collections import deque
from dataclasses import dataclass
import fcntl
from itertools import pairwise
import json
import logging
from pathlib import Path
import subprocess
import sys
import tempfile
import time

IFACE = "develop0"
NIC = Path("/sys/class/net") / IFACE
IP = "/usr/sbin/ip"
LOCAL = "10.0.1.41"
PEERS = ("10.0.1.40", "10.0.1.42")
RECEIVER = Path("/home/run/.local/state/malecns-pc2")
STATE = Path("/run/malecns-pc2-link-watch/state.json")
INTERVAL = 2
WINDOW = 24
COOLDOWN = 300


@dataclass(frozen=True)
class Sample:
    index: int
    changes: int
    packets: int
    octets: int
    sent: int
    missed: int

    @property
    def receive(self):
        return self.index, self.changes, self.packets, self.octets


def same_device():
    dev = NIC / "device"
    return (dev.resolve().name == "0009:04:00.0" and (dev / "driver").resolve().name == "r8125"
            and (dev / "vendor").read_text().strip() == "0x10ec"
            and (dev / "device").read_text().strip() == "0x8125")


def sample():
    if (NIC / "operstate").read_text().strip() != "up" or (NIC / "carrier").read_text().strip() != "1":
        return None
    stats = NIC / "statistics"
    return Sample(int((NIC / "ifindex").read_text()), int((NIC / "carrier_changes").read_text()),
                  *(int((stats / key).read_text()) for key in
                    ("rx_packets", "rx_bytes", "tx_packets", "rx_missed_errors")))


def ip_json(*args):
    family = [] if args[0] == "link" else ["-4"]
    return json.loads(subprocess.check_output([IP, "-j", *family, *args], timeout=3))


def port_matches():
    if not same_device():
        return False
    addr, = ip_json("addr", "show", "dev", IFACE)
    # A private network namespace may still see the host's /sys/class/net mount.
    if addr["ifindex"] != int((NIC / "ifindex").read_text()) or "LOOPBACK" in addr["flags"]:
        return False
    if [(a["local"], a["prefixlen"]) for a in addr["addr_info"]] != [(LOCAL, 24)]:
        return False
    for peer in PEERS:
        route, = ip_json("route", "get", peer)
        if route.get("dev") != IFACE or route.get("prefsrc") != LOCAL or "gateway" in route:
            return False
    return True


def peers():
    # Only code 1 is a missing reply. A local probe error must not initiate a reset.
    return tuple(subprocess.run(["/usr/bin/ping", "-I", IFACE, "-n", "-q", "-c1", "-W1", "-w2", ip],
                                stdout=subprocess.DEVNULL, timeout=4).returncode for ip in PEERS)


def control_idle():
    # The receiver runs at most one SDK worker. Treat a stale open session as unknown.
    latest = max(RECEIVER.glob("interactive-pc2-*/robot-*/link.json"),
                 key=lambda p: p.stat().st_mtime_ns, default=None)
    if latest is None:
        return False
    root = latest.parent
    with (root / "tx.lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        link = json.loads(latest.read_bytes())
        sid = link["session"]
        if (root.name != "robot-" + sid or root.parent.name != "interactive-pc2-" + sid
                or link["mode"] != "real" or (root / "next.json").exists()
                or any(not (p / "done.json").is_file() for p in (root / "requests").iterdir())):
            return False
        if (root / "wire-closed.json").is_file():
            return (root / "shutdown").exists()
        return (0 <= time.monotonic() - link["t"] <= 1 and link["ready"] is False
                and not link.get("next_only") and not link.get("presets_ready"))


def stalled(history):
    if len(history) < 2 or history[-1][0] - history[0][0] < WINDOW:
        return False
    first = history[0][1]
    last = history[-1][1]
    if not first.packets or last.sent <= first.sent or first.receive != last.receive:
        return False
    # This card's missed counter wraps within a ~24s outage. Ignore negative
    # steps rather than interpreting a reset of the counter as a huge increase.
    rises = [b.missed - a.missed for (_, a), (_, b) in pairwise(history)]
    return (sum(d > 0 for d in rises) >= 6 and sum(d for d in rises if d > 0) >= 100
            and max(rises[-2:]) > 0)


def save(attempts, pending):
    with tempfile.NamedTemporaryFile(mode="w", dir=STATE.parent, delete=False) as temp:
        json.dump({"attempts": attempts, "pending": pending}, temp)
    Path(temp.name).replace(STATE)


def set_link(up):
    subprocess.run([IP, "link", "set", "dev", IFACE, "up" if up else "down"], check=True, timeout=5)


def restore():
    # Also called on start and ExecStopPost: a killed process must not strand the port down.
    if not STATE.exists():
        return []
    state = json.loads(STATE.read_bytes())
    index = state["pending"]
    if index is not None:
        if (not same_device() or int((NIC / "ifindex").read_text()) != index
                or ip_json("link", "show", "dev", IFACE)[0]["ifindex"] != index):
            raise RuntimeError("Cannot restore: onboard interface identity changed")
        set_link(True)
        save(state["attempts"], None)
        logging.info("%s administratively up", IFACE)
    return state["attempts"]


def verify_recovery():
    initial = None
    current = None
    for _ in range(15):
        time.sleep(1)
        current = sample()
        if current is None:
            initial = None
            continue
        if initial and current.packets > initial.packets and current.octets > initial.octets:
            result = peers() if port_matches() else None
            if result == (0, 0):
                logging.info("recovered: %s -> %s peers=%s", initial, current, result)
            else:
                logging.warning("RX resumed but peer check incomplete: %s peers=%s", current, result)
            return
        initial = current
    logging.error("no RX progress after recovery: %s", current)


class Watch:
    def __init__(self):
        self.history = deque(maxlen=WINDOW // INTERVAL + 1)
        self.attempts = restore()
        self.next_check = 0

    def tick(self):
        now = time.monotonic()
        current = sample()
        if current is None or now < 90:
            self.history.clear()
            return
        if self.history:
            stamp, previous = self.history[-1]
            if (current.receive != previous.receive or current.sent < previous.sent
                    or not 0 < now - stamp <= 2 * INTERVAL):
                self.history.clear()
        self.history.append((now, current))
        if now < self.next_check or not stalled(self.history):
            return
        self.next_check = now + 30
        self.attempts = [t for t in self.attempts if now - t < 3600]
        if len(self.attempts) >= 2 or (self.attempts and now - self.attempts[-1] < COOLDOWN):
            logging.warning("RX stalled, rate limited: %s", current)
            return
        if not port_matches():
            logging.warning("RX stalled, unexpected PC2 identity, address or routes")
            return
        result = peers()
        logging.warning("suspect RX stall: %s -> %s peers=%s", self.history[0][1], current, result)
        self.history.clear()
        if result != (1, 1) or not port_matches() or not control_idle():
            logging.warning("deferred: peer reachable, uncertain probe or receiver not idle")
            return
        final = sample()
        if (not final or final.receive != current.receive or final.missed == current.missed
                or final.sent <= current.sent or time.monotonic() - now > 10):
            logging.info("stall did not persist through probes: %s", final)
            return
        self.attempts.append(time.monotonic())
        save(self.attempts, final.index)
        logging.warning("cycling only %s: %s", IFACE, final)
        try:
            set_link(False)
        finally:
            restore()
        verify_recovery()


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if sys.argv[1:] == ["--restore"]:
        restore()
        return
    watch = Watch()
    logging.info("watching %s: %ss stalled RX window", IFACE, WINDOW)
    while True:
        try:
            watch.tick()
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            # Discard broken samples. If a down/up sequence was interrupted, retry up
            # before accepting more samples; systemd retries if restoration itself fails.
            watch.history.clear()
            watch.attempts = restore()
            logging.warning("check deferred: %s", exc)
            time.sleep(10)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
