"""Request-specific dead-man permit shared by both execution targets."""
from dataclasses import dataclass
import json
import math
import re
from pathlib import Path
import time

LINEAR = ("forward", "backward")
TURNS = ("left", "right")
CHORDS = {f"{v}_{w}": (v,w) for v in LINEAR for w in TURNS}
DIRECTIONS = frozenset((*LINEAR, *TURNS, *CHORDS))
LEASE_SECONDS = .75
SWITCH_WINDOW = 2.  # Maximum wait for a held successor. Renewals cannot extend this window.
HEADING_GUARD = "heading_guard"
TURN_STALLED = "turn_stalled"
LINEAR_STALLED = "linear_stalled"
STRAIGHT_YAW_LIMIT = .5  # unchanged hard limit in radians, relative to this press


def stall_reason(key):
    if key in LINEAR or key in CHORDS: return LINEAR_STALLED
    if key in ("left", "right"): return TURN_STALLED
    raise ValueError("未知方向")


def heading_tripped(angle):
    return type(angle) in (int, float) and math.isfinite(angle) and abs(angle) > STRAIGHT_YAW_LIMIT


def straight_steering(angle):
    """A small opposing yaw rate keeps a held linear intent on its initial heading.

    Ignore gait sway near zero. Never steer through the hard limit or integrate
    a correction into the next press. Reverse uses the same *yaw* sign as forward.
    """
    if not math.isfinite(angle):
        raise ValueError("Invalid heading sample")
    if heading_tripped(angle):
        return None
    error = max(0., abs(angle) - .025)
    return -math.copysign(min(.24, 1.1 * error), angle) if error else 0.



@dataclass
class Grip:
    key: str                    # private to the initiating tab, never broadcast on SSE
    until: float                # server monotonic time, never a browser timestamp
    seq: int = 0                # zero: press admitted, but no authority to move yet
    ended: str | None = None
    panel: bool = False           # set only by the manual control route, not chat or autonomous turns


@dataclass
class DirectionChange:
    previous: str
    rid: str
    cue: str
    grip: Grip
    session: str
    generation: int | None
    peer: str | None
    deadline: float


def switch_ticket(case, now):
    """Permission to *finish* the released segment, never permission to publish velocity."""
    try:
        m=json.loads((case/"next-grip.json").read_text())
        if (m["previous"]==case.name and isinstance(m["next"],str) and re.fullmatch("[0-9a-f]{32}",m["next"])
                and m["next"]!=case.name and 0 < m["until"]-now <= LEASE_SECONDS):
            return m
    except (OSError,ValueError,KeyError,TypeError): pass
    return None


class DrivePermit:
    """Missing, expired or revoked permits stay dead for this request, even after reconnect."""
    def __init__(self, case: Path, rid: str):
        self.case, self.rid = case, rid
        self.seq, self.until, self.ended = 0, 0., None

    def read(self):
        if self.ended:
            return 0.
        end = self.case / "drive-end.json"
        try:
            if end.exists():
                msg = json.loads(end.read_text())
                self.ended = (msg["reason"] if msg["id"] == self.rid and
                              msg["reason"] in ("release", HEADING_GUARD, TURN_STALLED, LINEAR_STALLED) else "expired")
            else:
                msg = json.loads((self.case / "drive-lease.json").read_text())
                now = time.monotonic()
                seq, deadline = msg["seq"], msg["until"]
                if (msg["id"] == self.rid and type(seq) is int and seq > 0 and seq >= self.seq
                        and type(deadline) in (int, float) and math.isfinite(deadline)
                        and now < deadline <= now + LEASE_SECONDS and
                        (not self.seq or (now < self.until and
                         (seq == self.seq and deadline == self.until or seq > self.seq and deadline >= self.until)))):
                    self.seq, self.until = seq, deadline
                    return deadline
                self.ended = "expired"
        except (OSError, ValueError, TypeError, KeyError):
            self.ended = "expired"
        return 0.


SimPermit = DrivePermit  # Existing isolated simulator snapshots use this name.


class RenewedVelocity:
    """Mixin for the simulation transport. Extend only an already live, healthy intent.

    The upstream adapter budgets *one-shot* intents from their first command. A grip
    has fresh external authority on each renewal. Keep its original startup, claim,
    feedback, inclination and braking checks; never reset the segment or re-arm here.
    """
    def follow_permit(self, until):
        now = self.clock()
        old = self.intent_deadline
        if not old or not now < old or not now < until <= now + LEASE_SECONDS:
            return False
        if until > old and self._active_reason(now) is None:
            self._expires = until
        return True
