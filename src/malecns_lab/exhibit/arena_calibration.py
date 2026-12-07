"""Explicit operator translation of a verified coordinate frame; never a new odometry source."""
import json
import os
from pathlib import Path
import tempfile
from uuid import UUID

from .arena import ArenaBlocked, checked_pose

NOT_IDLE = "请先将机器人放在场地中心并保持静止"
NOT_READY = "当前连接没有可标定的活动区定位"
EXPIRED = "连接或模式已更新，请重新进入设置"
UNKNOWN = "未收到标定回执，请查看小地图后再操作"


def effective_origin(path, identity, boot):
    boot = checked_pose(boot)
    try:
        row = json.loads(path.read_bytes())
        xy = row["xy"]
        if row["identity"] != identity or row["boot"] != list(boot) or len(xy) != 2:
            raise ValueError("frame mismatch")
        return checked_pose((*xy, *boot[2:]))
    except FileNotFoundError:
        return boot
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ArenaBlocked(NOT_READY) from exc


def save_center(path, identity, boot, pose):
    boot, pose = checked_pose(boot), checked_pose(pose)
    effective_origin(path, identity, boot)  # A damaged or replaced frame is not permission to rebase.
    row = dict(identity=identity, boot=boot, xy=pose[:2])
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as out:
        tmp = Path(out.name)
        try:
            json.dump(row, out, allow_nan=False)
            out.flush()
            os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def board_path(state, identity):
    boot, writer = identity
    if str(UUID(boot)) != boot or not isinstance(writer, str) or not writer:
        raise ArenaBlocked(NOT_READY)
    return state / "arena-origins" / (boot + ".center.json")


def board_center(state, identity, now):
    from .arena import POSE_AGE
    from .arena_store import run_directory
    from .boot_identity import private_json
    frame = private_json(run_directory(state) / "live.json")
    path = board_path(state, identity)
    if (frame["identity"] != identity or not 0 <= now - frame["t"] <= POSE_AGE
            or path.with_suffix("").with_suffix(".blocked").exists()):
        raise ArenaBlocked(NOT_READY)
    if frame.get("still") is not True:
        raise ArenaBlocked(NOT_IDLE)
    save_center(path, identity, frame["origin"], frame["pose"])
