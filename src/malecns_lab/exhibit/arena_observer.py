"""PC2 boot-time subscriber. Does not create an SDK source, publisher or action client."""
import fcntl
import time

from .arena import ArenaBlocked, POSE_AGE, chest_forward_xy
from .arena_store import ArenaMonitor
from .boot_identity import BootWireProfile
from .handoff import ODOM, PhysicalFeedback, stamp_ns


def observe_boot(state):
    import rclpy
    from nav_msgs.msg import Odometry
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy

    monitor=ArenaMonitor(state)
    # Single writer even during a service handover; the control worker is always a reader.
    with (monitor.directory/"observer.lock").open("a") as single:
        fcntl.flock(single,fcntl.LOCK_EX|fcntl.LOCK_NB)
        monitor.unavailable()
        profile=BootWireProfile()
        feedback=PhysicalFeedback(wire_profile=profile)
        rclpy.init(args=[])
        node=rclpy.create_node("malecns_arena_observer",enable_rosout=False,start_parameter_services=False)
        reported=None
        def sample(msg):
            nonlocal reported
            before=feedback.stamps.get(ODOM)
            feedback._odom(msg)
            if not feedback.profile_ok: return
            if before and stamp_ns(msg)<before:
                monitor.discontinuity(profile.arena_identity);return
            if feedback.stamps.get(ODOM)==before:
                # No old sample may keep the health heartbeat alive.
                return
            if not feedback.odom:
                monitor.unavailable(); return
            tic,_,_,q,xy,_=feedback.odom
            try: pose=(*xy,*chest_forward_xy(q))
            except ArenaBlocked:
                monitor.unavailable(); return
            monitor.observe(profile.arena_identity,profile.arena_startup,pose,feedback.stationary(),tic,source_stamp=stamp_ns(msg))
            status=(monitor.key,monitor.fault or ("活动区就绪：前后各 2 米，左右各 3 米" if monitor.anchor else "正在记录开机原点"))
            if status!=reported:
                print(status[1],flush=True)
                reported=status
        qos=QoSProfile(depth=1,reliability=ReliabilityPolicy.BEST_EFFORT,durability=DurabilityPolicy.VOLATILE)
        node.create_subscription(Odometry,ODOM,sample,qos)
        scan=0.
        try:
            while rclpy.ok():
                now=time.monotonic()
                if now>=scan:
                    feedback.sample_graph(node)
                    if not feedback.profile_ok or not feedback.odom or now-feedback.odom[0]>POSE_AGE:
                        monitor.unavailable()
                    scan=now+.20
                rclpy.spin_once(node,timeout_sec=.05)
        finally:
            monitor.close()
            node.destroy_node()
            if rclpy.ok(): rclpy.shutdown()
