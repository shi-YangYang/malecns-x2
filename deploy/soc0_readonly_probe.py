"""Forced SSH command on SOC0: read only this boot's two MC writer identities.

No ROS, no control services and no caller-supplied paths or commands. Each reply
is tied to a PC2 challenge; reconnecting cannot replay a previous boot's reply.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
import uuid

ROOT = Path("/agibot/data")
PROC = Path("/proc")
TOPICS = {"mc": ("/aima/mc/common/state", "aimdk_msgs/msg/McCommonState"),
          "odom": ("/aima/mc/leg_odometry", "nav_msgs/msg/Odometry")}
LIMIT = 768 * 1024


def require(condition):
    if not condition:
        raise ValueError("unverified OEM record")


def small(path, limit=8192):
    with path.open("rb") as f:
        data = f.read(limit + 1)
    require(0 < len(data) <= limit)
    return data.decode().strip()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def procstat(pid):
    text = small(PROC / str(pid) / "stat")
    # comm can contain spaces or parentheses; the state field follows the final ')'.
    head, tail = text.rsplit(")", 1)
    fields = tail.split()
    require(fields[0] not in ("Z", "X"))
    return head.split("(", 1)[1], int(fields[1]), int(fields[19])


def machine():
    serial = small(Path("/agibot/protected/sn"))
    board = small(Path("/agibot/protected/board_sn"))
    machine_id = small(Path("/etc/machine-id"))
    require(len(serial) >= 5 and len(board) >= 5 and re.fullmatch("[0-9a-f]{32}", machine_id))
    return digest(serial), digest(machine_id + ":" + board)


def current():
    target = os.readlink(ROOT / "log/latest")
    require(re.fullmatch(r"/agibot/data/log/log_\d{8}_\d{6}", target))
    folder = ROOT / "log" / Path(target).name / "mc"
    state = small(ROOT / "var/em/process/mc.state")
    running = re.search(r"^  status: !Running (\d+)$", state, re.M)
    pid = re.search(r"^  pid: (\d+)$", state, re.M)
    build = re.search(r"^  process_hash: ([0-9a-f]{64})$", state, re.M)
    require(running and pid and build and running[1] == pid[1])
    supervisor = int(pid[1])
    _, _, supervisor_start = procstat(supervisor)
    live = []
    for f in folder.glob("*_fastdds.log"):
        m = re.fullmatch(r"([1-9]\d*)_fastdds\.log", f.name)
        require(m and not f.is_symlink())
        child = int(m[1])
        try:
            name, parent, ticks = procstat(child)
        except (FileNotFoundError, ProcessLookupError):
            continue
        if name == "mc_main" and parent == supervisor and ticks >= supervisor_start:
            live.append((child, ticks, f))
    require(len(live) == 1)
    child, ticks, source = live[0]
    boot = str(uuid.UUID(small(PROC / "sys/kernel/random/boot_id")))
    fw = json.loads(small(ROOT / "ota/var/sota/pkg/agibot_manifest.json"))["variant"]["new"]["agi_version"]
    require(small(ROOT / "info/hardware_version") == "t2d5" and fw == "release-lx2501_3_t2d5-soc0-v1.1.5")
    def inode(path):
        require(not path.is_symlink())
        st = path.stat()
        require(stat.S_ISREG(st.st_mode))
        return st.st_dev, st.st_ino
    logs = metadata_files(folder)
    return (boot, target, child, ticks, supervisor, supervisor_start, build[1], fw,
            inode(source), tuple((p.name, inode(p)) for p in logs)), source, logs


def metadata_files(folder):
    # Rotation moves startup declarations into a numbered file in this run.
    archived = sorted(p for p in folder.glob("mc.log_*")
                      if re.fullmatch(r"mc\.log_[1-9]\d*_\d{8}_\d{6}", p.name))
    return (folder / "mc.log", *archived)


def startup_header(logs, pid, born):
    active = header(logs[0])
    if re.search(r"^\s*robot_name:", active, re.M):
        return active
    match = None
    for path in logs[1:]:
        with path.open("rb") as f:
            first = f.readline(256).decode(errors="replace")
            m = re.match(r"^\[([0-9-]{10} [0-9:]{8})(?:\.\d+)?\]\[\w+\]\[(\d+)\]", first)
            if not m or int(m[2]) != pid:
                continue
            stamp = time.mktime(time.strptime(m[1], "%Y-%m-%d %H:%M:%S"))
            if not -3 <= stamp - born <= 90:
                continue
            f.seek(0)
            text = f.read(LIMIT).decode(errors="replace")
            if re.search(r"^\s*robot_name:", text, re.M):
                require(match is None)
                match = text
    require(match is not None)
    return match


def header(path):
    with path.open("rb") as f:
        return f.read(LIMIT).decode(errors="replace")


def dotted(text, count):
    parts = text.split(".")
    require(len(parts) == count and all(re.fullmatch(r"[0-9a-fA-F]{1,2}", p) for p in parts))
    return bytes(int(p, 16) for p in parts)


def writers(pid, born, metadata, fastdds):
    require(re.search(r"^\s*robot_name: lx2501_3_t2d5\s*$", metadata, re.M))
    for topic, ty in TOPICS.values():
        require(re.search(r"^\|\s*" + re.escape(topic) + r"\s*\|\s*ros2:" + re.escape(ty)
                          + r"\s*\|\s*MotionControlModule\s*\|", metadata, re.M))
    name = f"mc_ros2_node{pid}"
    prefixes, entities = set(), {key: set() for key in TOPICS}
    for line in fastdds.splitlines():
        if f"[{pid}]" not in line:
            continue
        m = re.search(r'RTPSParticipant "(mc_ros2_node\d+)" with guidPrefix: ([0-9a-f.]+) ', line)
        if m:
            require(m[1] == name)
            prefixes.add(dotted(m[2], 12))
        else:
            if "-> newLocalWriterProxyData" not in line: continue
            m = re.search(r"Adding ([0-9a-f.]+) in topic rt(/[^ ]+) ", line)
            if not m: continue
            key = next((key for key, (topic, _) in TOPICS.items() if m[2] == topic), None)
            if key is None: continue
            entities[key].add(dotted(m[1], 4))
        # Reject an old log reused by a different process with the same numeric PID.
        stamp = time.mktime(time.strptime(line[:19], "%Y-%m-%d %H:%M:%S"))
        require(-3 <= stamp - born <= 90)
    require(len(prefixes) == 1 and all(len(x) == 1 for x in entities.values()))
    prefix, = prefixes
    require(any(prefix) and entities["mc"] != entities["odom"])
    return {key: {"name": name, "ns": "/", "type": ty,
                  "gid": (prefix + next(iter(entities[key])) + bytes(8)).hex()}
            for key, (_, ty) in TOPICS.items()}


def sample(cache):
    epoch, dds, logs = current()
    if epoch != cache.get("epoch"):
        boot, tag, pid, ticks, _, _, build, fw = epoch[:8]
        bt = re.search(r"^btime (\d+)$", small(PROC / "stat", 1024*1024), re.M)
        require(bt)
        born = int(bt[1]) + ticks / os.sysconf("SC_CLK_TCK")
        pair = writers(pid, born, startup_header(logs, pid, born), header(dds))
        robot, board = machine()
        require(current()[0] == epoch)
        cache.update(epoch=epoch, proof=dict(robot=robot, board=board, firmware=fw, build=build,
                     boot=boot, pid=pid, ticks=ticks, log=Path(tag).name, **pair))
    age = time.clock_gettime(time.CLOCK_BOOTTIME)
    return dict(cache["proof"], boot_age_s=age, writer_age_s=age-epoch[3]/os.sysconf("SC_CLK_TCK"))


def main():
    cache = {}
    while True:
        challenge = sys.stdin.buffer.readline(34)
        if not re.fullmatch(rb"[0-9a-f]{32}\n", challenge): return
        try:
            proof = sample(cache)
        except (OSError, ValueError, KeyError, IndexError, TypeError, OverflowError):
            cache.clear()
            proof = None
        print(json.dumps({"nonce": challenge.decode().strip(), "proof": proof},
                         separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
