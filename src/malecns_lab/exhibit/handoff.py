"""Read-only evidence for a supervised X2 handoff; importing this module does not open ROS."""
from collections import deque
import math
import time
from .mc_profile import MC, ODOM, STABLE, MOVING, SAFE

VELOCITY = "/aima/mc/locomotion/velocity"
FRESH = .55
RC_GAP = .30                 # The hand controller sends ~50 Hz on this X2.
STILL_FOR = .45              # Independent pose and odometry evidence before starting.
SDK_PRIORITY = 40            # Never raise above the physical controller.
ACK_WINDOW = .45             # One deliberate first command, never retry to obtain ownership.
SOURCE_TIMEOUT_MS = 1000
HANDSET_TAKEOVER = "handset_takeover"
WALK_ENTRY_WINDOW = .70       # Hard deadline for full MOVING confirmation, even during an entry stream.
ENTRY_FRAME_AGE = .15         # Native MC publishes at 10 Hz; don't bridge a missing entry frame.


class RoutineWait(str):
    """Readiness veto during normal execution, not a loss of operator authority."""


PLAYER_BUSY = RoutineWait("等待机器人结束当前动作")
BODY_SETTLING = RoutineWait("等待机器人持续站稳")


def free_wait(report):
    # Old receivers have no typed bit: recognize only these exact, known vetoes.
    return (report["free_wait"] is True if "free_wait" in report else
            report.get("reason") in (PLAYER_BUSY, BODY_SETTLING))


def heading_delta(before, after):
    """World-vertical twist of q_now * inverse(q_start), independent of the fixed IMU mount."""
    x,y,z,w = after
    a,b,c,d = before
    vertical = -w*c - x*b + y*a + z*d
    scalar = w*d + x*a + y*b + z*c
    if math.hypot(vertical, scalar) < 1e-6:
        raise ValueError("里程计姿态未确认")
    return math.remainder(2*math.atan2(vertical, scalar), math.tau)


def stamp_ns(m):
    return m.header.stamp.sec * 10**9 + m.header.stamp.nanosec


class RcNeutral:
    """A name or silence is not a neutral stick. Require a continuous, dated stream of zeros."""
    def __init__(self):
        self.last = self.start = None         # (local monotonic receipt, robot stamp in ns)
        self.epoch = 0
        self.handset_generation = 0  # Only positive evidence of manual input, not a generic fault.

    def invalidate(self):
        self.epoch += 1
        self.start = None

    def handset(self):
        self.handset_generation += 1
        self.invalidate()

    def receive(self, msg):
        if msg.source != "rc":
            return
        now, stamp = time.monotonic(), stamp_ns(msg)
        if stamp <= 0 or (self.last and stamp <= self.last[1]):
            self.invalidate()
            return
        if self.last and (now - self.last[0] > RC_GAP or (stamp-self.last[1])*1e-9 > RC_GAP):
            self.invalidate()
        self.last = now, stamp
        axes = (msg.forward_velocity, msg.lateral_velocity, msg.angular_velocity)
        if not all(map(math.isfinite, axes)):
            self.invalidate()
        elif any(axes):
            self.handset()
        elif self.start is None:
            self.start = self.last

    def reason(self, mc_stamp, timeout_ms):
        if (not self.last or not 0 <= time.monotonic()-self.last[0] <= RC_GAP
                or abs(self.last[1]-mc_stamp) > FRESH*1e9):
            return "等待手柄的新鲜速度反馈"
        if self.start is None:
            return "手柄正在操作或采样异常，已让出控制"
        duration = max(1., timeout_ms / 1000.) + .20
        if min(self.last[0]-self.start[0], (self.last[1]-self.start[1])*1e-9) < duration:
            return "等待手柄持续回中"
        return None


class RetiredSource:
    """Standby evidence only. A previous sender is never the owner of a new grip."""
    def __init__(self, proof):
        self.proof = proof
        self.initial = None
        self.name = self.since = self.last = None
        self.veto = False

    def select(self, name, own):
        if self.initial is None:
            self.initial = name
            if name not in ("", "rc", own) and self.proof and self.proof(name):
                self.name = name
        if self.name and name != self.name and not self.veto:
            self.veto = True  # never re-arm if a previous name reappears
            return name != own
        return False

    def traffic(self, msg, own):
        if msg.source in (own, "rc") or self.veto: return False
        nonzero = any(v != 0. for v in (msg.forward_velocity, msg.lateral_velocity, msg.angular_velocity))
        if ((self.initial is None and self.proof and (nonzero or msg.source.startswith("node.malecns_")))
                or (self.name and (msg.source == self.name or nonzero))):
            self.veto = True
            return True
        return False

    def graph(self, publishers):
        if not self.name or self.veto: return False
        now = time.monotonic()
        seen = self.since is not None
        if not publishers or "malecns_x2_" + self.name.removeprefix("node.malecns_") in publishers:
            self.since = None
        elif self.last is None or now - self.last > FRESH or not seen:
            self.since = now
        self.last = now
        return seen and self.since is None

    def reason(self, src):
        if src.name != self.name: return "其他控制源正在使用机器人"
        if self.veto: return "检测到控制源活动或切换，未接管上场连接"
        if (src.priority, src.timeout) != (SDK_PRIORITY, SOURCE_TIMEOUT_MS):
            return "上场控制源参数与本机记录不符"
        now = time.monotonic()
        if (self.since is None or self.last is None or now-self.last > FRESH
                or self.last-self.since < SOURCE_TIMEOUT_MS/1000. + .20):
            return "正在确认上场发送器已退出"
        return None


def fsm_state(msg):
    return getattr(getattr(msg, "fsm_state", None), "current_state", None)


class PhysicalFeedback:
    """The worker and --check use exactly the same telemetry and action gates."""
    def __init__(self, source=None, *, retired_proof=None, wire_profile=None):
        self.source = source
        self.mc = self.odom = None
        self.stamps = {}
        self.attitudes = deque()
        self.unique = False
        self.wire_profile, self.profile_ok, self.profile_epoch = wire_profile, False, None
        self.rc = RcNeutral()
        self.retired = RetiredSource(retired_proof)
        self.rc_timeout = SOURCE_TIMEOUT_MS
        self.rc_priority = None  # MC reports a priority only for the selected source.
        self.stand_since = self.still_since = None

    def _new(self, key, msg):
        ns = stamp_ns(msg)
        if ns <= self.stamps.get(key, 0):
            return False
        self.stamps[key] = ns
        return True

    def _mc(self, msg):
        if not self.profile_ok: return
        if self._new(MC, msg):
            src = msg.input_source
            if self.retired.select(src.name, self.source):
                self.rc.invalidate()
            if self.mc and fsm_state(self.mc[1]) in (STABLE, MOVING) and fsm_state(msg) not in (STABLE, MOVING):
                self.rc.invalidate()  # protection cannot clear and revive a held direction
            if self.mc and self.mc[1].input_source.name != src.name:
                old = self.mc[1].input_source.name
                if old and src.name == "rc":
                    self.rc.handset()
                elif old == self.source or src.name not in ("", "rc", self.source):
                    self.rc.invalidate()       # Even a short takeover invalidates the old grip.
            if src.name == "rc":
                self.rc_timeout = src.timeout
                self.rc_priority = src.priority
            now = time.monotonic()
            if not (msg.body_status.value == 1 and msg.action_info.action_desc == "STAND_DEFAULT"
                    and msg.action_info.status.value == 100 and msg.motion_status.player_state.value == 0
                    and fsm_state(msg) == STABLE):
                self.stand_since = None
            elif self.stand_since is None or not self.mc or now-self.mc[0]>FRESH:
                self.stand_since = now
            self.mc = now, msg

    def velocity_sample(self, msg):
        if not self.profile_ok: return
        if self.retired.traffic(msg, self.source): self.rc.invalidate()
        self.rc.receive(msg)

    def sample_graph(self, node):
        self.unique = all(node.count_publishers(t) == 1 for t in (MC, ODOM))
        matched = bool(self.unique and self.wire_profile and self.wire_profile.matches(node))
        epoch = getattr(self.wire_profile, "identity", None) if matched else None
        if self.profile_ok != matched or self.profile_epoch != epoch:
            self.profile_ok, self.profile_epoch = matched, epoch
            self.rc.invalidate()
            self.rc_priority = None
            self.rc_timeout = SOURCE_TIMEOUT_MS
            self.mc = self.odom = self.stand_since = self.still_since = None
            self.retired.since = self.retired.last = None
            self.stamps.clear()
            self.attitudes.clear()
        if self.profile_ok and self.retired.name and not self.retired.veto:
            publishers = {p.node_name for p in node.get_publishers_info_by_topic(VELOCITY)}
            if self.retired.graph(publishers): self.rc.invalidate()

    def rejection_frame(self):
        if not self.mc: return {}
        m = self.mc[1]
        return dict(mc_stamp_ns=stamp_ns(m), body=m.body_status.value, mode=m.action_info.action_desc,
                    status=m.action_info.status.value, fsm=fsm_state(m), player=m.motion_status.player_state.value,
                    selected=m.input_source.name, own=self.source,
                    vxy=self.odom[1] if self.odom else None, yaw_rate=self.odom[2] if self.odom else None,
                    chest_heading_rate=self.odom[5] if self.odom else None)

    def _odom(self, msg):
        if not self.profile_ok: return
        if not self._new(ODOM, msg):
            return
        old = self.odom
        self.odom = None
        if not old: self.attitudes.clear()
        if (msg.header.frame_id, msg.child_frame_id) != ("leg_odom", "lidar_imu_chest_front"):
            self.still_since = None
            return
        q = msg.pose.pose.orientation
        v, w = msg.twist.twist.linear, msg.twist.twist.angular
        pos = msg.pose.pose.position
        if (not all(map(math.isfinite, (v.x,v.y,w.z,q.x,q.y,q.z,q.w,pos.x,pos.y)))
                or abs(math.hypot(q.x,q.y,q.z,q.w)-1) > .025):
            self.still_since = None
            return
        # The chest LiDAR IMU's X axis is almost vertical on this robot. Its
        # absolute Euler yaw swings wildly during a step; angular.z also stays zero.
        attitude = (q.x,q.y,q.z,q.w)
        now, stamp = time.monotonic(), stamp_ns(msg)*1e-9
        if old and now-old[0]>FRESH: self.attitudes.clear()
        samples=self.attitudes
        while samples and stamp-samples[0][0]>.30: samples.popleft()
        samples.append((stamp,attitude))
        # Use a short physical-time baseline so sensor noise isn't differentiated at 200 Hz.
        while len(samples)>1 and stamp-samples[1][0]>=.16: samples.popleft()
        rate=None
        if stamp-samples[0][0]>=.12:
            try: rate=heading_delta(samples[0][1],attitude)/(stamp-samples[0][0])
            except ValueError:
                samples.clear();self.still_since=None;return
        self.odom = now, math.hypot(v.x,v.y), w.z, attitude, (pos.x,pos.y), rate
        if not self.stationary(): self.still_since = None
        elif self.still_since is None or not old or now-old[0]>FRESH: self.still_since=now

    def base_twist_quiet(self):
        return self.odom is not None and self.odom[1] < .025 and abs(self.odom[2]) < .04

    def stationary(self):
        return self.base_twist_quiet() and self.odom[5] is not None and abs(self.odom[5]) < .04

    def owns(self):
        return bool(self.source and self.mc and self.mc[1].input_source.name == self.source)

    def _running(self, fsm, mode):
        if not self.profile_ok or not self.mc: return False
        m = self.mc[1]
        return (fsm_state(m) == fsm and m.action_info.action_desc == mode and m.action_info.status.value == 100
                and m.body_status.value == 1 and m.motion_status.player_state.value == 0)

    def moving_confirmed(self):
        return self._running(MOVING, "LOCOMOTION_DEFAULT")

    def entering_walk(self):
        # This is not a general ready state or authority to initiate a command.
        return (self.owns() and self._running(STABLE, "LOCOMOTION_DEFAULT")
                and 0 <= time.monotonic()-self.mc[0] <= ENTRY_FRAME_AGE)

    def returning_to_stand(self):
        # The native player reports MOVING/LOCOMOTION with status 200 while
        # handing an already released gait back to STAND (about 3 s on site).
        if not self.profile_ok or not self.owns(): return False
        at, m = self.mc
        return (0 <= time.monotonic()-at <= ENTRY_FRAME_AGE and fsm_state(m) == MOVING
                and m.action_info.action_desc == "LOCOMOTION_DEFAULT" and m.action_info.status.value == 200
                and m.body_status.value == 1 and m.motion_status.player_state.value == 0)

    def standing_confirmed(self):
        return self._running(STABLE, "STAND_DEFAULT")

    def ready_reason(self, *, idle=False, gate="standby"):
        now = time.monotonic()
        if self.unique and not self.profile_ok:
            return getattr(self.wire_profile, "reason", "未匹配已核验的 X2 运控发布端，动作未开放")
        if not self.unique or not self.mc or not 0 <= now-self.mc[0] <= FRESH:
            return "等待单台 X2 的新鲜运控和腿部里程计反馈"
        m = self.mc[1]
        if gate == "await_owner": gate = "drive_start" if self.owns() else "standby"
        if gate not in ("panel_input","standby","drive_start","drive","drive_settle","preset","preset_playback","preset_settle"): return "未知实机请求"
        passive = gate in ("panel_input","drive_start", "drive_settle") and self.owns() and not idle
        locomotion = not idle and (passive or gate == "drive") and self.owns()
        fsm = fsm_state(m)
        if fsm == SAFE: return f"X2 运控报告 SAFE（{SAFE}），动作未放行"
        # A known native gait transition still vetoes the next command. Check
        # handset/source interlocks before classifying it as an ordinary wait.
        gait_wait = None
        if (m.body_status.value != 1 or not (m.action_info.status.value == 100 or (passive and m.action_info.status.value == 200))
                or not (m.action_info.action_desc == "STAND_DEFAULT" or (locomotion and m.action_info.action_desc == "LOCOMOTION_DEFAULT"))):
            gait_wait = f"真机尚未确认站姿（姿态 {m.body_status.value}，模式 {m.action_info.action_desc}，状态 {m.action_info.status.value}）"
        elif not (fsm == STABLE or (fsm == MOVING and locomotion)):
            gait_wait = f"等待 X2 运控就绪（FSM={fsm}）"
        if gait_wait and not (
                m.body_status.value == 1 and fsm in (STABLE,MOVING)
                and gate in ("standby","panel_input","drive_settle") and self.owns()
                and m.action_info.action_desc in ("LOCOMOTION_DEFAULT","STAND_DEFAULT")
                and m.action_info.status.value in (100,200) and m.motion_status.player_state.value == 0):
            return gait_wait
        src = m.input_source
        prior = src.name not in ("", "rc", self.source)
        if prior:
            why = self.retired.reason(src)
            if why: return why
        # A fresh session need not have seen the handset *selected*. Its actual
        # dated, neutral input is still required below, as is proof for a retired
        # source above. A known priority conflict remains a veto.
        if self.rc_priority is not None and not SDK_PRIORITY < self.rc_priority <= 100:
            return "手柄优先级与展台冲突，动作未开放"
        if self.owns() and (src.priority, src.timeout) != (SDK_PRIORITY, SOURCE_TIMEOUT_MS):
            return "本场控制源优先级或超时与登记不符"
        if not 0 < self.rc_timeout <= 10000: return "未确认遥控器的超时配置"
        why = self.rc.reason(stamp_ns(m), self.rc_timeout)
        if why: return why
        # Playback is observation after an admitted, non-interrupting one-shot. Unlike
        # velocity, the factory player doesn't acquire the locomotion input source.
        if gate not in ("panel_input","standby","preset_playback","preset_settle") and not self.owns():
            return "预设需要本场已确认的控制源" if gate == "preset" else "本场未持有速度控制权"
        if (gate=="panel_input" or idle or gait_wait) and m.motion_status.player_state.value not in (0,1,2):
            return "播放器状态异常"
        if (idle or gate not in ("panel_input","preset","preset_playback")) and m.motion_status.player_state.value != 0:
            return PLAYER_BUSY if m.motion_status.player_state.value in (1,2) else "播放器状态异常"
        if gait_wait: return RoutineWait(gait_wait)
        if gate == "drive" and not self.moving_confirmed():
            return "未收到行走运行确认，不续发速度"
        if not self.odom or not 0 <= now-self.odom[0] <= FRESH:
            return RoutineWait("等待新鲜的腿部里程计反馈")
        still_for = SOURCE_TIMEOUT_MS/1000. + .20 if prior else STILL_FOR
        # An accepted venue preset is observed, never re-sent. The chest IMU
        # can turn with the gesture. Require quiet base twist throughout, but
        # require the chest to settle at admission and completion, not mid-wave.
        if gate=="preset_playback" and not self.base_twist_quiet(): return "预设期间底盘未停稳"
        if (idle or (prior and gate not in ("preset_playback","preset_settle"))) and (not self.stationary() or self.still_since is None or self.stand_since is None
                     or min(self.mc[0]-self.stand_since, self.odom[0]-self.still_since) < still_for):
            return BODY_SETTLING
        return None

    def can_brake(self):
        # A zero may affect other sources too. Do not send it over an operator takeover.
        return (self.unique and self.profile_ok and self.owns()
                and (self.mc[1].input_source.priority, self.mc[1].input_source.timeout) == (SDK_PRIORITY, SOURCE_TIMEOUT_MS)
                and fsm_state(self.mc[1]) in (STABLE, MOVING) and time.monotonic()-self.mc[0] <= FRESH
                and self.rc.reason(stamp_ns(self.mc[1]), self.rc_timeout) is None)


def external_velocity_readers(node):
    # We now observe the velocity topic ourselves. Neither our own reader nor --check
    # (or a second exhibit observer) is evidence that the robot has a receiver.
    return sum(i.topic_type == "aimdk_msgs/msg/McLocomotionVelocity" and not i.node_name.startswith("malecns_")
               for i in node.get_subscriptions_info_by_topic(VELOCITY))
