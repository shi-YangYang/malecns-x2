"""PC2's read-only view of pin + expiring, host-boot-bound evidence; no DDS learning."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import time

from .mc_profile import PROFILE, WireProfile

DIRECTORY = Path("/run/malecns-writer-proof")
PIN_DIRECTORY = Path("/etc/malecns-writer-pin")
BOOT_FILE = Path("/proc/sys/kernel/random/boot_id")
FIRMWARE = "release-lx2501_3_t2d5-soc0-v1.1.5"
TTL = 6.0
PIN_FIELDS = ("robot", "board", "pc2", "host_key")
WAIT = "正在核验本次开机的运控和里程计来源"
MISMATCH = "本次运控或里程计发布端与运控板记录不一致，动作未开放"


def boottime():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def private_json(path):
    # The runtime directory is private on the host and mounted read-only in the worker.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        if (st.st_uid != os.getuid() or st.st_mode & 0o077 or not stat.S_ISREG(st.st_mode)
                or not 0 < st.st_size <= 4096):
            raise ValueError("invalid proof file")
        return json.loads(f.read(4097))


def enrollment(root=PIN_DIRECTORY):
    pin = private_json(root / "enrollment.json")
    # Older enrollments recorded mc.state's per-run process_hash as "build".
    # It is not a firmware digest. Normalize in memory; leave the field copy intact.
    if isinstance(pin, dict):
        pin.pop("build", None)
    if (not isinstance(pin, dict) or set(pin) != {*PIN_FIELDS, "firmware", "profile"}
            or pin["firmware"] != FIRMWARE or pin["profile"] != PROFILE
            or not all(isinstance(pin[k], str) and re.fullmatch(r"[0-9a-f]{64}", pin[k]) for k in PIN_FIELDS)):
        raise ValueError("未登记这台 X2 的运控来源")
    return pin


def parse_proof(p):
    if (not isinstance(p, dict) or any(not isinstance(p.get(k), str) or
            not re.fullmatch(r"[0-9a-f]{64}", p[k]) for k in ("robot", "board", "build"))
            or p.get("firmware") != FIRMWARE
            or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", str(p.get("boot", "")))
            or not re.fullmatch(r"log_[0-9]{8}_[0-9]{6}", str(p.get("log", "")))
            or type(p.get("pid")) != int or type(p.get("ticks")) != int or min(p["pid"], p["ticks"]) <= 0):
        raise ValueError("运控板未提供本次运行的原厂记录")
    wire = WireProfile.parse({**p, "profile": PROFILE})
    if (not wire or wire.endpoints[0][0] != f"mc_ros2_node{p['pid']}" or
            any(not e[2].endswith("0"*16) for e in wire.endpoints)):
        raise ValueError("运控板记录不完整")
    return wire


class BootWireProfile:
    def __init__(self, root=DIRECTORY, *, pin_root=PIN_DIRECTORY, host_boot=None, clock=boottime):
        self.root, self.clock = root, clock
        self.pin = enrollment(pin_root)
        self.host_boot = host_boot or BOOT_FILE.read_text().strip()
        self.identity, self.reason = None, WAIT
        self.arena_identity, self.arena_startup = None, False

    def matches(self, node):
        self.identity, self.reason = None, WAIT
        self.arena_identity, self.arena_startup = None, False
        try:
            rec = private_json(self.root / "current.json")
            deadline = rec["expires"]
            if (rec["pc2_boot"] != self.host_boot or type(deadline) not in (int, float)
                    or not math.isfinite(deadline) or not 0 < deadline - self.clock() <= TTL
                    or not re.fullmatch(r"[0-9a-f]{32}", rec["stream"])):
                return False
            p = rec["proof"]
            wire = parse_proof(p)
            if any(p[k] != self.pin[k] for k in ("robot", "board", "firmware")):
                return False
            self.reason = MISMATCH
            if not wire.matches(node): return False
            self.identity = (rec["stream"], p["boot"], p["pid"], p["ticks"], p["build"], wire.endpoints)
            # Ignore the proof transport nonce/stream; only a robot boot creates a new origin.
            writer = hashlib.sha256(json.dumps([p["robot"], *self.identity[2:]]).encode()).hexdigest()
            self.arena_identity = (p["boot"], writer)
            ages = (p.get("boot_age_s"), p.get("writer_age_s"))
            self.arena_startup = (all(type(t) in (float,int) and math.isfinite(t) for t in ages)
                                  and 0 <= ages[1] <= ages[0] <= 120-TTL and ages[1] <= 35-TTL)
            return True
        except (OSError, ValueError, TypeError, KeyError):
            return False
