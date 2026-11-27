"""Non-actuating Ubuntu hardware preflight: only subscriptions and ROS graph introspection."""
import argparse
import platform
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from malecns_lab.exhibit.handoff import MC, ODOM, VELOCITY, PhysicalFeedback, external_velocity_readers, fsm_state
from malecns_lab.exhibit.session_history import reaped_source
from malecns_lab.exhibit.mc_profile import WireProfile
from malecns_lab.exhibit.robot_link import SRV, check_environment
from malecns_lab.exhibit.venue import bind_wired_dds


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--abi",action="store_true"); modes.add_argument("--read-only",action="store_true")
    parser.add_argument("--venue-state-dir",type=Path,help="Use the same wired route and identity as the production service")
    args=parser.parse_args()
    if args.venue_state_dir:
        with tempfile.TemporaryDirectory() as tmp:
            bind_wired_dds(args.venue_state_dir.resolve(),Path(tmp))
            return check(args)
    return check(args)


def check(args):
    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
    from rclpy.type_support import check_for_type_support
    from aimdk_msgs.msg import JointStateArray, McCommonState, McInputAction, McLocomotionVelocity
    from aimdk_msgs.srv import SetMcInputSource, SetMcPresetMotion
    from nav_msgs.msg import Odometry
    from ament_index_python.packages import get_package_prefix
    import aimdk_msgs
    check_environment()
    for cls in (JointStateArray,McCommonState,McInputAction,McLocomotionVelocity,SetMcInputSource,SetMcPresetMotion,Odometry):
        check_for_type_support(cls)
    if ("input_source" not in SetMcPresetMotion.Request.get_fields_and_field_types()
            or platform.machine()!="x86_64" or get_package_prefix("aimdk_msgs")!="/aim"
            or not Path(aimdk_msgs.__file__).resolve().is_relative_to("/aim")):
        raise RuntimeError("实机 AimDK 接口不匹配")
    print("AimDK v0.0.0-g14fe2e8 · x86_64 · ROS 2 Humble · Fast DDS",flush=True)
    if args.abi: return 0
    from rclpy.utilities import get_rmw_implementation_identifier
    if get_rmw_implementation_identifier()!="rmw_fastrtps_cpp": raise RuntimeError("实机 DDS 不匹配")
    runs=args.venue_state_dir.resolve() if args.venue_state_dir else Path(__file__).resolve().parents[1]/"runs"
    fb=PhysicalFeedback(retired_proof=lambda name: reaped_source(runs, name), wire_profile=WireProfile.read(runs))
    fb.require_rc_priority=args.venue_state_dir is not None
    rclpy.init(args=[]);node=None
    try:
        node=rclpy.create_node("malecns_status_"+str(time.monotonic_ns()%1000000000),enable_rosout=False,start_parameter_services=False)
        def qos(depth):
            return QoSProfile(depth=depth,reliability=ReliabilityPolicy.BEST_EFFORT,durability=DurabilityPolicy.VOLATILE)
        node.create_subscription(McCommonState, MC, fb._mc, qos(1))
        node.create_subscription(Odometry, ODOM, fb._odom, qos(1))
        node.create_subscription(McLocomotionVelocity, VELOCITY, fb.velocity_sample, qos(16))
        until=time.monotonic()+8.; poll=0.
        while time.monotonic()<until:
            rclpy.spin_once(node,timeout_sec=.1)
            now=time.monotonic()
            if now<poll: continue
            poll=now+.10
            fb.sample_graph(node)
            services=dict(node.get_service_names_and_types())
            interfaces=all("aimdk_msgs/srv/"+n in services.get(SRV+n,()) for n in ("SetMcInputSource","SetMcPresetMotion"))
            readers=external_velocity_readers(node)
            reason=fb.ready_reason(idle=True) or (None if interfaces and readers else "等待真机动作接口")
            if reason is None: break
        if fb.mc:
            m=fb.mc[1]
            print(f"机身：{m.action_info.action_desc}；body_status={m.body_status.value}，action_status={m.action_info.status.value}，FSM={fsm_state(m)}，来源={m.input_source.name or '空'}")
            if fb.retired.name and m.input_source.name == fb.retired.name:
                detail=fb.retired.reason(m.input_source)
                print("来源：已找到本机旧会话的退出记录；"+(detail or "发送器已静默，本场未接管")+"。")
        counts=[node.count_publishers(topic) for topic in (MC,ODOM)]
        print(f"运控 / 里程计发布者：{counts[0]} / {counts[1]}；服务已发现：{interfaces}；外部速度订阅端：{readers}")
        if reason:
            print("方向预检未通过："+reason+"。没有发出指令。");return 2
        quiet=min(fb.rc.last[0]-fb.rc.start[0],(fb.rc.last[1]-fb.rc.start[1])*1e-9)
        print(f"方向预检通过：站稳、静止，手柄连续回中 {quiet:.2f} 秒。尚未接管；没有发送动作。")
        print("现场模式只开放可让出控制的四个方向。" if args.venue_state_dir else "首次只测试方向；预设要等本场控制源得到确认。")
        return 0
    finally:
        if node is not None:node.destroy_node()
        rclpy.shutdown()


if __name__=="__main__":sys.exit(main())
