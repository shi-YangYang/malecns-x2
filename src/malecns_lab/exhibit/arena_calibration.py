"""An operator defines both axes. Raw odometry (even a valid boot pose) is not a calibration."""
import json
import os
from pathlib import Path
import tempfile
from uuid import UUID

from .arena import ArenaBlocked, POSE_AGE, checked_pose

NOT_IDLE = "请先将机器人放在场地中心并保持静止"
NOT_READY = "当前连接没有可标定的活动区定位"
NEEDS_CENTER = "请先在设置中标定场地中心和正前方"
EXPIRED = "连接或模式已更新，请重新进入设置"
UNKNOWN = "未收到标定回执，请查看小地图后再操作"


def reference(value):
    # On PC2 this is a continuous odometry epoch. In simulation it is the verified reset seed.
    return UUID(value).hex if isinstance(value, str) else list(checked_pose(value))


def effective_origin(path, identity, frame, *, allow_missing=False):
    try:
        row = json.loads(path.read_bytes())
        if row.get("schema") != 2 or row["identity"] != identity:
            raise ArenaBlocked(NEEDS_CENTER)
        if row["frame"] != reference(frame):
            if allow_missing: return None
            raise ArenaBlocked(NEEDS_CENTER)
        return checked_pose(row["origin"])
    except FileNotFoundError:
        if allow_missing: return None
        raise ArenaBlocked(NEEDS_CENTER) from None
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ArenaBlocked(NEEDS_CENTER) from exc


def save_center(path, identity, frame, pose):
    row = dict(schema=2, identity=identity, frame=reference(frame), origin=checked_pose(pose))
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
    return state / "arena-origins" / (boot + ".field-center.json")


def raw_frame(state, identity, now, max_age=POSE_AGE):
    from .arena_store import run_directory
    from .boot_identity import private_json
    frame = private_json(run_directory(state) / "live.json")
    if (frame["identity"] != list(identity) or not 0 <= now-frame["t"] <= max_age
            or UUID(frame["epoch"]).hex != frame["epoch"]):
        raise ArenaBlocked(NOT_READY)
    return frame


def board_center(state, expected, now):
    boot, writer, epoch = expected
    identity = [boot, writer]
    frame = raw_frame(state, identity, now)
    if epoch != frame["epoch"]:
        raise ArenaBlocked(EXPIRED)
    if frame.get("still") is not True:
        raise ArenaBlocked(NOT_IDLE)
    save_center(board_path(state, identity), identity, epoch, frame["pose"])
