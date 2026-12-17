"""Persistent AimDK connection on the Linux *operator* computer, never in the simulator."""
import math
import os
from pathlib import Path
import time

from .arena import check_motion
from .arena_store import ArenaReader
from .contract import PRESETS
from .dances import FactoryPlayer
from .handoff import FRESH, MC, ODOM, VELOCITY, SDK_PRIORITY, SOURCE_TIMEOUT_MS, PhysicalFeedback, external_velocity_readers
from .session_history import reaped_source, source_name
from .mc_profile import WireProfile

SRV = "/aimdk_5Fmsgs/srv/"


def check_environment():
    if os.uname().sysname != "Linux":
        raise RuntimeError("实机模式需要已配置 AimDK 的 Linux 开发机")
    if (os.getenv("ROS_LOCALHOST_ONLY") == "1" or os.getenv("ROS_DOMAIN_ID", "0") == "47"
            or os.getenv("ROS_DISTRO") != "humble"
            or os.getenv("RMW_IMPLEMENTATION", "rmw_fastrtps_cpp") != "rmw_fastrtps_cpp"):
        raise RuntimeError("请加载真机的 ROS 2 Humble / Fast DDS 环境，不要使用仿真环境")
    profile = os.getenv("FASTRTPS_DEFAULT_PROFILES_FILE") or os.getenv("FASTDDS_DEFAULT_PROFILES_FILE")
    if not profile or not Path(profile).is_file():
        raise RuntimeError("请先加载连接单台 X2 的开发网口 DDS 配置")


class RobotLink(PhysicalFeedback):
    def __init__(self, sid, runs, *, wire_profile=None):
        check_environment()
        import rclpy
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
        from rclpy.signals import SignalHandlerOptions
        try:
            from aimdk_msgs.msg import JointStateArray, McCommonState, McInputAction, McLocomotionVelocity
            from aimdk_msgs.srv import SetMcInputSource, SetMcPresetMotion
        except ImportError as exc:
            raise RuntimeError("未加载与机载 g14fe2e8 匹配的 AimDK Python 接口") from exc
        from nav_msgs.msg import Odometry

        if "input_source" not in SetMcPresetMotion.Request.get_fields_and_field_types():
            raise RuntimeError("预设动作接口版本不匹配，请加载机载 g14fe2e8 对应的 AimDK")
        self.ros = rclpy
        self.Velocity, self.Register, self.Preset, self.Op = McLocomotionVelocity, SetMcInputSource, SetMcPresetMotion, McInputAction
        super().__init__(source_name(sid), retired_proof=lambda name: reaped_source(runs, name),
                         wire_profile=WireProfile.read(runs) if wire_profile is None else wire_profile)
        self.arena = ArenaReader(runs)
        # A previous session may have submitted a preset immediately before reconnect.
        self.preset_until = time.monotonic()+2+max(r["duration_ms"] for r in PRESETS.values())/1000
        self.registered = False
        self.joints = {}
        self.robot_readers = 0
        self.next_graph = 0.
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        self.node = rclpy.create_node("malecns_x2_" + sid[:12], enable_rosout=False, start_parameter_services=False)
        self.executor = SingleThreadedExecutor()
        self.executor.add_node(self.node)
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE)
        self.node.create_subscription(McCommonState, MC, self._mc, qos)
        self.node.create_subscription(Odometry, ODOM, self._odom, qos)
        for group in ("arm", "waist"):
            self.node.create_subscription(JointStateArray, f"/aima/hal/joint/{group}/state",
                                          lambda m, group=group: self._joints(group, m), qos)
        rc_qos = QoSProfile(depth=16, reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE)
        self.node.create_subscription(McLocomotionVelocity, VELOCITY, self.velocity_sample, rc_qos)
        self.pub = self.node.create_publisher(McLocomotionVelocity, VELOCITY, 1)
        self.reg = self.node.create_client(SetMcInputSource, SRV + "SetMcInputSource")
        self.pre = self.node.create_client(SetMcPresetMotion, SRV + "SetMcPresetMotion")
        self.dance_player = None
        if wire_profile is not None:  # PC2 worker only
            try:
                from aimdk_msgs.srv import GetMcMotions, SetMcMotion
            except ImportError:
                pass  # Older SDKs have gestures but no factory player.
            else:
                self.dance_player = FactoryPlayer(self, SRV, GetMcMotions, SetMcMotion)

    def _joints(self, group, msg):
        if not self._new(group, msg):
            return
        current = {j.name:(j.position,j.velocity) for j in msg.joints
                   if not j.error_code and math.isfinite(j.position) and math.isfinite(j.velocity)}
        self.joints[group] = (time.monotonic(), current if len(current)==len(msg.joints) else {})

    def spin(self):
        end = time.monotonic()+.020
        for _ in range(24):
            self.executor.spin_once(timeout_sec=.001)
            if time.monotonic() >= end: break
        time.sleep(max(0., end-time.monotonic()))
        if time.monotonic() >= self.next_graph:
            previous = self.profile_epoch
            self.sample_graph(self.node)
            if self.profile_epoch != previous:
                self.joints.clear()
            self.robot_readers = external_velocity_readers(self.node)
            self.next_graph = time.monotonic()+.25

    def reason(self, idle=False, *, gate="standby"):
        why = self.ready_reason(idle=idle, gate=gate)
        if why: return why
        if not self.reg.service_is_ready() or not self.pre.service_is_ready() or not self.robot_readers:
            return "等待真机动作接口"
        return None

    def joint_values(self, names):
        values = {}
        for stamp, group in self.joints.values():
            if time.monotonic()-stamp <= FRESH:
                values.update(group)
        if not names or not all(n in values for n in names):
            raise RuntimeError("缺少本次手势的新鲜关节反馈")
        return [values[n] for n in names]

    def _source(self, obj):
        obj.name, obj.priority, obj.timeout = self.source, SDK_PRIORITY, SOURCE_TIMEOUT_MS

    def registration(self, op):
        if op in (self.Op.INPUTACTION_ADD,self.Op.INPUTACTION_ENABLE):
            if self._open_panel_walk(): self.arena.sample(self, require_center=False)
            else: self.arena.sample(self)
        r = self.Register.Request()
        r.request.header.stamp = self.node.get_clock().now().to_msg()
        r.action.value = op
        self._source(r.input_source)
        return self.reg.call_async(r)

    def _open_panel_walk(self):
        return getattr(self,"walking_mode","bounded")=="open" and not getattr(self,"autonomous",False)

    def velocity(self, forward, turn):
        if forward != 0 or turn != 0:
            extended=(time.monotonic()<self.preset_until or not self.mc or
                      self.mc[1].motion_status.player_state.value!=0)
            sample=(self.arena.sample(self, require_center=False) if self._open_panel_walk() and not extended else self.arena.sample(self))
            forward,turn=check_motion(*sample, forward=forward, turn=turn, extended=extended,
                                      autonomous=getattr(self,"autonomous",False), walking_mode=getattr(self,"walking_mode","bounded"))
        m = self.Velocity()
        m.header.stamp = self.node.get_clock().now().to_msg()
        m.source = self.source
        m.forward_velocity, m.lateral_velocity, m.angular_velocity = forward, 0., turn
        self.pub.publish(m)
        return forward,turn

    def preset(self, row, cancel=False):
        if not cancel:
            check_motion(*self.arena.sample(self), preset=row, autonomous=getattr(self,"autonomous",False),
                         manual_open_action=getattr(self,"manual_open_action",False))
            self.preset_until=max(self.preset_until,time.monotonic()+2+row["duration_ms"]/1000)
        r = self.Preset.Request()
        r.header.stamp = self.node.get_clock().now().to_msg()
        self._source(r.input_source)
        r.motion.value, r.area.value = (0 if cancel else row["motion"]), row["area"]
        r.interrupt, r.ani_path, r.play_timestamp = cancel, "", 0
        return self.pre.call_async(r)

    def close(self):
        try:
            if self.registered and self.reg.service_is_ready():
                f = self.registration(self.Op.INPUTACTION_DELETE)
                end = time.monotonic()+.35
                while not f.done() and time.monotonic()<end:
                    self.spin()
        finally:
            self.executor.shutdown()
            self.node.destroy_node()
            self.ros.shutdown()
