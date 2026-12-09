"""Verify one documented preset against live player, HAL arm/waist joints and odometry."""
import argparse
import json
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

from session import atomic, read, require


def execute(root, rid):
    sys.path.insert(0, "/")
    from exhibit.contract import PRESETS, read_decision
    require(root.parent == Path("/agibot/data/var") and socket.if_nameindex() == [(1, "lo")]
            and os.environ.get("ROS_DOMAIN_ID") == "47" and os.environ.get("ROS_LOCALHOST_ONLY") == "1"
            and os.readlink("/proc/self/ns/pid") == (root/"pidns").read_text(), "Not owned simulation")
    decision, case = read_decision(root, rid)
    panel=read(root/"bridge_registration.json").get("panel_commands") is True
    autonomous = panel and decision.get("autonomous") is True
    row = PRESETS[decision["decoded"]]
    from malecns_lab.experiments.x2_preset_compat import isolated_environment
    from malecns_lab.experiments import x2_preset_identity as abi
    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
    from rclpy.signals import SignalHandlerOptions
    from aimdk_msgs.msg import JointStateArray, McCommonState
    from nav_msgs.msg import Odometry
    stamp = time.monotonic
    targets = {j["joint"]: j for j in row["feedback"]}
    joints, baseline = {}, {}
    swings = {n: 0. for n in targets}
    player = odom = None
    sent = cancel = playing_at = interrupt_at = idle_after_play = None
    identity_ok = True
    pose_error = max_speed = float("inf")
    directed_ok = settled = False
    ack = cancel_ack = failure = outcome = None
    moves = 0
    def common(msg):
        nonlocal player, identity_ok, playing_at, interrupt_at, idle_after_play
        now = stamp()
        m = msg.motion_status
        state, name, area, typ = m.player_state.value, Path(m.motion).name, m.control_area.value, m.type.value
        player = (now, state, msg.body_status.value == 1 and msg.action_info.status.value == 100
                  and msg.action_info.action_desc == "STAND_DEFAULT", name, area, typ)
        if sent is None or now < sent: return
        if state in (1, 2):
            if (area != row["area"] or typ != 1 or name not in
                    (str(row["motion"]), row["asset"], Path(row["asset"]).stem) or idle_after_play):
                identity_ok = False
            if state == 2 and identity_ok and playing_at is None:
                playing_at = now
        elif state == 3:
            if area != row["area"] or name != "0" or typ != 1 or not (case/"authorize-cancel").is_file():
                identity_ok = False
            elif cancel is not None and now >= cancel and interrupt_at is None:
                interrupt_at = now
        elif state == 0:
            if playing_at is not None and idle_after_play is None: idle_after_play = now
        else: identity_ok = False

    def positions(msg):
        nonlocal moves
        now = stamp()
        for j in msg.joints:
            if j.name not in targets: continue
            require(not j.error_code and all(map(math.isfinite, (j.position, j.velocity))), "Invalid HAL joint: " + j.name)
            joints[j.name] = (now, j.position, j.velocity)
            if playing_at is not None and idle_after_play is None and j.name in baseline:
                target = targets[j.name]
                delta = target["peak_rad"]-target["start_rad"]
                swings[j.name] = max(swings[j.name], math.copysign(1.,delta)*(j.position-baseline[j.name]))
                moves += 1

    def body(msg):
        nonlocal odom
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        v, w = msg.twist.twist.linear, msg.twist.twist.angular
        odom = (stamp(), math.hypot(v.x, v.y), abs(w.z), p.z, 1-2*(q.x*q.x+q.y*q.y))

    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node("malecns_preset_body_observer")
    qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE)
    node.create_subscription(McCommonState, "/aima/mc/common/state", common, qos)
    node.create_subscription(Odometry, "/aima/hal/odom/state", body, qos)
    node.create_subscription(JointStateArray, "/aima/hal/joint/arm/state", positions, qos)
    if any(n.startswith("waist_") for n in targets):
        node.create_subscription(JointStateArray, "/aima/hal/joint/waist/state", positions, qos)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: (case/"sim-stop").touch())

    env = isolated_environment()
    env["PYTHONPATH"] = "/transport/transport_src"
    command = ["/bin/bash","--noprofile","--norc","-ec",
               "source /opt/ros/humble/setup.bash; source " + str(abi.LINUX_ROOT/"install/local_setup.bash") +
               '; exec /usr/bin/python3 /scripts/live_sim/preset_sender.py "$1" "$2"', "--", str(root), rid]
    def flagged():
        return ((case/"sim-stop").exists() or (root/"shutdown").exists() or
                time.time() - (root/"heartbeat").stat().st_mtime > 3)
    def marker(name):
        p = case/(name+".json")
        return read(p) if p.is_file() else None
    result = dict(request_id=rid, key=row["key"], motion=row["motion"], area=row["area"], asset=row["asset"],
                  asset_sha256=row["sha256"], joint_targets=list(targets))
    # Measure relative to the active joint, respecting documented model joint limits.
    requested_swing = {}
    for n, j in targets.items():
        lo, hi = j.get("sim_limits_rad", [-math.inf, math.inf])
        requested_swing[n] = abs(max(lo, min(hi, j["peak_rad"])) - j["start_rad"])
    child = None
    steady_since = last_sample = None
    last_player_notice = -math.inf
    try:
        child = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL)
        deadline = stamp()+row["duration_ms"]/1000+15
        with (case/"preset-samples.jsonl").open("x", buffering=1) as samples:
            while stamp()<deadline:
                if sent is None and (m:=marker("preset-sent")): sent=m["t"]
                if cancel is None and (m:=marker("cancel-sent")): cancel=m["t"]
                if ack is None: ack=marker("preset-ack")
                if cancel is not None and cancel_ack is None: cancel_ack=marker("cancel-ack")
                rclpy.spin_once(node, timeout_sec=.01)
                now = stamp()
                refusal=marker("arena-refusal")
                if not sent and refusal and refusal.get("request_id")==rid:
                    outcome="arena_boundary";result["arena_message"]=refusal["message"];break
                if autonomous and not sent and (busy:=marker("busy-refusal")) and busy.get("request_id")==rid:
                    outcome="body_busy";break
                if panel and ack and ack.get("request_id")==rid and sent is not None:
                    if ack["code"]!=0:
                        outcome="rejected"
                        break
                    require(ack["state"]==400, "Unexpected preset acknowledgement")
                    if not autonomous or flagged():
                        outcome="accepted"; break  # receipt only, never physical completion
                require(child.poll() in (None,0), "Set helper failed; see preset.log")
                if child.poll()==0 and not sent and flagged():
                    outcome="not_sent"; break
                fresh = (player and odom and now-min(player[0], odom[0]) < .4
                         and all(n in joints and now-joints[n][0]<.4 for n in targets))
                if not fresh:
                    if sent is not None and now-sent > .6: raise RuntimeError("Missing fresh player, body or joint feedback")
                    continue
                standing = player[2] and odom[3] > .50 and odom[4] > .82
                stationary = standing and odom[1]<.025 and odom[2]<.04
                if autonomous:
                    require(identity_ok, "Unexpected autonomous preset player")
                    if not sent and now-last_player_notice >= .04:
                        idle=not flagged() and stationary and player[1]==0
                        atomic(case/"free-player.json",dict(request_id=rid,t=min(player[0],odom[0]),idle=idle))
                        if idle: (case/"authorize-set").touch(exist_ok=True)
                        last_player_notice=now
                    if ack and playing_at is not None and player[1]==2 and (last_sample is None or now-last_sample>=.1):
                        last_sample=now
                        atomic(case/"feedback.json",dict(request_id=rid,t=now,measured=True,preset_playing=True,player=2))
                    if (ack and playing_at is not None and idle_after_play is not None
                            and player[1]==0):
                        outcome="played"; break
                    continue  # No counter-command: a return to manual cannot replay or interrupt a gesture.
                if panel and not flagged():
                    if not sent: (case/"authorize-set").touch(exist_ok=True)
                    continue  # ordinary panel commands end on the service response
                require(identity_ok, "Unexpected MC player identity or transition")
                if not baseline and stationary and player[1]==0 and not flagged():
                    baseline.update({n: joints[n][1] for n in targets})
                    (case/"authorize-set").touch()
                if flagged() and sent is not None and player[1] in (1,2):
                    (case/"authorize-cancel").touch(exist_ok=True)
                if not sent: continue
                require(standing, "Body left standing envelope")
                directed_ok = all(swings[n] >= .40*requested_swing[n] for n in targets)
                pose = "start_rad" if cancel is not None else "end_rad"
                pose_error = max(abs(joints[n][1]-j[pose]) for n,j in targets.items())
                max_speed = max(abs(joints[n][2]) for n in targets)
                if last_sample is None or now-last_sample>=.08:
                    last_sample=now
                    snap=dict(request_id=rid,t=now,feedback_type="preset",player=player[1],player_motion=player[3],
                              player_area=player[4],player_type=player[5],joint_peak_rad=max(swings.values()),
                              pose_error_rad=pose_error,joint_signed_excursion_rad=dict(swings),
                              joints={n:joints[n][1] for n in targets},joint_speed_rad_s=max_speed,
                              measured=bool(playing_at and directed_ok),v_m_s=odom[1],yaw_rate=odom[2])
                    samples.write(json.dumps(snap,allow_nan=False)+"\n")
                    atomic(case/"feedback.json",snap)
                accepted = ack and ack["code"]==0 and ack["state"]==400
                natural = playing_at is not None and idle_after_play is not None and directed_ok and cancel is None
                cancelled = (cancel is not None and cancel_ack and cancel_ack["code"]==0 and cancel_ack["state"]==400
                             and cancel_ack["task_id"]!=ack["task_id"] and interrupt_at and player[0]>interrupt_at)
                if accepted and (natural or cancelled) and player[1]==0 and stationary and pose_error<.20 and max_speed<.09:
                    if steady_since is None: steady_since=now
                    if now-steady_since>=1.:
                        settled=True
                        outcome="stopped" if cancelled else "completed"
                        break
                else: steady_since=None
            if not outcome:
                raise RuntimeError("No confirmed playback/return before timeout: " +
                                   json.dumps(dict(playing=playing_at,player=player,matched=directed_ok,
                                   swings=swings,pose_error=pose_error,max_speed=max_speed,interrupt=interrupt_at)))
    except Exception as exc:
        failure = str(exc)
    finally:
        (case/"close-sender").touch()
        if child is not None:
            try: child.wait(timeout=2.5)
            except subprocess.TimeoutExpired: child.terminate(); child.wait(timeout=2)
        result.update(outcome=outcome,failure=failure,sent_at=sent,ack=ack,playing_at=playing_at,
                      idle_at=idle_after_play,matched=directed_ok,settled=settled,joint_readings=moves,
                      measured_peak_rad=swings,required_swing_rad=requested_swing,
                      pose_error_rad=pose_error if math.isfinite(pose_error) else None,settled_s=(stamp()-steady_since if settled else 0),
                      cancel_sent_at=cancel,cancel_ack=cancel_ack,interrupt_at=interrupt_at,
                      final_player=list(player) if player else None)
        atomic(case/"preset-feedback.json", result)
        node.destroy_node(); rclpy.shutdown()
    return int(bool(failure))


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--request",required=True)
    args=parser.parse_args()
    sys.exit(execute(args.root.resolve(strict=True),args.request))
