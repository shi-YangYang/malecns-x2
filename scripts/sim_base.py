"""Finite, odometry-gated base motions. Only run inside the dedicated official X2 simulator."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import signal
import time


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run", type=Path)
    p.add_argument("--request", help="one fresh, same-session interactive readout")
    args = p.parse_args()
    root = args.run.resolve(strict=True)
    if (root.parent != Path("/agibot/data/var") or os.environ.get("ROS_DOMAIN_ID") != "47"
            or os.environ.get("ROS_LOCALHOST_ONLY") != "1"):
        p.error("Only the isolated simulation ROS graph is supported")
    startup = json.loads((root/"sim_startup.json").read_text())
    registration = json.loads((root/"bridge_registration.json").read_text())
    if (startup.get("status") != "ready" or startup["run_id"] != root.name
            or startup["session_id"] != registration["session_id"] or not registration["simulation_only"]
            or startup["process_identity"]["program"] != "/workspace/sim_mujoco/bin/aima-sim-app"
            or not Path(f"/proc/{int(startup['simulator_pid'])}").exists()):
        raise ValueError("Missing owned and reset official simulator")
    session = root
    decision = None
    if args.request:
        if (not re.fullmatch(r"[0-9a-f]{32}", args.request) or registration.get("mode") != "interactive"
                or startup["process_identity"].get("translated") is not False):
            raise ValueError("Not a native interactive simulator session")
        import sys
        sys.path.insert(0, "/")
        from exhibit.contract import BASE, read_decision
        decision, root = read_decision(session, args.request)
        skill = BASE[decision["decoded"]]["skill"]
        actions = [skill]
    else:
        actions = registration["decoded_skills"]
    if not actions or any(a not in ("ADVANCE", "TURN_LEFT", "TURN_RIGHT", "HOLD") for a in actions):
        raise ValueError("Unsupported base intent")

    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from rclpy.signals import SignalHandlerOptions
    from aimdk_msgs.msg import McCommonState, McInputAction, McLocomotionVelocity
    from aimdk_msgs.srv import SetMcInputSource
    from nav_msgs.msg import Odometry
    from malecns_lab.control.x2 import SOURCE, ZERO
    from malecns_lab.control.x2_skills import VelocityCore, yaw, angle_delta

    active = None
    cancelled = []
    records = []
    failure = None
    sent_motion = False
    interrupt_state = None
    origin = None
    last_snapshot = 0.
    stream = (root/"base-samples.jsonl").open("x", buffering=1)
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda n, frame: cancelled.append(n))
    node = rclpy.create_node("malecns_exhibit_sim_base")
    pub = node.create_publisher(McLocomotionVelocity, "/aima/mc/locomotion/velocity", 10)

    def publish(value):
        msg = McLocomotionVelocity()
        msg.header.stamp = node.get_clock().now().to_msg()
        msg.source = SOURCE
        msg.forward_velocity, msg.lateral_velocity, msg.angular_velocity = value
        pub.publish(msg)

    core = VelocityCore(publish, fixed_turn=True, feedback_turn=True,
                        turn_velocities={"TURN_LEFT": .8, "TURN_RIGHT": -.8})
    def odom(msg):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        v, w = msg.twist.twist.linear, msg.twist.twist.angular
        core.update_odom((p.x, p.y, p.z), (q.x, q.y, q.z, q.w), (v.x, v.y, v.z), (w.x, w.y, w.z))
    def mc(msg):
        core.update_mc(msg.input_source.name, msg.action_info.action_desc,
                       msg.body_status.value, msg.action_info.status.value)
    node.create_subscription(Odometry, "/aima/hal/odom/state", odom, qos_profile_sensor_data)
    node.create_subscription(McCommonState, "/aima/mc/common/state", mc, qos_profile_sensor_data)
    core.arm()

    def tick(stopping=False):
        nonlocal interrupt_state, last_snapshot
        tic = time.monotonic()
        for i in range(64):
            if time.monotonic()-tic >= .009:
                break
            rclpy.spin_once(node, timeout_sec=.001)
        stale = decision is not None and (time.time()-(session/"heartbeat").stat().st_mtime > 3
                                          or (session/"shutdown").exists())
        if not stopping and (cancelled or stale or (root/"sim-stop").exists()):
            interrupt_state = dict(t=time.monotonic(), state=core.state, skill=active,
                                   pos=core.odom.position if core.odom else None)
            core.request_stop("independent_sim_stop")
            raise InterruptedError("independent_sim_stop")
        result = core.tick()
        o = core.odom
        if o is not None:
            stream.write(json.dumps(dict(t=tic, skill=active, pos=o.position, yaw=yaw(o.quaternion),
                v=o.linear[:2], wz=o.angular[2], mc=core.mc.mode if core.mc else None,
                state=core.state, command=[a["command"] for a in result["attempts"]]))+"\n")
            if decision and origin and tic-last_snapshot >= .10:
                x,y,h = origin
                dx,dy = o.position[0]-x,o.position[1]-y
                snap = dict(request_id=args.request, t=tic, forward_m=dx*math.cos(h)+dy*math.sin(h),
                            yaw_deg=math.degrees(angle_delta(yaw(o.quaternion), h)), state=core.state,
                            v_m_s=math.hypot(*o.linear[:2]), yaw_rate=o.angular[2])
                (root/"feedback.tmp").write_text(json.dumps(snap, allow_nan=False))
                (root/"feedback.tmp").replace(root/"feedback.json")
                last_snapshot = tic
        if core.failures and not stopping:
            raise RuntimeError(str(core.failures))
        time.sleep(max(0, .02-(time.monotonic()-tic)))

    def wait(check, timeout, message, stopping=False):
        end = time.monotonic() + timeout
        while not check():
            if time.monotonic() >= end:
                raise TimeoutError(message)
            tick(stopping)

    def stopped():
        return core.state == "STOPPED"

    def standing():
        return (core.ready_reason(allow_empty_source=True) is None and core.mc.mode == "STAND_DEFAULT"
                and math.hypot(*core.odom.linear[:2]) < .02 and abs(core.odom.angular[2]) < .03)

    try:
        client = node.create_client(SetMcInputSource, "/aimdk_5Fmsgs/srv/SetMcInputSource")
        wait(client.service_is_ready, 10, "MC registration unavailable")
        for op in (McInputAction.INPUTACTION_ADD, McInputAction.INPUTACTION_ENABLE):
            r = SetMcInputSource.Request()
            r.request.header.stamp = node.get_clock().now().to_msg()
            r.action.value = op
            r.input_source.name, r.input_source.priority, r.input_source.timeout = SOURCE, 40, 1000
            future = client.call_async(r)
            wait(future.done, 3, "Registration timed out")
            if future.result().response.header.code == 0:
                break
        else:
            raise RuntimeError("MC rejected source registration")
        core.confirm_source_registration()
        wait(standing, 12, "No upright/stationary MC + odometry")
        for active in actions:
            start = time.monotonic()
            if decision is not None and (start-decision["created_mono"] > 5 or (root/"sim-stop").exists()):
                raise InterruptedError("Motion admission expired or stopped")
            xy, heading = core.odom.position[:2], yaw(core.odom.quaternion)
            origin = (*xy, heading)
            def displacement():
                dx, dy = (core.odom.position[i]-xy[i] for i in range(2))
                return (dx*math.cos(heading)+dy*math.sin(heading), -dx*math.sin(heading)+dy*math.cos(heading),
                        angle_delta(yaw(core.odom.quaternion), heading))
            if active != "HOLD":
                turn = active.startswith("TURN_")
                direction = -1 if active == "TURN_RIGHT" else 1
                budget = 4. if turn else 1.4
                if not core.request_velocity(active, 1., budget+.15):
                    raise RuntimeError("Motion not admitted: "+core.reason)
                sent_motion = True
                while time.monotonic()-start < budget:
                    tick()
                    f, side, angle = displacement()
                    if (registration.get("stop_test") and active == "ADVANCE" and f > .04
                            and core.state == "FORWARD" and not (root/"measured-moving.json").exists()):
                        (root/"measured-moving.json").write_text(json.dumps(dict(t=time.monotonic(), forward_m=f)))
                    if (math.hypot(f,side) > (0.40 if turn else .8)
                            or abs(angle) > (1.35 if turn else .5)):
                        raise RuntimeError("Exceeded simulation motion envelope")
                    if (turn and angle*direction >= .65) or (not turn and f >= .32):
                        break
            core.request_stop("zero_and_observe")
            # A visible HOLD is confirmed by new stationary samples, not by sending zero.
            if active == "HOLD" and not sent_motion:
                steady = None
                while time.monotonic()-start < 12:
                    tick()
                    steady = (steady or time.monotonic()) if standing() else None
                    if steady is not None and time.monotonic()-steady >= 1:
                        break
                else:
                    raise RuntimeError("No measured stationary window")
            else:
                wait(stopped, 14, "Stop not confirmed by odometry and MC")
            f, side, angle = displacement()
            ok = (f > .10 and abs(side) < f) if active == "ADVANCE" else (
                 (angle if active == "TURN_LEFT" else -angle) >= .20
                 if active.startswith("TURN_") else math.hypot(f,side)<.025 and abs(angle)<.035)
            records.append(dict(skill=active, start=start, end=time.monotonic(), forward_m=f,
                lateral_m=side, yaw_rad=angle, stopped=stopped() or (not sent_motion and standing()),
                passed=bool(ok)))
            print(records[-1], flush=True)
            if not ok:
                raise RuntimeError("Final measured direction/displacement did not match "+active)
    except Exception as exc:
        failure = repr(exc)
    finally:
        core.request_stop("session_end")
        try:
            if sent_motion:
                wait(stopped, 14, "Final stop unconfirmed", stopping=True)
            else:
                tick(stopping=True)
        except Exception as exc:
            failure = failure or repr(exc)
        publish(ZERO)
        (root/"base-feedback.json").write_text(json.dumps(dict(actions=records, failure=failure, interrupted=interrupt_state,
            sent_motion=sent_motion,
            closed_at=time.monotonic(),
            final_stop=stopped() if sent_motion else standing()), indent=2, allow_nan=False))
        stream.close()
        node.destroy_node()
        rclpy.shutdown()
    return int(bool(failure))


if __name__ == "__main__":
    raise SystemExit(main())
