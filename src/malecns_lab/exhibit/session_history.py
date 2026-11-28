"""Operator-local evidence that the exact previous X2 sender was reaped; no ROS calls."""
import json
import math
import os
from pathlib import Path
import re
import time


def source_name(sid):
    return "node.malecns_" + sid[:12]


def _boot():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def exit_receipt(sid, returncode):
    # Called by the supervisor only after poll()/wait(), never on a shutdown request.
    return dict(version=1, session=sid, boot=_boot(), mono=time.monotonic(), returncode=returncode)


def _private_dir(p):
    s = p.stat()
    return p.is_dir() and not p.is_symlink() and s.st_uid == os.getuid() and not s.st_mode & 0o022


def _file(p, max_bytes):
    s = p.lstat()
    if p.is_symlink() or not p.is_file() or s.st_uid != os.getuid() or s.st_size > max_bytes:
        raise ValueError("invalid local session record")
    return p.read_bytes()


def _recent(t):
    return type(t) in (float, int) and math.isfinite(t) and 0 <= time.monotonic() - t < 86400


def _legacy_reaped(root, sid):
    # Old versions have no exit receipt. Only the *same supervisor* starting a
    # different child after observing this exact child's exit proves replacement.
    # A stale heartbeat, shutdown marker or failed action alone proves nothing.
    instance = None
    reaped = False
    for line in _file(root.parent / "events.jsonl", 2_000_000).splitlines():
        e = json.loads(line)
        if e.get("kind") != "system": continue
        data = e["data"]; stage = data.get("target_status"); s = data.get("session")
        if s == sid and stage == "starting":
            instance = e["instance"]; reaped = False
        elif instance and e["instance"] == instance:
            if s == sid and stage in ("error", "off"): reaped = True
            if s != sid and stage == "starting" and reaped and re.fullmatch(r"[a-f0-9]{32}", s or ""):
                # Do not import evidence across host reboots or clock discontinuities.
                return _recent(e["mono"]) and abs(time.time()-time.monotonic() - (e["wall"]-e["mono"])) < 3
    return False


def reaped_source(runs, name):
    match = re.fullmatch(r"node\.malecns_([a-f0-9]{12})", name)
    if not match: return False
    try:
        runs = Path(runs)
        roots = list(runs.glob("*/robot-" + match[1] + "*"))
        if len(roots) != 1: return False   # includes a possible 48-bit prefix collision
        root = roots[0]; sid = root.name[6:]
        if (not re.fullmatch(r"[a-f0-9]{32}", sid) or source_name(sid) != name or
                root.resolve() != root or not all(_private_dir(p) for p in (runs, root.parent, root))):
            return False
        reg = json.loads(_file(root / "bridge_registration.json", 8192))
        if not (reg["session_id"] == sid and reg["run_id"] == root.name and reg["mode"] == "interactive"
                and reg["target"] == "real" and reg["simulation_only"] is False
                and reg.get("transport","wired") in ("wired","pc2-local")):
            return False
        path = root / "worker-exit.json"
        if not path.exists() and not path.is_symlink(): return _legacy_reaped(root, sid)
        e = json.loads(_file(path, 4096))
        return (e["version"] == 1 and e["session"] == sid and e["boot"] == _boot()
                and type(e["returncode"]) is int and _recent(e["mono"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError):
        return False
