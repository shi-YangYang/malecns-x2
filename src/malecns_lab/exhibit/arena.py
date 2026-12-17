"""Exhibit motion envelope in the fixed launch plane. All lengths in metres, angles in radians."""
import math

from .handoff import SOURCE_TIMEOUT_MS
from .joystick import STICK

# First axis: boot forward. Second: boot left. These are half-extents, not travel budgets.
HALF_EXTENTS = (2.0, 3.0)
# Floor marks are for visitors; the outside wall is never a walking target.
SITE_HALF_EXTENTS = (2.75, 4.0)
MAX_OVERRUN = .50     # maximum centre excursion beyond a mark, even in the wider direction
SITE_CLEARANCE = .10 # beyond the reserved body/arm envelope
MIN_WALK = .18       # below a useful stick deflection, end the press instead of creeping forever
MIN_REVERSE_ARC_TURN = .20   # rad/s; below this the tested X2 reverse arc loses its turn
BODY_RADIUS = .50
PRESET_RADIUS = 1.00
POSE_AGE = .20
# Reserve one lost SDK source lease, observation/transport delay, and deceleration.
BRAKE_DECEL = .8
YAW_BRAKE_DECEL = 2.0  # rad/s²; measured yaw coasts after a new steering target, not for a new full lease
SOURCE_LEASE = SOURCE_TIMEOUT_MS / 1000.
REACTION = .15
UPPER_ARM = {1001, 1002, 1003, 1004, 1007, 1008, 1010, 1011, 1013}
STANDING_PRESETS = {3001, 3007, 3008, 3009, 3011, 3017, 3024, 3025, 3031}


class ArenaBlocked(ValueError):
    """An ordinary refusal of this input, not a receiver or transport failure."""


class ArenaBoundary(ArenaBlocked):
    """A healthy localization and transport made an ordinary spatial stop."""


def centre_limits(radius=BODY_RADIUS):
    return tuple(min(mark + MAX_OVERRUN, wall - radius - SITE_CLEARANCE)
                 for mark, wall in zip(HALF_EXTENTS, SITE_HALF_EXTENTS))


def chest_forward_xy(attitude):
    # Physical chest sensor -Z (not simulator base +X).
    x, y, z, w = attitude
    dx, dy = -2*(x*z + w*y), -2*(y*z - w*x)
    length = math.hypot(dx, dy)
    if not math.isfinite(length) or length < .90:
        raise ArenaBlocked("未确认胸部里程计的前进轴")
    return dx/length, dy/length


def checked_pose(pose):
    if (len(pose) != 4 or not all(type(v) in (float, int) and math.isfinite(v) for v in pose)
            or not math.isclose(math.hypot(*pose[2:]), 1., abs_tol=.001)):
        raise ArenaBlocked("活动区定位或朝向无效")
    return tuple(pose)


def sim_pose(position, quaternion):
    x,y,z,w = quaternion
    dx,dy = 1-2*(y*y+z*z), 2*(x*y+w*z)
    norm = math.hypot(dx,dy)
    if not math.isclose(math.hypot(*quaternion),1.,abs_tol=.025) or not .9 <= norm <= 1.05:
        raise ArenaBlocked("仿真里程计朝向无效")
    return checked_pose((*position[:2], dx/norm, dy/norm))


def relative(origin, pose):
    x,y,fx,fy = checked_pose(origin)
    px,py,hx,hy = checked_pose(pose)
    dx,dy = px-x,py-y
    return (dx*fx+dy*fy, -dx*fy+dy*fx), (hx*fx+hy*fy, -hx*fy+hy*fx)


class PlanarVelocity:
    """Signed world-plane velocity from recent positions, independent of IMU twist axes."""
    def __init__(self):
        from collections import deque
        self.samples = deque()

    def sample(self, now, xy):
        trail = self.samples
        if trail and (now <= trail[-1][0] or now-trail[-1][0] > POSE_AGE):
            trail.clear()
        trail.append((now, xy))
        while len(trail)>1 and now-trail[1][0] >= .12:
            trail.popleft()
        dt = now-trail[0][0]
        return tuple((a-b)/dt for a,b in zip(xy,trail[0][1])) if dt >= .075 else None


def check_motion(origin, pose, speed, yaw_rate, age, velocity_xy=None, *, forward=0., turn=0., preset=None, extended=False, autonomous=False, walking_mode="bounded", manual_open_action=False):
    """Return the effective stick. Reserve a lost SDK lease and braking before the bounded outer edge."""
    checked_pose(pose)
    open_stick = walking_mode == "open" and not (autonomous or extended or preset is not None)
    uncalibrated_preset = (manual_open_action is True and preset is not None and origin is None
                           and not (autonomous or extended or forward or turn))
    if not (open_stick or uncalibrated_preset):
        if origin is None: raise ArenaBlocked("请先在设置中标定场地中心和正前方")
        pos, heading = relative(origin, pose)
    if (not all(type(v) in (float,int) and math.isfinite(v) for v in (speed,yaw_rate,age,forward,turn))
            or speed < 0. or not 0. <= age <= POSE_AGE):
        raise ArenaBlocked("活动区定位已失效，本次未放行")
    normal = None
    if velocity_xy is not None:
        if (not isinstance(velocity_xy,(tuple,list)) or len(velocity_xy)!=2
                or not all(type(v) in (float,int) and math.isfinite(v) for v in velocity_xy)):
            raise ArenaBlocked("活动区速度观测无效")
        vx,vy=velocity_xy
        if not (open_stick or uncalibrated_preset):
            fx,fy=origin[2:]
            normal=(vx*fx+vy*fy,-vx*fy+vy*fx)
        ground=math.hypot(vx,vy)
        # Do not discard a larger native speed or infer no drift from noisy differences.
        uncertainty=max(0.,speed-ground)+.06
        speed=max(speed,ground)
    def limits(radius):
        # Autonomous rounds keep the entire conservative body/arm envelope inside the marks.
        return tuple(mark-radius-.10 for mark in HALF_EXTENTS) if autonomous else centre_limits(radius)
    if preset is not None:
        area,motion=preset["area"],preset["motion"]
        if not (area in (1,2,3) and motion in UPPER_ARM or area == 11 and motion in STANDING_PRESETS):
            raise ArenaBlocked("此动作的活动范围尚未核定")
        if uncalibrated_preset:
            if speed > .05 or abs(yaw_rate) > .10:
                raise ArenaBlocked("请等机器人站稳后再试。")
            return 0.,0.
        reserve=speed*(age+REACTION+SOURCE_LEASE)+speed*speed/(2*BRAKE_DECEL)
        if any(abs(c)+reserve >= h for c,h in zip(pos,limits(PRESET_RADIUS))):
            raise ArenaBoundary("靠近活动区边界，未留足动作空间")
        return 0.,0.

    # An open walk is an operator-held drive, not a general exception for every actuator.
    # Pose, odometry freshness, leased input and physical speed protections still apply.
    if open_stick:
        return forward, turn

    faces=[]
    near_directions=[]
    for i,(c,h,cap) in enumerate(zip(pos,heading,limits(PRESET_RADIUS if extended else BODY_RADIUS))):
        # Once beyond the hard centre envelope, do not authorize more motion on odometry alone.
        if abs(c)>cap:
            raise ArenaBoundary("已到活动区边界，请松开方向键")
        for sign in (-1,1):
            vn=speed if normal is None else min(speed,max(0.,sign*normal[i]+uncertainty))
            # Existing momentum is not the new stick. The last packet already reserved
            # its own full lease. Do not charge a second outward lease to an inward press.
            remaining=cap-sign*c-vn*(age+REACTION+speed/(2*BRAKE_DECEL))
            u=sign*h*(1 if forward>=0 else -1)
            faces.append((remaining,math.acos(max(-1.,min(1.,u)))))
            if cap-sign*c < .50:near_directions.append(u)

    def fits(scale):
        v=abs(forward)*scale
        horizon=SOURCE_LEASE+age+REACTION+v/BRAKE_DECEL
        distance=v*(SOURCE_LEASE+age+REACTION)+v*v/(2*BRAKE_DECEL)
        # A briefly twisting torso is not a leased turn command. Budget measured yaw
        # through reaction + angular braking, and the new steering through the full lease.
        omega=abs(yaw_rate)
        yaw_coast=omega*(age+REACTION)+omega*omega/(2*YAW_BRAKE_DECEL)
        sweep=min(math.pi,yaw_coast+abs(turn)*scale*horizon)
        return all(distance*max(0.,math.cos(max(0.,angle-sweep)))<=room
                   for room,angle in faces)

    if fits(1.):return forward,turn
    if not forward or not fits(0.):
        raise ArenaBoundary("已到活动区边界，请松开方向键")
    # Feasibility is monotone. Scale both axes of a chord, preserving its curvature.
    lo,hi=0.,1.
    for _ in range(14):
        mid=(lo+hi)/2
        if fits(mid):lo=mid
        else:hi=mid
    # During an unmistakably inward grip, a single reduced packet need not cancel
    # the whole press. It still passes exactly the same swept-envelope calculation.
    inward=bool(near_directions) and max(near_directions)<-.15
    floor=.06 if inward else MIN_WALK
    # A full steering input and the smaller straight-line heading trim have different
    # useful ranges. In both rear corners the simulator stalled on a throttled
    # 0.17–0.18 rad/s arc. End that outward grip at the fence, not on a later stall.
    turn_entry=abs(STICK["left" if turn>0 else "right"][0])
    understeer=forward<0 and not inward and abs(turn)>=turn_entry and abs(turn)*lo<MIN_REVERSE_ARC_TURN
    if abs(forward)*lo < min(floor,abs(forward)) or understeer:
        raise ArenaBoundary("已到活动区边界，请松开方向键")
    return forward*lo,turn*lo


def sim_origin(startup):
    """The verified frozen post-reset sample; a new button press is never an origin."""
    rows = [s["last"] for s in startup["stages"] if s["stage"]=="reset" and s["frozen"] is True]
    if len(rows)!=1 or len(rows[0])!=13:
        raise ArenaBlocked("缺少仿真启动原点")
    return sim_pose(rows[0][:3],rows[0][3:7])
