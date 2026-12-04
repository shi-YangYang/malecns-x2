"""Passive HAL odometry view of the owned simulation; no publishers or service clients."""
import os
from pathlib import Path
import sys
import time

from session import atomic, read, require


def observe(root):
    sys.path.insert(0, "/")
    from exhibit.arena_view import SimulationSamples
    import rclpy
    from nav_msgs.msg import Odometry
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy

    reg, start = read(root/"bridge_registration.json"), read(root/"sim_startup.json")
    sid = reg["session_id"]
    require(root.parent == Path("/agibot/data/var") and reg["simulation_only"] is True
            and os.environ.get("ROS_DOMAIN_ID") == "47" and os.environ.get("ROS_LOCALHOST_ONLY") == "1"
            and os.readlink("/proc/self/ns/pid") == (root/"pidns").read_text()
            and start["session_id"] == sid and start["status"] == "ready", "Not the owned simulator")
    samples = SimulationSamples(start)
    path = root/"arena-view.json"
    rclpy.init()
    node = rclpy.create_node("malecns_exhibit_arena_view")
    qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE)

    def sample(msg):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        stamp = msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec
        pose = samples.measure(stamp, (p.x, p.y), (q.x, q.y, q.z, q.w), time.monotonic(), time.time())
        atomic(path, {"session": sid, "arena": pose})

    try:
        node.create_subscription(Odometry, "/aima/hal/odom/state", sample, qos)
        while rclpy.ok() and not (root/"shutdown").exists():
            rclpy.spin_once(node, timeout_sec=.2)
            time.sleep(.18)  # KEEP_LAST(1): consume the newest sample rather than a queue.
    finally:
        path.unlink(missing_ok=True)
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    observe(Path(sys.argv[1]))
