"""Factory MIMIC routines. Not upper-body presets, LinkCraft works or Agent tools."""
from dataclasses import dataclass
import math

from .arena import ArenaBlocked, POSE_AGE, checked_pose, relative
from .handoff import FRESH


@dataclass(frozen=True)
class Dance:
    label: str
    tag: str


# Explicit matches only. GetMcMotions also returns jumps, rolls and other skills.
MIMIC = 2
DANCES = {
    "dance_happy": Dance("快乐崇拜", "M_KUAILECHONGBAI"),
    "dance_happy_video": Dance("快乐崇拜·视频版", "M_KUAILECHONGBAI_VIDEO"),
    "dance_charleston": Dance("查尔斯顿舞", "M_CHARLESTON_DANCE"),
    "dance_fan": Dance("扇子舞", "M_FAN_DANCE"),
    "dance_niuniu": Dance("扭扭舞", "M_NIUNIU_DANCE"),
}
DANCE_MENU = [dict(key=k, label=v.label, group="原厂舞蹈") for k,v in DANCES.items()]
DANCE_LIMIT = 300  # Observation deadline only; never evidence of a finished dance.
CENTER_REQUIRED = "请让机器人回到标定中心，面向正前方站稳。"


def installed(reply):
    ack = reply.response
    if ack.header.code != 0 or ack.state.value != 1:
        return []
    tags = {m.tag for m in reply.motion if m.type.value == MIMIC}
    return [key for key, dance in DANCES.items() if dance.tag in tags]


def available(report):
    keys = report.get("dances")
    return [key for key in DANCES if key in keys] if isinstance(keys, list) else []


def check_start(origin, pose, speed, yaw_rate, age, velocity_xy=None, *, manual_open_action=False):
    # An entry condition, not a claim that a built-in trajectory fits a rectangle.
    checked_pose(pose)
    if not (0 <= age <= POSE_AGE and 0 <= speed <= .05 and abs(yaw_rate) <= .10
            and (velocity_xy is None or math.hypot(*velocity_xy) <= .05)):
        raise ArenaBlocked("请等机器人站稳后再试。")
    if origin is None:
        if manual_open_action is True: return
        raise ArenaBlocked(CENTER_REQUIRED)
    xy, heading = relative(origin, pose)
    if not (math.hypot(*xy) <= .25 and heading[0] >= math.cos(math.radians(10))):
        raise ArenaBlocked(CENTER_REQUIRED)


class FactoryPlayer:
    """Optional PC2 service clients. Missing firmware must not break the other controls."""
    def __init__(self, link, prefix, query_type, play_type):
        self.link = link
        self.query_type, self.play_type = query_type, play_type
        self.listing = link.node.create_client(query_type, prefix + "GetMcMotions")
        self.player = link.node.create_client(play_type, prefix + "SetMcMotion")
        self.keys = []
        self.pending = None
        self.next_query = 0.

    def ready(self):
        return self.listing.service_is_ready() and self.player.service_is_ready()

    def query(self):
        r = self.query_type.Request()
        r.header.stamp = self.link.node.get_clock().now().to_msg()
        return self.listing.call_async(r)

    def poll(self, now):
        # Never block the executor: the same thread supervises the direction leases.
        if not self.ready():
            self.keys = []
            self.next_query = 0.
        if self.pending is not None:
            if self.pending.done():
                request, self.pending = self.pending, None
                try:
                    self.keys = installed(request.result()) if self.ready() else []
                except (RuntimeError, ValueError, AttributeError):
                    self.keys = []
            elif now >= self.until:
                self.pending.cancel()
                self.pending, self.keys = None, []
        if self.pending is None and now >= self.next_query and self.ready():
            self.next_query, self.until = now + 15., now + 2.
            try:
                self.pending = self.query()
            except RuntimeError:
                self.keys = []
        return list(self.keys)

    def play(self, key):
        link = self.link
        check_start(*link.arena.sample(link), manual_open_action=(
            getattr(link, "manual_open_action", False) is True and not getattr(link, "autonomous", False)))
        r = self.play_type.Request()
        r.header.stamp = link.node.get_clock().now().to_msg()
        link._source(r.input_source)
        r.motion.tag, r.motion.type.value = DANCES[key].tag, MIMIC
        r.interrupt, r.play_timestamp = False, 0
        return self.player.call_async(r)


def perform(session, key, decision):
    """Recheck the current device's inventory, then submit one non-interrupting request."""
    player = getattr(session.link, "dance_player", None)
    rejected = dict(phase="not_started", end="dance_rejected", stopped=False)
    if not player or not player.ready():
        return dict(rejected, message="原厂舞蹈接口未就绪。")
    query = player.query()
    deadline = session.clock() + 1.2
    while not query.done() and session.clock() < deadline:
        session.tick()
        session.check_handset()
        if session.end():
            query.cancel()
            raise InterruptedError()
    if not query.done() or key not in installed(query.result()):
        query.cancel()
        return dict(rejected, message="当前机器人未确认这支舞蹈。")
    with session.tx_fence():
        session.before_send(decision)
        if not player.ready() or not session.free_body_idle(session.clock()):
            return dict(rejected, message="请等机器人站稳后再试。")
        sent = session.clock()
        future = player.play(key)
    while not future.done():
        if session.clock() - sent >= 2. or not session.alive():
            raise RuntimeError("未收到舞蹈回执，请现场确认。")
        session.tick()
        session.check_handset()
    ack = future.result().response
    if ack.header.code != 0 or ack.status.value in (2, 3, 5, 100):
        return dict(rejected, message="运控未接受这支舞蹈。")
    return observe(session, DANCES[key].tag, sent)


def observe(session, tag, sent):
    # A successful RPC isn't proof of playback. Don't release the manual slot on
    # upper-body IDLE alone: a full-body routine can still be moving the base.
    link = session.link
    playing = False
    while session.clock() - sent < DANCE_LIMIT:
        session.tick()
        session.check_handset()
        if session.end():
            return dict(phase="accepted", end="dance_accepted", stopped=False,
                        message="舞蹈已提交，请在现场确认机器人状态。")
        now = session.clock()
        if not link.mc or not 0 <= now - link.mc[0] <= FRESH:
            raise RuntimeError("舞蹈反馈中断，请现场确认。")
        stamp, state = link.mc
        motion = state.motion_status
        if stamp <= sent:
            continue
        if motion.player_state.value == 4:
            raise RuntimeError("原厂舞蹈播放器报错。")
        if motion.player_state.value in (1, 2) and (motion.type.value != MIMIC or motion.motion != tag):
            raise RuntimeError("运控正在播放其他动作，未确认本次舞蹈结束。")
        if motion.type.value == MIMIC and motion.motion == tag and motion.player_state.value == 2:
            playing = True
            session.feedback(True, dance_playing=True)
        elif (not link.reason(idle=True, gate="standby") and session.free_body_idle(now)
              and motion.player_state.value == 0 and motion.type.value != MIMIC):
            if playing:
                return dict(phase="completed", end="dance_played", stopped=True, message="舞蹈播放结束。")
            if now - sent >= 8.:
                return dict(phase="accepted", end="dance_accepted", stopped=False,
                            message="运控已接收，未确认舞蹈播放。")
    raise RuntimeError("未确认舞蹈结束，请现场确认。")
