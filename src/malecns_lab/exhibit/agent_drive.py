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
                if progress >= TURN_DEGREES - 3 or progress < -8:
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
        return now - start >= (WALK_SECONDS + 1.5 if self.cue in ("forward","backward") else 6.)
