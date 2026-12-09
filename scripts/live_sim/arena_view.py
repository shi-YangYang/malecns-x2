"""Passive HAL pose and MC player view of the owned simulation; no control publishers."""
import math
import os
from pathlib import Path
import sys
import time

from session import atomic, read, require


def observe(root):
    sys.path.insert(0, "/")
    from exhibit.arena import ArenaBlocked, sim_pose
    from exhibit.arena_calibration import effective_origin
    from exhibit.arena_view import BODY_TTL, SimulationSamples, observation
    import rclpy
    from aimdk_msgs.msg import McCommonState
    from nav_msgs.msg import Odometry
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy

    reg, start = read(root/"bridge_registration.json"), read(root/"sim_startup.json")
    sid = reg["session_id"]
    require(root.parent == Path("/agibot/data/var") and reg["simulation_only"] is True
            and os.environ.get("ROS_DOMAIN_ID") == "47" and os.environ.get("ROS_LOCALHOST_ONLY") == "1"
            and os.readlink("/proc/self/ns/pid") == (root/"pidns").read_text()
            and start["session_id"] == sid and start["status"] == "ready", "Not the owned simulator")
    samples = SimulationSamples(start)
    boot = samples.origin
    path = root/"arena-view.json"
    rclpy.init()
    node = rclpy.create_node("malecns_exhibit_arena_view")
    qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE)

    player, last_write, quiet_since = None, -math.inf, None

    def common(msg):
        nonlocal player, quiet_since
        player = (time.monotonic(), msg.motion_status.player_state.value == 0
                  and msg.body_status.value == 1 and msg.action_info.status.value == 100
                  and msg.action_info.action_desc == "STAND_DEFAULT")
        if not player[1]: quiet_since=None

    def sample(msg):
        nonlocal last_write, quiet_since
        now, wall = time.monotonic(), time.time()
        if now-last_write < .09:
            return
        last_write = now
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        stamp = msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec
        quat = (q.x, q.y, q.z, q.w)
        # The reset seed identifies this simulation, not the visitor's field.
        measured = samples.measure(stamp, (p.x, p.y), quat, now, wall)
        raw = sim_pose((p.x, p.y), quat) if measured else None
        pose = None
        if raw is not None:
            try:
                center = effective_origin(root/"arena-center.json", sid, boot)
                pose = observation(center, raw, wall)
            except ArenaBlocked: pass
        twist = msg.twist.twist
        quiet = math.hypot(twist.linear.x, twist.linear.y) < .035 and abs(twist.angular.z) < .055
        if raw and quiet and player and player[1] and 0 <= now-player[0] < .2:
            if quiet_since is None: quiet_since=now
        else:
            quiet_since=None
        until = wall+BODY_TTL-(now-player[0]) if quiet_since is not None and now-quiet_since>=.5 else None
        atomic(path, {"session": sid, "arena": pose, "body_idle_until": until, "boot_origin": boot, "raw_pose": raw,
                      "raw_until": wall+BODY_TTL if raw else None, "calibration_version": 2})

    try:
        node.create_subscription(Odometry, "/aima/hal/odom/state", sample, qos)
        node.create_subscription(McCommonState, "/aima/mc/common/state", common, qos)
        while rclpy.ok() and not (root/"shutdown").exists():
            rclpy.spin_once(node, timeout_sec=.1)
    finally:
        path.unlink(missing_ok=True)
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    observe(Path(sys.argv[1]))
