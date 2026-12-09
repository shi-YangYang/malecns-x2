"""Hold-to-drive interaction and finite offline diagnostics with measured stopping. Only run inside the dedicated official X2 simulator."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import signal
import time


LINEAR_SIGN = {"ADVANCE": 1, "RETREAT": -1}


def request_motion(core, skill, ttl):
    if skill != "RETREAT":
        return core.request_velocity(skill, 1., ttl)
    # The private transport calls its guarded segment state "FORWARD" even for turns.
    # Give that state an explicit signed target, without changing transport or SDK.
    if not 0 < ttl <= 2.:
        core.request_stop("invalid_retreat_ttl", failure=True)
        return False
    core.base_motion_requested = True
    core.target = (-.30, 0., 0.)
    return core.request_forward(ttl)


def measured_motion(skill, forward, lateral, angle):
    if skill in LINEAR_SIGN:
        travel = LINEAR_SIGN[skill] * forward
        return travel > .10 and abs(lateral) < travel and abs(angle) < .5
    if skill in ("TURN_LEFT", "TURN_RIGHT"):
        return (angle if skill == "TURN_LEFT" else -angle) >= .20
    return skill == "HOLD" and math.hypot(forward, lateral) < .025 and abs(angle) < .035


class EndGrip(Exception):
    """End this input without replaying it; final feedback decides the outcome."""


def gait_transition_refused(core, reason, now):
    # An owned, upright controller can decline the stand -> walk transition.
    # ready_reason checks ownership and fresh MC/odometry before gait readiness.
    return (reason in ("startup_transition_timeout", "mc_not_ready")
            and core.mc is not None and core.mc.mode in ("STAND_DEFAULT", "LOCOMOTION_DEFAULT")
            and core.mc.action_status in ((100, 200) if reason == "startup_transition_timeout" else (200,))
            and core.ready_reason(now) in (None, "mc_not_ready"))


def held_sim_target(core, stick, sensor, now, distance, angle, trim=0., *, neutral=False, claim=False):
    """Only the interactive simulator uses this adapter; finite diagnostic skills are unchanged."""
    if not sensor or not core.odom or not core.mc:
        raise RuntimeError("Missing interactive simulation feedback")
    reason = core._active_reason(now)
    if reason:
        if core.state == "FORWARD" and gait_transition_refused(core, reason, now):
            raise EndGrip("gait_transition_rejected")
        raise RuntimeError(f"Interactive simulation drive unavailable: {reason}")
    walking = (core.state == "FORWARD" and core.mc.mode == "LOCOMOTION_DEFAULT"
               and core.mc.action_status == 100 and core.ready_reason(now) is None)
    return stick.target(now, sensor, core.odom.received, walking, distance, angle, trim, neutral=neutral, claim=claim)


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
    decision = permit = None
    if args.request:
        if (not re.fullmatch(r"[0-9a-f]{32}", args.request) or registration.get("mode") != "interactive"
                or startup["process_identity"].get("translated") is not False):
            raise ValueError("Not a native interactive simulator session")
        import sys
        sys.path.insert(0, "/")
        from exhibit.arena_calibration import effective_origin
        from exhibit.arena import ArenaBlocked, ArenaBoundary, PlanarVelocity, check_motion, sim_origin, sim_pose
        from exhibit.agent_drive import RightTurnServo, auto_right, fresh_arm, quarter_turn_rate
        from exhibit.contract import BASE, read_decision
        from exhibit.drive import CHORDS, DIRECTIONS, HEADING_GUARD, SWITCH_WINDOW, RenewedVelocity, SimPermit, stall_reason, straight_steering, switch_ticket
        from exhibit.joystick import BodyTravel, DriveStick, speed_bounds
        marker=session/"arena-preset.json"
        preset_until=json.loads(marker.read_text())["until"] if marker.exists() else 0.
        decision, root = read_decision(session, args.request)
        if decision["decoded"] in DIRECTIONS:
            permit = SimPermit(root, args.request)
        open_panel=bool(permit and decision.get("manual_open_walk") is True and not decision.get("autonomous"))
        def center(): return effective_origin(session/"arena-center.json",registration["session_id"],sim_origin(startup))
        launch_origin=None if open_panel else center()
        skill = BASE[decision["decoded"]]["skill"]
        actions = [skill]
    else:
        actions = registration["decoded_skills"]
    supported = {*LINEAR_SIGN, "TURN_LEFT", "TURN_RIGHT", "HOLD"}
    if permit and decision["decoded"] in CHORDS: supported.add(BASE[decision["decoded"]]["skill"])
    if not actions or not set(actions) <= supported:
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
    arena_end = None
    planar = PlanarVelocity() if decision else None
    velocity_xy = None
    interrupt_state = None
    origin = None
    last_snapshot = 0.
    servo = RightTurnServo() if permit and auto_right(decision["decoded"],decision.get("autonomous")) else None
    last_yaw = None
    total_turn = 0.
    drive_end = trip_yaw = entry_mode = None
    stick = speed_frame = path = None
    stream = (root/"base-samples.jsonl").open("x", buffering=1)
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda n, frame: cancelled.append(n))
    node = rclpy.create_node("malecns_exhibit_sim_base")
    pub = node.create_publisher(McLocomotionVelocity, "/aima/mc/locomotion/velocity", 10)

    def publish(value):
        nonlocal sent_motion, arena_end
        if permit and value != ZERO and (not permit.read() or cancelled or (root/"sim-stop").exists()):
            value = ZERO
        if decision and value != ZERO:
            o=core.odom
            try:
                if not o or value[1]!=0: raise ArenaBlocked("没有可用的活动区定位")
                extended=(time.monotonic()<preset_until or not speed_frame or speed_frame[1].motion_status.player_state.value!=0)
                v,w=check_motion(center() if open_panel and extended else launch_origin,sim_pose(o.position,o.quaternion),math.hypot(*o.linear[:2]),
                                 o.angular[2],time.monotonic()-o.received,velocity_xy,forward=value[0],turn=value[2],autonomous=decision.get("autonomous") is True,
                                 walking_mode="open" if open_panel else "bounded", extended=extended)
                value=(v,0.,w)
            except ArenaBlocked as exc:
                # The SDK classifies exceptions from its publisher as transport failures.
                # Publish neutral through the real SDK; end the grip outside that callback.
                arena_end=exc
                value=ZERO
        msg = McLocomotionVelocity()
        msg.header.stamp = node.get_clock().now().to_msg()
        msg.source = SOURCE
        msg.forward_velocity, msg.lateral_velocity, msg.angular_velocity = value
        pub.publish(msg)
        if value != ZERO: sent_motion = True
        return value

    core_type = VelocityCore
    if permit:
        class HeldCore(RenewedVelocity, VelocityCore):
            pass
        core_type = HeldCore
        if registration.get("panel_commands") is True and not (decision.get("agent_prepare") or decision.get("autonomous")):
            class PanelGrip(HeldCore):
                def tick(self):
                    first = self._first_nonzero_published_at
                    result = super().tick()
                    # A renewed manual grip uses the same gait-change window as a key handoff.
                    # Anchor it to the first command, never to subsequent renewals.
                    if first is None and self._first_nonzero_published_at is not None:
                        self._startup_transition_deadline = self._first_nonzero_published_at + SWITCH_WINDOW
                        result["startup_transition_deadline"] = self._startup_transition_deadline
                    return result
            core_type = PanelGrip
    core = core_type(publish, fixed_turn=True, feedback_turn=True,
                        turn_velocities={"TURN_LEFT": .8, "TURN_RIGHT": -.8})
    def odom(msg):
        nonlocal last_yaw, total_turn, velocity_xy
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        v, w = msg.twist.twist.linear, msg.twist.twist.angular
        ok = core.update_odom((p.x, p.y, p.z), (q.x, q.y, q.z, q.w), (v.x, v.y, v.z), (w.x, w.y, w.z))
        if ok and planar:
            velocity_xy=planar.sample(core.odom.received,core.odom.position[:2])
        if ok and permit and last_yaw is not None:
            current = yaw(core.odom.quaternion)
            total_turn += angle_delta(current, last_yaw)
            last_yaw = current
            if path: path.sample(core.odom.position, (math.cos(current), math.sin(current)))
    def mc(msg):
        nonlocal speed_frame
        ok = core.update_mc(msg.input_source.name, msg.action_info.action_desc,
                            msg.body_status.value, msg.action_info.status.value)
        speed_frame = (core.mc.received, msg) if ok and core.mc else None
    node.create_subscription(Odometry, "/aima/hal/odom/state", odom, qos_profile_sensor_data)
    node.create_subscription(McCommonState, "/aima/mc/common/state", mc, qos_profile_sensor_data)
    core.arm()

    def tick(stopping=False):
        nonlocal interrupt_state, last_snapshot, trip_yaw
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
        if permit and not stopping:
            until = permit.read()
            if not until: raise EndGrip(permit.ended)
            if core.intent_deadline is not None and not core.follow_permit(until):
                raise EndGrip("expired")  # never restart an expired motor segment
            if stick and core.intent_deadline is not None:
                f, _, angle = displacement()
                trim = 0.
                if stick.straight:
                    trim = straight_steering(total_turn)
                    if trim is None:
                        if not sent_motion or core.failures or core.ready_reason() is not None:
                            raise RuntimeError("Unhealthy motion at heading limit")
                        trip_yaw = total_turn
                        raise EndGrip(HEADING_GUARD)
                    if trim and speed_frame:
                        lo, hi = speed_bounds(speed_frame[1], "angular_bounds")
                        trim = max(lo, min(hi, trim))
                target = held_sim_target(core, stick, speed_frame, time.monotonic(),
                                         path.distance if stick.arc else f, angle, trim, neutral=bool(servo and servo.coast is not None), claim=not sent_motion)
                if target is None:
                    raise EndGrip(stall_reason(decision["decoded"]))
                if decision.get("agent_prepare") is True and decision["decoded"] in ("left","right"):
                    rate = (servo.command(time.monotonic(),angle,target[2]) if servo else
                            quarter_turn_rate(decision["decoded"],target[2],angle))
                    if rate is None: raise EndGrip("release")
                    target=(target[0],target[1],rate)
                core.target = target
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
                            yaw_deg=math.degrees(total_turn if permit else angle_delta(yaw(o.quaternion), h)), state=core.state,
                            v_m_s=math.hypot(*o.linear[:2]), yaw_rate=o.angular[2])
                if permit and decision.get("agent_prepare") is True:
                    snap["gate"] = ("drive" if core.state=="FORWARD" and core.mc
                                    and core.mc.mode=="LOCOMOTION_DEFAULT" and sent_motion else "drive_start")
                if path: snap["body_forward_m"] = path.distance
                if trip_yaw is not None:
                    snap.update(drive_end=HEADING_GUARD, trip_yaw_rad=trip_yaw)
                elif permit and drive_end == stall_reason(decision["decoded"]):
                    snap["drive_end"] = drive_end
                if stick and result["attempts"]:
                    v, _, w = result["attempts"][-1]["command"]
                    snap.update(forward_m_s=v, angular_rad_s=w)
                (root/"feedback.tmp").write_text(json.dumps(snap, allow_nan=False))
                (root/"feedback.tmp").replace(root/"feedback.json")
                last_snapshot = tic
        if not stopping:
            if core.failures:
                if (permit and sent_motion and len(core.failures) == 1 and
                        gait_transition_refused(core, core.failures[0], time.monotonic())):
                    raise EndGrip("gait_transition_rejected")
                raise RuntimeError(str(core.failures))
            if arena_end is not None:
                if isinstance(arena_end,ArenaBoundary): raise EndGrip("arena_boundary")
                raise RuntimeError(str(arena_end))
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

    def own_gait():
        return (core.ready_reason() is None and core.mc.source==SOURCE and core.mc.mode=="LOCOMOTION_DEFAULT"
                and core.mc.action_status==100 and not core.failures and speed_frame and
                speed_frame[1].motion_status.player_state.value==0)

    def admit():
        if decision and decision.get("autonomous") is True:
            return bool(standing() and speed_frame and speed_frame[1].motion_status.player_state.value==0)
        if standing(): return True
        if (permit and permit.read() and registration.get("panel_commands") is True
                and core.ready_reason(allow_empty_source=True) is None and core.mc.mode=="STAND_DEFAULT"):
            return True
        if not permit or not permit.read() or not own_gait(): return False
        if registration.get("panel_commands") is True: return True
        try: hand=json.loads((session/"gait-pass.json").read_text())
        except (ValueError,OSError): return False
        return (hand.get("next")==args.request and hand.get("session")==registration["session_id"] and
                0<hand["until"]-time.monotonic()<=SWITCH_WINDOW)

    try:
        client = node.create_client(SetMcInputSource, "/aimdk_5Fmsgs/srv/SetMcInputSource")
        wait(client.service_is_ready, 10, "MC registration unavailable")
        if permit:
            # Service discovery can precede the data/reply endpoints on a cold MC.
            wait(lambda: core.odom is not None and core.mc is not None, 3, "No live MC/odometry")
        for op in (McInputAction.INPUTACTION_ADD, McInputAction.INPUTACTION_ENABLE):
            for attempt in range(2 if permit else 1):
                r = SetMcInputSource.Request()
                r.request.header.stamp = node.get_clock().now().to_msg()
                r.action.value = op
                r.input_source.name, r.input_source.priority, r.input_source.timeout = SOURCE, 40, 1000
                future = client.call_async(r)
                if not permit:
                    wait(future.done, 3, "Registration timed out")
                else:
                    deadline = min(decision["created_mono"] + 4.8,
                                   time.monotonic() + (1.25 if attempt == 0 else 2.5))
                    while not future.done() and time.monotonic() < deadline:
                        tick()  # zero only; release/expiry still aborts admission
                if future.done(): break
                future.cancel()
                if attempt or time.monotonic() >= decision["created_mono"] + 4.8:
                    raise TimeoutError("Registration timed out")
                print("Retrying input-source registration before motion", flush=True)
            if future.result().response.header.code == 0:
                break
        else:
            raise RuntimeError("MC rejected source registration")
        core.confirm_source_registration()
        wait(admit, 12, "No verified standing or same-session gait handoff")
        entry_mode=core.mc.mode
        for active in actions:
            start = time.monotonic()
            if decision is not None and (start-decision["created_mono"] > 5 or (root/"sim-stop").exists()):
                raise InterruptedError("Motion admission expired or stopped")
            if permit and (decision.get("agent_prepare") is True or decision.get("autonomous") is True):
                # ROS discovery may take seconds. Until the host sees real, fresh
                # request-specific HAL + MC feedback, this worker can emit only zero.
                last_ready = -math.inf
                grant = root/"agent-arm.json"
                while True:
                    tick()
                    now = time.monotonic()
                    if now-decision["created_mono"] >= 4.8:
                        raise EndGrip("expired")
                    if not admit() or not core.odom or not core.mc or now-min(core.odom.received,core.mc.received) >= .2:
                        continue
                    if grant.is_file():
                        response=json.loads(grant.read_text())
                        # The host may create the grant after the preceding tick. Sample
                        # age after reading it, not before checking the filesystem.
                        checked=time.monotonic()
                        if (checked-decision["created_mono"] >= 4.8
                                or not fresh_arm(response,args.request,checked) or not permit.read()):
                            raise EndGrip("expired")
                        break
                    if now-last_ready >= .095:
                        sample=dict(request_id=args.request,t=now,gate="prepared",forward_m=0.,yaw_deg=0.)
                        (root/"feedback.tmp").write_text(json.dumps(sample,allow_nan=False))
                        (root/"feedback.tmp").replace(root/"feedback.json")
                        last_ready=now
            xy, heading = core.odom.position[:2], yaw(core.odom.quaternion)
            origin = (*xy, heading)
            if permit: last_yaw = heading
            def displacement():
                dx, dy = (core.odom.position[i]-xy[i] for i in range(2))
                return (dx*math.cos(heading)+dy*math.sin(heading), -dx*math.sin(heading)+dy*math.cos(heading),
                        total_turn if permit else angle_delta(yaw(core.odom.quaternion), heading))
            if permit:
                if not speed_frame: raise RuntimeError("No simulator speed bounds")
                stick = DriveStick(decision["decoded"], speed_frame[1],
                                   panel=decision.get("panel_hold") is True and not (decision.get("autonomous") or decision.get("agent_prepare")))
                if stick.arc: path = BodyTravel(xy)
                entry = stick.target(time.monotonic(), speed_frame, core.odom.received, False, 0., 0., claim=True)
                remaining = permit.read() - time.monotonic()
                if remaining <= 0: raise EndGrip(permit.ended or "expired")
                core.target = entry
                core.base_motion_requested = True
                if not core.request_forward(remaining):
                    raise RuntimeError("Hold admission failed: "+core.reason)
                while True:
                    tick()  # only fresh press events extend authority
                    f, side, angle = displacement()
                    if active.startswith("TURN_") and math.hypot(f,side) > .40:
                        raise RuntimeError("Unexpected cross-axis drift while driving")
            if active != "HOLD":
                turn = active.startswith("TURN_")
                direction = -1 if active == "TURN_RIGHT" else 1
                budget = 4. if turn else 1.8 if active == "RETREAT" else 1.4
                if not request_motion(core, active, budget+.15):
                    raise RuntimeError("Motion not admitted: "+core.reason)
                while time.monotonic()-start < budget:
                    tick()
                    f, side, angle = displacement()
                    if (registration.get("stop_test") and active == "ADVANCE" and f > .04
                            and core.state == "FORWARD" and not (root/"measured-moving.json").exists()):
                        (root/"measured-moving.json").write_text(json.dumps(dict(t=time.monotonic(), forward_m=f)))
                    if (math.hypot(f,side) > (0.40 if turn else .8)
                            or abs(angle) > (1.35 if turn else .5)):
                        raise RuntimeError("Exceeded simulation motion envelope")
                    if (turn and angle*direction >= .65) or (not turn and f*LINEAR_SIGN[active] >= .32):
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
            ok = measured_motion(active, f, side, angle)
            records.append(dict(skill=active, start=start, end=time.monotonic(), forward_m=f,
                lateral_m=side, yaw_rad=angle, stopped=stopped() or (not sent_motion and standing()),
                passed=bool(ok)))
            print(records[-1], flush=True)
            if not ok:
                raise RuntimeError("Final measured direction/displacement did not match "+active)
    except EndGrip as end:
        drive_end = str(end)
        last_snapshot = 0.  # report autonomous braking on the first stop tick
    except Exception as exc:
        failure = repr(exc)
    finally:
        core.request_stop("session_end")
        next_id=None
        settled_turn = servo is not None
        try:
            if sent_motion:
                publish(ZERO);neutral_at=time.monotonic()
                def observed_end():
                    nonlocal next_id
                    if stopped(): return True
                    if (settled_turn or failure or drive_end!="release" or not permit or cancelled or (root/"sim-stop").exists()
                            or (session/"shutdown").exists() or not own_gait()
                            or min(core.odom.received,core.mc.received)<=neutral_at): return False
                    ticket=switch_ticket(root,time.monotonic())
                    if not ticket:return False
                    next_id=ticket["next"]
                    marker=session/"gait-pass.tmp"
                    marker.write_text(json.dumps(dict(session=registration["session_id"],next=next_id,
                                                      until=time.monotonic()+SWITCH_WINDOW)))
                    marker.replace(session/"gait-pass.json")
                    return True
                if settled_turn or registration.get("panel_commands") is not True or drive_end!="release" or failure:
                    wait(observed_end, 14, "Final stop unconfirmed", stopping=True)
                if next_id: drive_end="direction_change"
            else:
                tick(stopping=True)
        except Exception as exc:
            failure = failure or repr(exc)
        publish(ZERO)
        if drive_end == "gait_transition_rejected" and (not sent_motion or not stopped() or not standing()
                or any(f not in ("startup_transition_timeout", "mc_not_ready") for f in core.failures)):
            failure = failure or "Gait rejection without healthy final stop"
        if trip_yaw is not None and (core.failures or not stopped() or not standing()):
            failure = failure or "Heading guard stop not confirmed by healthy MC and odometry"
        if permit and drive_end and sent_motion and origin and core.odom:
            f, side, angle = displacement()
            records.append(dict(skill=active, start=start, end=time.monotonic(), forward_m=f,
                                lateral_m=side, yaw_rad=angle, body_forward_m=path.distance if path else f, stopped=stopped()))
        (root/"base-feedback.json").write_text(json.dumps(dict(actions=records, failure=failure, interrupted=interrupt_state,
            input_released=bool(permit and not settled_turn and drive_end=="release" and registration.get("panel_commands") is True),
            sent_motion=sent_motion, drive_end=drive_end, trip_yaw_rad=trip_yaw, request_id=args.request,
            next_id=next_id, entry_mode=entry_mode, stopped=False if next_id else stopped(),
            closed_at=time.monotonic(),
            final_stop=stopped() if sent_motion else standing()), indent=2, allow_nan=False))
        stream.close()
        node.destroy_node()
        rclpy.shutdown()
    return int(bool(failure))


if __name__ == "__main__":
    raise SystemExit(main())
