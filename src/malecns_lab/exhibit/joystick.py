"""One held direction on the X2 low-speed stick. No ROS, clocks or publishers."""
import math

# Signed (entry, full deflection). Full is also capped by this press's live MC bounds.
STICK = {"forward": (.20, .80), "backward": (-.20, -1.),
         "left": (.25, 1.), "right": (-.25, -1.)}
TURN_BREAKAWAY_CAP = .60
TURN_BREAKAWAY_SLOPE = .50
RAMP_SECONDS = 1.
PROGRESS_SECONDS = 2.
TURN_PROGRESS = math.radians(6)
LINEAR_PROGRESS = .035


def speed_bounds(msg, axis):
    status = getattr(msg, "speed_status", None)
    bounds = getattr(status, axis, None)
    lo, hi = getattr(bounds, "min_value", None), getattr(bounds, "max_value", None)
    if (getattr(getattr(status, "speed_mode", None), "value", None) != 1
            or not all(type(x) in (int, float) and math.isfinite(x) for x in (lo, hi))
            or not lo <= 0 <= hi):
        raise ValueError("未确认低速档和当前方向的速度范围")
    return lo, hi


class HeldStick:
    def __init__(self, key, msg):
        self.entry, full = STICK[key]
        self.turn = key in ("left", "right")
        self.sign = math.copysign(1., self.entry)
        self.axis = "angular_bounds" if self.turn else "forward_bounds"
        self.bounds = speed_bounds(msg, self.axis)
        self.cap = min(abs(full), self.bounds[1] if self.sign > 0 else -self.bounds[0])
        self.rate = abs(self.entry)
        if self.cap < self.rate:
            raise ValueError("当前方向的低速限值不足以起步")
        self.checkpoint = TURN_PROGRESS if self.turn else LINEAR_PROGRESS
        self.last = self.progress_at = None
        self.mark = self.furthest = 0.
        self.entry_stamp = None
        self.ended = False

    def command(self, now, sensor, odom_stamp, *, walking, progress, neutral=False, turn_entry=False):
        """Progress is net travel from this grip, positive towards its goal, not path length."""
        if self.ended:
            return None
        stamp, msg = sensor
        if (not all(math.isfinite(x) for x in (now, stamp, odom_stamp, progress))
                or not (0 <= now - stamp <= .20 and 0 <= now - odom_stamp <= .20)
                or (self.last is not None and now < self.last)):
            self.ended = True
            raise ValueError("行走反馈中断，本轮不再续发")
        try:
            if speed_bounds(msg, self.axis) != self.bounds:
                raise ValueError("低速档限值已改变，本轮不再续发")
        except ValueError:
            self.ended = True
            raise
        if not walking:
            if self.last is None:
                if self.turn and turn_entry:
                    # New manual stick on a still-owned native gait. Only the existing
                    # breakaway range, paced by new MC samples (not wall time or repeats).
                    dt = 0. if self.entry_stamp is None else min(.10, max(0., stamp-self.entry_stamp))
                    self.entry_stamp = stamp
                    self.rate = min(self.cap, TURN_BREAKAWAY_CAP, self.rate + TURN_BREAKAWAY_SLOPE*dt)
                    return self.sign*self.rate
                self.entry_stamp = None
                self.rate = abs(self.entry)
                return self.entry
            self.ended = True
            return None
        if self.last is None:
            self.last = self.progress_at = now
            self.mark = self.furthest = progress
        if neutral:
            # The target controller deliberately commands zero to observe rebound.
            # Start the next tracking window at the actual pose, never at a past peak.
            self.last = self.progress_at = now
            self.mark = self.furthest = progress
            return 0.
        if now - self.progress_at >= PROGRESS_SECONDS:
            self.ended = True
            return None
        if progress - self.mark >= self.checkpoint:
            self.mark, self.progress_at = progress, now

        dt = min(.10, now - self.last)  # a late callback cannot jump to full stick
        self.last = now
        advance = max(0., progress - self.furthest)
        self.furthest = max(progress, self.furthest)
        # A healthy stride reaches full deflection in one second. Repeated poses,
        # recoil or rocking about an old position cannot earn higher speed.
        slope = (self.cap - abs(self.entry)) / RAMP_SECONDS
        step = slope * min(dt, advance / self.checkpoint)
        if self.turn:
            # Preserve the previously measured .25 -> .60 turn breakaway envelope;
            # above it we need real signed rotation, not just a held button.
            step = max(step, min(TURN_BREAKAWAY_SLOPE * dt, slope * dt, TURN_BREAKAWAY_CAP - self.rate))
        self.rate = min(self.cap, self.rate + step)
        return self.sign * self.rate

    def vector(self, rate, trim=0.):
        return (0., 0., rate) if self.turn else (rate, 0., trim)


class DriveStick:
    """One dead-man grip, with independent limits, progress and ramp for each selected axis."""
    def __init__(self, key, msg):
        from .drive import CHORDS
        self.axes = tuple(HeldStick(k, msg) for k in CHORDS.get(key, (key,)))
        self.arc = len(self.axes) == 2
        self.straight = not self.arc and not self.axes[0].turn

    def measured(self, distance, yaw):
        return all(s.sign * (yaw if s.turn else distance) > s.checkpoint for s in self.axes)

    def target(self, now, sensor, stamp, walking, distance, yaw, trim=0., *, neutral=False, turn_entry=False):
        linear, angular = 0., trim
        for s in self.axes:
            rate = s.command(now, sensor, stamp, walking=walking,
                             progress=s.sign * (yaw if s.turn else distance), neutral=neutral, turn_entry=turn_entry)
            if rate is None:
                return None  # A stall on either axis ends the entire grip.
            if s.turn: angular = rate
            else: linear = rate
        return linear, 0., angular


class BodyTravel:
    """Signed longitudinal distance along a curved path, not its projection on the starting heading."""
    def __init__(self, xy):
        self.xy, self.distance = xy[:2], 0.

    def sample(self, xy, axis):
        self.distance += sum((v-p)*a for v,p,a in zip(xy[:2], self.xy, axis))
        self.xy = xy[:2]
        return self.distance
