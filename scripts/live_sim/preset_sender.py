"""One old-ABI Set client. Only the owned simulator and a qualified catalog entry are admitted."""
import json
import math
import os
from pathlib import Path
import socket
import sys
import time

from malecns_lab.experiments import x2_preset_identity as abi
from malecns_lab.experiments.x2_preset_compat import SERVICE
from session import atomic, read, require


def send(root, rid):
    sys.path.insert(0, "/")
    from exhibit.arena_calibration import effective_origin
    from exhibit.arena import ArenaBlocked, check_motion, sim_origin, sim_pose
    from exhibit.contract import PRESETS, read_decision
    require(root.parent == Path("/agibot/data/var") and socket.if_nameindex() == [(1, "lo")]
            and os.environ.get("ROS_LOCALHOST_ONLY") == "1" and os.environ.get("ROS_DOMAIN_ID") == "47"
            and os.readlink("/proc/self/ns/pid") == (root / "pidns").read_text(), "Not owned simulator")
    d, case = read_decision(root, rid)
    p = PRESETS[d["decoded"]]
    start = read(root / "sim_startup.json")
    require(start["session_id"] == d["session"] and start["status"] == "ready"
            and Path(f"/proc/{int(start['simulator_pid'])}/exe").resolve() == Path(start["process_identity"]["executable"])
            and start["process_identity"].get("translated") is False, "No verified official simulator")
    import rclpy
    from aimdk_msgs.srv import SetMcPresetMotion
    from nav_msgs.msg import Odometry
    from rclpy.qos import qos_profile_sensor_data
    rclpy.init()
    node = rclpy.create_node("malecns_documented_preset_set")
    try:
        manual_open_action=d.get("manual_open_action") is True and "autonomous" not in d
        origin=effective_origin(root/"arena-center.json", d["session"], sim_origin(start), allow_missing=manual_open_action)
        latest=None
        autonomous=d.get("autonomous") is True
        def player_idle():
            # The legacy Set ABI does not define McCommonState. The native ABI
            # observer supplies only a short-lived, per-request measurement.
            try:
                frame=read(case/"free-player.json")
                return (frame["request_id"]==rid and frame["idle"] is True
                        and 0 <= time.monotonic()-frame["t"] < .2)
            except (OSError,ValueError,TypeError,KeyError):
                return False
        def position(msg):
            nonlocal latest
            p,q=msg.pose.pose.position,msg.pose.pose.orientation
            v,w=msg.twist.twist.linear,msg.twist.twist.angular
            latest=(time.monotonic(),(p.x,p.y),(q.x,q.y,q.z,q.w),math.hypot(v.x,v.y),w.z)
        node.create_subscription(Odometry,"/aima/hal/odom/state",position,qos_profile_sensor_data)
        client = node.create_client(SetMcPresetMotion, SERVICE)
        abi.runtime_identity(abi.LINUX_ROOT, "v1.0.0")
        def stop():
            return ((case/"sim-stop").exists() or (root/"shutdown").exists()
                    or time.time()-(root/"heartbeat").stat().st_mtime > 3)
        def call(cancel):
            req = SetMcPresetMotion.Request()
            req.header.stamp = node.get_clock().now().to_msg()
            req.motion.value, req.area.value = (0 if cancel else p["motion"]), p["area"]
            req.interrupt, req.ani_path, req.play_timestamp = cancel, "", 0
            prefix = "cancel" if cancel else "preset"
            now = time.monotonic()
            f = client.call_async(req)  # exactly one request, never retry an unknown result
            atomic(case/(prefix+"-sent.json"), dict(t=now, request_id=rid, motion=req.motion.value, area=req.area.value))
            while not f.done() and time.monotonic()-now < 2:
                rclpy.spin_once(node, timeout_sec=.005)
            require(f.done() and f.result() is not None, "Set service did not acknowledge " + prefix)
            resp = f.result().response
            ack = dict(t=time.monotonic(), request_id=rid, code=resp.header.code, state=resp.state.value, task_id=resp.task_id)
            atomic(case/(prefix+"-ack.json"), ack)
            require(ack["code"] == 0 and ack["state"] == 400, "MC rejected " + prefix + ": " + str(ack))
        while not stop():
            if latest and (not autonomous or player_idle()) and client.service_is_ready() and (case/"authorize-set").is_file(): break
            if autonomous and time.monotonic()-d["created_mono"] >= 4.8:
                atomic(case/"busy-refusal.json",dict(request_id=rid));return
            require(time.monotonic() - d["created_mono"] < 5, "Preset admission expired")
            rclpy.spin_once(node, timeout_sec=.01)
        if stop(): return
        read_decision(root, rid)  # recheck age and votes immediately before actuating
        if stop(): return
        try:
            tic,xy,q,speed,turn=latest
            check_motion(origin,sim_pose(xy,q),speed,turn,time.monotonic()-tic,preset=p,autonomous=d.get("autonomous") is True,
                         manual_open_action=manual_open_action)
        except ArenaBlocked as exc:
            atomic(case/"arena-refusal.json",dict(request_id=rid,message=str(exc)))
            return
        if autonomous and (not player_idle() or speed>=.035 or abs(turn)>=.055):
            atomic(case/"busy-refusal.json",dict(request_id=rid))
            return
        if stop(): return
        atomic(root/"arena-preset.json",dict(until=time.monotonic()+2+p["duration_ms"]/1000))
        call(False)
        until = time.monotonic() + 25
        while not (case/"close-sender").exists():
            if stop() and (case/"authorize-cancel").is_file():
                call(True)
                return
            require(time.monotonic() < until, "Playback observer timed out")
            time.sleep(.01)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    send(Path(sys.argv[1]).resolve(strict=True), sys.argv[2])
