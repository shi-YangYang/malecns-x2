"""Read-only, short-lived map observations. Never used to authorize a movement."""
import math

from .arena import HALF_EXTENTS, SITE_HALF_EXTENTS, centre_limits, relative, sim_origin, sim_pose

# The map is an odometry display, not the higher frequency motion guard.
DISPLAY_TTL = .95
BODY_TTL = .45


def sim_idle(frame, sid, now):
    """A fresh idle MC player *and* a fresh quiet HAL body, in this simulator session."""
    if not isinstance(frame, dict) or not sid or frame.get("session") != sid:
        return False
    until = frame.get("body_idle_until")
    return _number(until) and 0 < until-now <= BODY_TTL+.000001


def layout():
    forward, left = HALF_EXTENTS
    cap_forward,cap_left=centre_limits()
    return dict(width_m=2*left, depth_m=2*forward, buffer_width_m=2*cap_left, buffer_depth_m=2*cap_forward,
                site_width_m=2*SITE_HALF_EXTENTS[1], site_depth_m=2*SITE_HALF_EXTENTS[0])


def observation(origin, pose, stamp):
    (forward, left), (fx, fy) = relative(origin, pose)
    return dict(forward_m=round(forward, 3), left_m=round(left, 3),
                yaw_deg=round(math.degrees(math.atan2(fy, fx)), 1), until=stamp + DISPLAY_TTL)


class SimulationSamples:
    """New HAL subscription callbacks only; never derive movement from input commands."""
    def __init__(self, startup):
        self.origin = sim_origin(startup)
        self.stamp, self.arrival = -1, None

    def measure(self, stamp, xy, rotation, now, wall):
        last, self.arrival = self.arrival, now
        if stamp and stamp <= self.stamp:
            return None
        if stamp:
            self.stamp = stamp
        # KEEP_LAST(1)/VOLATILE: even a zero-header source must deliver two
        # actual messages before the first position, or after a reception gap.
        if last is None or not 0 < now - last <= .5:
            return None
        try:
            return observation(self.origin, sim_pose(xy, rotation), wall)
        except (TypeError, ValueError, OverflowError):
            return None


def _number(x):
    return type(x) in (float, int) and math.isfinite(x)


def _coords(record):
    coords = {k: record[k] for k in ("forward_m", "left_m", "yaw_deg")}
    if not all(_number(v) for v in coords.values()) or abs(coords["yaw_deg"]) > 180:
        raise ValueError("Invalid map pose")
    return coords


def to_wire(record, now):
    """Only relative coordinates and remaining life may cross a clock boundary."""
    try:
        delta = record["until"] - now
        ms = int(delta * 1000)
        if 0 < ms <= math.ceil(DISPLAY_TTL * 1000):
            return dict(**_coords(record), ttl_ms=ms)
    except (KeyError, ValueError, TypeError, OverflowError):
        pass
    return None


def from_wire(record, now, elapsed):
    try:
        ttl = record["ttl_ms"]
        if type(ttl) is int and 0 < ttl <= DISPLAY_TTL * 1000 and _number(elapsed) and 0 <= elapsed < ttl / 1000:
            return dict(**_coords(record), until=now + ttl / 1000 - elapsed)
    except (KeyError, ValueError, TypeError, OverflowError):
        pass
    return None


def pc2_field(state_dir, expected, now, *, view):
    """Calibration can see a fresh raw frame; the public map only sees calibrated coordinates."""
    from .arena_store import MONITOR_TTL
    from .arena_calibration import board_path, effective_origin, raw_frame
    from .arena import ArenaBlocked
    if not isinstance(expected, (list, tuple)) or len(expected) != 2: return {}
    try:
        frame = raw_frame(state_dir, expected, now, MONITOR_TTL)
        ref = [*expected, frame["epoch"]]
        result = {"center_frame": ref}
        if view:
            try:
                origin = effective_origin(board_path(state_dir, expected), list(expected), frame["epoch"])
            except ArenaBlocked:
                result["needs_center"] = True
            else:
                result["arena"] = to_wire(observation(origin, frame["pose"], frame["t"]), now)
        return result
    except (OSError, KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return {}
