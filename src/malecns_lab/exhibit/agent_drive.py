"""One exhibit-sized move. Distances are not navigation goals; angles use signed round odometry."""
from dataclasses import dataclass
import math
from threading import Event

WALK_SECONDS = 2.0
TURN_DEGREES = 90
DIRECTIONS = frozenset(("forward", "backward", "left", "right"))
PREPARE_SECONDS = 4.5      # Neutral-only cold ROS setup; decision admission still expires at 5 s.

def fresh_arm(grant, rid, now):
    return (isinstance(grant, dict) and grant.get("request_id")==rid
            and type(grant.get("t")) in (float,int) and 0 <= now-grant["t"] < .65)


# A loaded gait unwinds a few degrees when the stick returns to neutral.
# Cut the nonzero command at the executor, not after the next HTTP feedback sample.
RIGHT_BRAKE_DEG = TURN_DEGREES + 15  # hard excursion cap, never the nominal aim
RIGHT_MAX_DEG = TURN_DEGREES + 5


def auto_right(cue, autonomous):
    return autonomous is True and cue == "right"


def right_turn_result(yaw):
    """Classify only the signed start-to-settled odometry for this round."""
    if type(yaw) not in (float, int) or not math.isfinite(yaw):
        return "failed", "turn_unverified", "没有收到停稳后的右转角度，未确认完成。"
    if TURN_DEGREES <= -yaw <= RIGHT_MAX_DEG:
        return "completed", "turn_target_reached", f"已停稳，实测右转 {-yaw:.1f}°。"
    return "stopped", "turn_target_missed", f"已停稳，本次实测转角 {yaw:+.1f}°（右转为负），不在右转目标范围内。"


class RightTurnServo:
    """One continuously supervised grip. Sample recoil in neutral before finishing;
    trims are rightward only, only within the same live gait, and bounded in number."""
    def __init__(self):
        self.aim = TURN_DEGREES + 2.5
        self.coast = None
        self.last_observation = None
        self.drift = 0.
        self.trims = 0

    def command(self, now, yaw, rate):
        progress = -math.degrees(yaw)
        if not math.isfinite(progress) or progress >= RIGHT_BRAKE_DEG or progress < -8:
            return None
        if self.coast is None and progress >= self.aim:
            self.coast = now
            self.last_observation = (now, progress)
            self.drift = 0.
        if self.coast is not None:
            age = now - self.coast
            stamp, previous = self.last_observation
            if now - stamp >= .22:
                speed = (progress - previous) / (now - stamp)
                self.drift = .45*self.drift + .55*speed
                self.last_observation = (now, progress)
            # Estimate remaining recoil from the current neutral slope, not the
            # cumulative angle lost since release. A settled pose has no tail.
            if age < 1.65:
                return 0.
            projected = progress + max(-6., min(0., self.drift * max(.6, 3.3-age)))
            if projected >= TURN_DEGREES + 1.25 or self.trims >= 3:
                return None  # Hand native gait back to standing before it starts that transition itself.
            # Correct the observed shortfall, not the original quarter-turn.
            # Never chase a large predicted offset with one open-loop pulse.
            self.aim = min(TURN_DEGREES+7, max(TURN_DEGREES+2.5, progress+min(7., TURN_DEGREES+2.5-projected)))
            self.coast = None
            self.trims += 1
        remaining = math.radians(self.aim - progress)
        return -min(abs(rate), max(.55 if self.trims else .44, 1.6*remaining))


def quarter_turn_rate(cue, rate, yaw):
    """Limit (never increase or reverse) the existing stick as a quarter turn approaches."""
    sign = 1 if cue=="left" else -1
    remaining = math.radians(TURN_DEGREES) - sign*yaw
    return math.copysign(min(abs(rate), max(.25, 1.6*remaining)), rate)


@dataclass(frozen=True)
class SpokenPermit:
    origin: tuple | None       # Session, handset generation and PC2 connection at the end of the utterance.
    seq: int
    until: float
    disconnected: Event


@dataclass
class AgentDrive:
    rid: str
    key: str
    cue: str
    deadline: float            # Includes decoding and startup; never extended.
    disconnected: Event | None
    sent_at: float | None = None
    moving_at: float | None = None
    last_sample: float | None = None
    prepare_required: bool = False
    armed_at: float | None = None
    autonomous: bool = False

    def end_input(self, now, feedback):
        if now >= self.deadline or (self.disconnected and self.disconnected.is_set()):
            return True
        if self.sent_at is None:
            return False
        # A cold simulator worker starts without motor authority. Receiving a fresh,
        # request-bound MC/odometry readiness sample unlocks a separate one-shot grant.
        if self.prepare_required and self.armed_at is None:
            if now - self.sent_at >= PREPARE_SECONDS:
                return True
            if feedback is None:
                return False
            stamp = feedback.get("t")
            if (feedback.get("request_id") != self.rid or feedback.get("gate") != "prepared"
                    or type(stamp) not in (int, float) or not math.isfinite(stamp)
                    or not self.sent_at <= stamp <= now or now-stamp >= .65):
                return True
            self.armed_at = now
            self.last_sample = stamp
        start = self.armed_at if self.armed_at is not None else self.sent_at
        if feedback is not None:
            yaw, stamp = feedback.get("yaw_deg"), feedback.get("t")
            if (feedback.get("request_id") != self.rid or
                    not all(type(n) in (int, float) and math.isfinite(n) for n in (yaw, stamp)) or
                    not 0 <= now - stamp < .65 or stamp < self.sent_at):
                return True
            if (self.last_sample is not None and not 0 <= stamp - self.last_sample < .65
                    or self.last_sample is None and stamp - self.sent_at >= 1.5):
                return True  # A late fresh packet cannot revive a lost observation stream.
            self.last_sample = stamp
            if self.cue in ("left", "right"):
                progress = yaw if self.cue == "left" else -yaw
                # Stop on the first fresh sample near a quarter turn; never chase an overshoot.
                cutoff = RIGHT_BRAKE_DEG if auto_right(self.cue,self.autonomous) else TURN_DEGREES - 3
                if progress >= cutoff or progress < -8:
                    return True
            else:
                distance = feedback.get("forward_m", 0.)
                if type(distance) not in (int, float) or not math.isfinite(distance):
                    return True
                if self.moving_at is None and (feedback.get("gate") == "drive" or abs(distance) > .015):
                    self.moving_at = stamp
                if self.moving_at is not None and now - self.moving_at >= WALK_SECONDS:
                    return True
        # Missing feedback ends the grip, even if the transport still looks connected.
        if self.last_sample is None and now - self.sent_at >= 1.5:
            return True
        if self.last_sample is not None and now - self.last_sample >= .65:
            return True
        # Independent limit if travel/gait does not materialize or yaw stops changing.
        return now - start >= (WALK_SECONDS + 1.5 if self.cue in ("forward","backward") else
                               10. if auto_right(self.cue,self.autonomous) else 6.)
