"""Read-only visitor context. Only verified, round-scoped body events become annotations."""
import json
import math
import re
import time

from .agent_policy import normal
from .arena_view import from_wire
from .contract import PRESETS
from .drive import DIRECTIONS


def position(app, sid):
    """Sample the existing map, not the last command or a previous connection."""
    read = getattr(app, "arena_frame", None)
    if not sid or not callable(read):
        return None
    try:
        frame = read(sid)
    except (OSError, ValueError):
        return None
    valid_after = getattr(app, "agent_pose_valid_after", None)
    if (getattr(app, "calibrating", False) is True or
            type(valid_after) in (float, int) and time.monotonic() < valid_after):
        return None
    if not isinstance(frame, dict) or frame.get("session") != sid:
        return None
    pose = from_wire(frame.get("pose"), now=0, elapsed=0)
    if pose is not None:
        return {k: pose[k] for k in ("forward_m", "left_m", "yaw_deg")}
    return None


def body_event(cue, phase, metrics, *, movement_seen=False):
    if cue in PRESETS and phase in ("accepted", "completed"):
        # The factory player's acceptance does not prove it finished playing.
        return dict(kind="gesture", cue=cue, label=PRESETS[cue]["label"], status=phase)
    measured = movement_seen or (phase == "released" and metrics.get("measured") is True)
    if cue not in DIRECTIONS or not (phase == "completed" or measured):
        return None
    result = dict(kind="movement", cue=cue, status=phase)
    for key in ("forward_m", "lateral_m", "yaw_deg"):
        value = metrics.get(key)
        if type(value) in (float, int) and math.isfinite(value):
            result[key] = round(value, 3)
    return result


def asks_position(text):
    if not isinstance(text, str):
        return False
    q = normal(text).strip(" ,，。.!?！？")
    return bool(re.fullmatch(
        r"(?:(?:x|艾克斯|点点)[,， ]*)?(?:请问|告诉我)?(?:你|机器人|x|艾克斯|点点)?(?:现在|当前)?(?:的)?"
        r"(?:在哪(?:里|儿)?|在什么位置|位置在哪(?:里|儿)?|(?:位置|坐标)(?:是多少|是什么)?)"
        r"|where (?:are you|is (?:x|pip|the robot))(?: (?:right )?now)?"
        r"|what(?:'s| is) (?:your|the robot[’']s) (?:current )?(?:position|location)"
        r"|what are your (?:current )?coordinates", q))


# A displayed round is a reference, not a reason to attach it to unrelated questions.
_PAST = re.compile(r"刚才|刚刚|上一[次轮]|这[次轮]|刚[走转做挥]|[走转]了(?:多[远少]|几)|\b(?:just|last|previous|that|did|have you)\b")
_MOVE = re.compile(r"走|移动|前进|后退|倒退|转[向弯了]|[左右]转|位移|多远|几米|多少度|\b(?:walk\w*|mov(?:e\w*|ing)|turn\w*|travel\w*|distance|far|degrees)\b")
_GESTURE = re.compile(r"动作|表演|挥手|鞠躬|比心|鼓掌|敬礼|\b(?:gestur\w*|perform\w*|wav(?:e\w*|ing)|bow\w*|clap\w*|salut\w*)\b")
_GENERAL = re.compile(r"刚才[呢？?]?$|发生了什么|刚才怎么样|what (?:just )?happened")


_SCIENCE = re.compile(r"果蝇|昆虫|神经元|突触|\b(?:flies|fruit fly|insects?|neurons?|synapses?)\b")
_ROBOT = re.compile(r"机器人|机身|点点|艾克斯|里程计|\b(?:robot|x|pip|odometry)\b")


def related_event(state, visible, q):
    cur = state.get("current") or {}
    if not visible or cur.get("id") != visible or not (_PAST.search(q) or _GENERAL.fullmatch(q)):
        return None
    event = next((m["robot_event"] for m in reversed(state.get("messages", ()))
                  if m.get("request_id") == visible and m.get("robot_event")), None)
    if not event or (_SCIENCE.search(q) and not _ROBOT.search(q)):
        return None
    relevant = _MOVE if event["kind"] == "movement" else _GESTURE
    return event if relevant.search(q) or _GENERAL.search(q) or (event.get("label") and event["label"] in q) else None


def describe_event(event, lang):
    """Describe the recorded result even when no language model is available."""
    en = lang == "en"
    if event["kind"] == "gesture":
        if event["status"] == "accepted":
            return ("The player accepted the gesture; completion wasn’t confirmed." if en else
                    f"播放器已接单「{event['label']}」，尚未确认播放完成。")
        return "The player confirmed that the gesture finished." if en else f"播放器已确认「{event['label']}」完成。"
    parts = ["Movement was measured." if en else "这轮测到了移动。"]
    if "forward_m" in event:
        parts.append((f"Forward displacement: {event['forward_m']:.2f} m." if en else
                      f"前向位移 {event['forward_m']:.2f} 米。"))
    if "yaw_deg" in event:
        parts.append(f"Heading change: {event['yaw_deg']:.0f}°." if en else f"转角 {event['yaw_deg']:.0f}°。")
    if pose := event.get("end_position"):
        f, l = pose["forward_m"], pose["left_m"]
        parts.append(f"End position: forward {f:.2f} m, left {l:.2f} m from the origin." if en else
                     f"结束时相对原点的前向坐标为 {f:.2f} 米，左向坐标为 {l:.2f} 米。")
    return (" " if en else "").join(parts)


def system_rules():
    return ("聊天和自主动作始终受边界约束；只有工作人员手动不限区行走例外。运动与表演不能叠加。"
            "支持浏览脑区和神经元、读取本轮脑活动、查询展馆天气和科学新闻、请求短走、转向、已登记的肢体动作和头屏表情。"
            "支持不等于此刻已获授权。普通问答不要播报机身状态。"
            "如有本轮机身回执，forward_m、lateral_m、yaw_deg 是该轮的位移或转角；"
            "end_position 是回执时相对原点的位置（正前、正左、左转为正），不是实时定位。"
            "accepted 只代表已接单，released 只代表输入已结束，不代表停稳。缺测不要推算。")


def receipt_note(event):
    return "本轮机身回执：" + json.dumps(event, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
