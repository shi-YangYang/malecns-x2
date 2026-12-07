"""Mode routing and physical sender protocol, offline: no ROS graph, SSH, or hardware."""
from concurrent.futures import Future
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace as NS
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from scripts.start_exhibit import arguments
from malecns_lab.exhibit.codec import symbols_for
from malecns_lab.exhibit.drive import DIRECTIONS
from malecns_lab.exhibit.contract import PRESETS, intent_for, read_decision, read_robot_decision
from malecns_lab.exhibit.live import LiveExhibit, atomic, load
from malecns_lab.exhibit.http import Server
from malecns_lab.exhibit.robot_link import RobotLink
from malecns_lab.exhibit.handoff import PhysicalFeedback, external_velocity_readers
from malecns_lab.exhibit.robot_session import RobotSession, registration


def ack(code=0,task_id=1):
    f=Future(); f.set_result(NS(response=NS(header=NS(code=code),state=NS(value=400),task_id=task_id)))
    return f


def decision(root, rid, key):
    word=list(symbols_for(key))
    d=dict(schema="malecns.live-decision.v2",session=load(root/"bridge_registration.json")["session_id"],
           request_id=rid,decoded=key,intent=intent_for(key),graph_sha256="graph",created_mono=time.monotonic(),
           symbols=word,window_votes=[[s,s] for s in word])
    if root.name.startswith("robot-"): d["handset_generation"]=0
    case=root/"requests"/rid
    case.mkdir()
    if key in DIRECTIONS:
        d["control"]="hold"
        atomic(case/"drive-lease.json",dict(id=rid,seq=1,until=time.monotonic()+.70))
    atomic(case/"decision.json",d)
    return case


class ModeRouting(unittest.TestCase):
    def test_both_modes_serve_identical_control_and_display_pages(self):
        pages=[]
        for mode in ("dev","real"):
            app=NS(snapshot=lambda:{"mode":mode})
            with Server(0,app) as server:
                t=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.02});t.start()
                conn=HTTPConnection("127.0.0.1",server.server_port,timeout=2)
                try:
                    result=[]
                    for path in ("/control","/display","/api/state"):
                        conn.request("GET",path);res=conn.getresponse();self.assertEqual(res.status,200)
                        data=res.read()
                        if path=="/api/state":self.assertEqual(json.loads(data)["mode"],mode)
                        else:result.append(data)
                    pages.append(result)
                finally:conn.close();server.shutdown();t.join(2)
        self.assertEqual(pages[0],pages[1])

    def test_real_worker_rejects_sim_environment_before_opening_ros(self):
        with tempfile.TemporaryDirectory() as tmp:
            sid="d"*32; root=Path(tmp)/("robot-"+sid);root.mkdir()
            atomic(root/"bridge_registration.json",dict(session_id=sid,run_id=root.name,
                   target="real",simulation_only=False,mode="interactive",environment="commissioning"))
            worker=Path(__file__).resolve().parents[1]/"scripts"/"real_x2.py"
            proc=subprocess.run([sys.executable,str(worker),str(root)],capture_output=True,timeout=4,
                                env={**os.environ,"ROS_LOCALHOST_ONLY":"1"})
            self.assertNotEqual(proc.returncode,0)
            self.assertTrue(load(root/"failure.json")["error"])
            self.assertFalse((root/"link.json").exists())

    def test_startup_selects_one_target_and_decisions_cannot_cross(self):
        self.assertEqual(arguments([]).mode,"dev")
        with tempfile.TemporaryDirectory() as tmp:
            for mode in ("dev","real"):
                with self.subTest(mode=mode), patch.object(threading.Thread,"start"), patch("subprocess.Popen") as spawn:
                    args=arguments(["--mode",mode]); out=Path(tmp)/mode
                    launcher=Path("scripts/live_sim/start.sh" if mode=="dev" else "scripts/real_x2.py")
                    app=LiveExhibit("ref","sim-only-prefix",launcher,out,mode=args.mode)
                    try:
                        app.brain=NS(graph_hash="graph"); app.state["brain"]="ready"; app.start_target()
                        reg=load(app.simroot/"bridge_registration.json")
                        self.assertIs(reg["simulation_only"],mode=="dev")
                        self.assertEqual(app.snapshot()["mode"],mode)
                        cmd=spawn.call_args.args[0]
                        self.assertEqual(cmd,([str(launcher),"sim-only-prefix",str(app.simroot)] if mode=="dev" else
                                              ["/usr/bin/python3",str(launcher),str(app.simroot)]))
                        rid="a"*32;decision(app.simroot,rid,"wave")
                        good,bad=(read_decision,read_robot_decision) if mode=="dev" else (read_robot_decision,read_decision)
                        self.assertEqual(good(app.simroot,rid)[0]["decoded"],"wave")
                        with self.assertRaises(ValueError):bad(app.simroot,rid)
                        if mode=="real":
                            self.assertIsNone(app.camera());self.assertEqual(app._robot_status()[0],"waiting")
                            atomic(app.simroot/"link.json",dict(mode="real",session=reg["session_id"],t=time.monotonic()-2,ready=True))
                            self.assertEqual(app._robot_status()[0],"waiting")
                    finally:
                        if app.stream:app.stream.close()
                        app.journal.close()

    def test_real_standby_does_not_accept_a_direct_http_preset_submission(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(threading.Thread,"start"), patch("subprocess.Popen") as spawn:
            app=LiveExhibit("ref","sim-prefix","scripts/real_x2.py",Path(tmp)/"run",mode="real")
            try:
                app.brain=NS(graph_hash="graph");app.state["brain"]="ready";app.start_target()
                spawn.return_value.poll.return_value=None;app.state["sim"]="ready"
                atomic(app.simroot/"link.json",dict(mode="real",session=app.state["session"],t=time.monotonic(),ready=True,presets_ready=False,handset_generation=0))
                self.assertTrue(app._available())
                from malecns_lab.exhibit.live import Unavailable
                with self.assertRaisesRegex(Unavailable,"尚未准备好播放"):app.submit("wave","a"*32)
                self.assertIsNone(app.active);self.assertFalse(list((app.simroot/"requests").iterdir()))
            finally:app.stream.close();app.journal.close()

    def test_unknown_body_is_not_a_standing_confirmation(self):
        link=RobotLink.__new__(RobotLink)
        link.unique=link.profile_ok=True;now=time.monotonic();link.odom=(now,0.,0.,0.)
        link.mc=(now,NS(body_status=NS(value=0),action_info=NS(action_desc="STAND_DEFAULT",status=NS(value=100))))
        self.assertIn("站姿",link.reason(idle=True))

    def test_physical_preset_serializes_source_including_on_cancel(self):
        link=RobotLink.__new__(RobotLink)
        link.source="test";link.pre=Mock();link.node=Mock()
        link.preset_until=0.;link.arena=Mock()
        origin=(0.,0.,1.,0.)
        link.arena.sample.return_value=(origin,origin,0.,0.,0.,(0.,0.))
        link.Preset=NS(Request=lambda:NS(header=NS(),input_source=NS(),motion=NS(),area=NS()))
        for cancel in (False,True):
            link.preset(PRESETS["wave"],cancel)
            req=link.pre.call_async.call_args.args[0]
            self.assertEqual((req.input_source.name,req.input_source.priority,req.input_source.timeout),("test",40,1000))
            self.assertEqual((req.motion.value,req.area.value,req.interrupt),(0 if cancel else 1002,2,cancel))
        link.arena.sample.assert_called_once_with(link)  # Never block a cancellation on pose.


class FakeLink:
    Op=NS(INPUTACTION_ADD=1001,INPUTACTION_ENABLE=2001)
    source="test"
    def __init__(self):
        self.now=time.monotonic();self.calls=[];self.registered=False
        self.vx=0.;self.rc=NS(epoch=0,handset_generation=0);self.odom=(self.now,0.,0.,(0.,-2**-.5,0.,2**-.5),(0.,0.),0.);self.block=None;self.n=0;self.on_spin=lambda:None;self.position=0.
        self.player=NS(player_state=NS(value=0),control_area=NS(value=2),type=NS(value=1),motion="1002")
        self.mc=(self.now,NS(speed_status=NS(speed_mode=NS(value=1),angular_bounds=NS(min_value=-1.,max_value=1.),
                            forward_bounds=NS(min_value=-1.,max_value=.8)),motion_status=self.player,input_source=NS(name="test"),action_info=NS(action_desc="STAND_DEFAULT")))
    def spin(self):
        self.now+=.1;self.n+=1;self.mc=(self.now,self.mc[1])
        self.odom=(self.now,*self.odom[1:4],(self.odom[4][0]+.1*self.vx,0.),self.odom[5])
        self.on_spin()
    def owns(self):return self.mc[1].input_source.name==self.source
    def can_brake(self):return self.owns()
    def rejection_frame(self):return {"selected":self.mc[1].input_source.name}
    def reason(self,idle=False,*,gate="standby"):
        return self.block or ("控制源未确认" if gate in ("drive","preset") and not self.owns() else None)
    def stationary(self):return self.odom[1]==0 and self.odom[2]==0
    def returning_to_stand(self):return False
    def entering_walk(self):return False
    def moving_confirmed(self):return not self.stationary()
    def standing_confirmed(self):return self.stationary()
    def registration(self,op):self.calls.append(("source",op));return ack()
    def velocity(self,f,w):
        self.calls.append(("velocity",f,w));self.vx=f;self.odom=(self.now,abs(f),w,*self.odom[3:])
    def preset(self,row,cancel=False):
        self.calls.append(("preset",row["motion"],cancel));return ack(task_id=2 if cancel else 1)
    def joint_values(self,names):return [(self.position,0.) for _ in names]


class PhysicalRounds(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.sid="a"*32;self.rid="b"*32
        self.root=Path(tmp.name)/("robot-"+self.sid);(self.root/"requests").mkdir(parents=True)
        (self.root/"heartbeat").touch()
        atomic(self.root/"bridge_registration.json",dict(mode="interactive",target="real",environment="commissioning",session_id=self.sid,
               run_id=self.root.name,simulation_only=False,graph_sha256="graph"))
        self.link=FakeLink()
        timer=patch("time.monotonic",lambda:self.link.now)
        timer.start();self.addCleanup(timer.stop)
        self.session=RobotSession(self.root,registration(self.root),self.link,clock=lambda:self.link.now)
    def test_connect_only(self):
        self.link.on_spin=lambda:setattr(self.session,"running",False)
        self.session.run()
        self.assertEqual(self.link.calls,[])
    def test_release_sends_zero_and_never_restarts(self):
        case=decision(self.root,self.rid,"backward")
        def release():
            if self.link.n==3:atomic(case/"drive-end.json",dict(id=self.rid,reason="release"))
        self.link.on_spin=release
        self.assertEqual(self.session.handle(self.rid)["phase"],"completed")
        vs=[p[1:] for p in self.link.calls if p[0]=="velocity"]
        self.assertGreater(vs.count((-.2,0.)),1)
        self.assertTrue(all(p==(0.,0.) for p in vs[vs.index((0.,0.)):]))
    def test_arc_is_one_velocity_message_and_release_zeros_both_axes(self):
        case=decision(self.root,self.rid,"backward_right")
        def lift():
            if self.link.n==4: atomic(case/"drive-end.json",dict(id=self.rid,reason="release"))
        self.link.on_spin=lift
        outcome=self.session.handle(self.rid)
        vs=[p[1:] for p in self.link.calls if p[0]=="velocity"]
        self.assertEqual(vs[0],(-.2,-.25))
        self.assertEqual(vs[-1],(0.,0.))
        self.assertTrue(all(f<0 and w<0 for f,w in vs[:vs.index((0.,0.))]))
        self.assertNotEqual(outcome["phase"],"completed")  # mock odometry never rotated

    def test_stop_before_send_and_stale_after_send(self):
        case=decision(self.root,self.rid,"left");(case/"stop").touch()
        self.assertEqual(self.session.handle(self.rid)["phase"],"cancelled")
        self.assertEqual(self.link.calls,[])
        rid="c"*32;decision(self.root,rid,"right")
        self.link.on_spin=lambda:setattr(self.link,"block","反馈丢失")
        with self.assertRaisesRegex(RuntimeError,"反馈丢失"):self.session.handle(rid)
        self.assertEqual(self.link.calls[-1],("velocity",0.,0.))
    def test_gesture_is_one_shot_and_waits_for_body(self):
        decision(self.root,self.rid,"wave")
        def player():
            self.link.player.player_state.value=2 if self.link.n<4 else 0
            self.link.position=.3 if self.link.n<4 else 0.
        self.link.on_spin=player
        self.assertEqual(self.session.handle(self.rid)["phase"],"completed")
        self.assertEqual([c for c in self.link.calls if c[0]=="preset"],[("preset",1002,False)])
    def test_ack_without_playback_does_not_complete(self):
        decision(self.root,self.rid,"wave")
        with self.assertRaisesRegex(RuntimeError,"未确认"):self.session.handle(self.rid)
        # An ACK without matched playback is not authority to interrupt another player.
        self.assertEqual([c for c in self.link.calls if c[0]=="preset"],[("preset",1002,False)])

    def test_panel_wave_ack_does_not_claim_playback_or_standstill(self):
        self.session.venue=True;decision(self.root,self.rid,"wave")
        self.link.stationary=lambda:False
        out=self.session.handle(self.rid)
        self.assertEqual((out["phase"],out["stopped"]),("accepted",False))
        self.assertEqual([c for c in self.link.calls if c[0]=="preset"],[("preset",1002,False)])

    def test_panel_gesture_then_direction_reaches_velocity_during_playback(self):
        self.session.venue=True;decision(self.root,self.rid,"wave");self.session.handle(self.rid)
        self.link.player.player_state.value=2
        self.link.standing_confirmed=lambda:False
        rid="c"*32;case=decision(self.root,rid,"forward")
        def release():
            if self.link.n==3: atomic(case/"drive-end.json",dict(id=rid,reason="release"))
        self.link.on_spin=release
        out=self.session.handle(rid)
        self.assertEqual((out["phase"],out["stopped"],out["end"]),("released",False,"release"))
        self.assertLessEqual(self.link.n,4)
        speeds=[v[1:] for v in self.link.calls if v[0]=="velocity"]
        self.assertGreater(speeds[0][0],0)
        self.assertEqual(speeds[1:],[(0.,0.)])

    def test_panel_rejected_gesture_is_not_a_failed_link(self):
        self.session.venue=True;decision(self.root,self.rid,"wave")
        self.link.preset=Mock(return_value=ack(42))
        out=self.session.handle(self.rid)
        self.assertEqual((out["phase"],out["end"],out["stopped"]),("not_started","preset_rejected",False))
        self.link.preset.assert_called_once_with(PRESETS["wave"])

    def _free_right_with_final_yaw(self, final):
        import math
        self.session.venue=True
        self.link.preset_until=0
        self.link.odom=(*self.link.odom[:3],(0.,0.,0.,1.),*self.link.odom[4:])
        case=decision(self.root,self.rid,"right");data=load(case/"decision.json")
        atomic(case/"decision.json",{**data,"autonomous":True,"agent_prepare":True})
        atomic(case/"agent-arm.json",dict(request_id=self.rid,t=self.link.now))
        yaw=0.
        def next_frame():
            nonlocal yaw
            commands=[p[2] for p in self.link.calls if p[0]=="velocity"]
            if commands:
                yaw=(yaw-7.) if commands[-1]<0 else final
                h=math.radians(yaw)/2
                self.link.odom=(*self.link.odom[:3],(0.,0.,math.sin(h),math.cos(h)),*self.link.odom[4:])
            atomic(case/"drive-lease.json",dict(id=self.rid,seq=self.link.n+1,until=self.link.now+.65))
        self.link.on_spin=next_frame
        result=self.session.handle(self.rid)
        commands=[p[2] for p in self.link.calls if p[0]=="velocity"]
        self.assertIn(0.,commands)
        self.assertTrue(all(w==0 for w in commands[commands.index(0.):]))
        self.assertTrue(result["stopped"]);self.assertAlmostEqual(result["yaw_deg"],final)
        return result["phase"],result["end"]

    def test_free_right_checks_settled_angle_not_peak_or_neutral_ack(self):
        self.assertEqual(self._free_right_with_final_yaw(-81.),("stopped","turn_target_missed"))

    def test_free_right_confirms_measured_quarter_turn(self):
        self.assertEqual(self._free_right_with_final_yaw(-91.),("completed","turn_target_reached"))

    def test_panel_ordinary_release_does_not_wait_for_native_stand(self):
        self.session.venue=True
        case=decision(self.root,self.rid,"backward")
        self.link.standing_confirmed=lambda:False
        def release():
            if self.link.n==3:atomic(case/"drive-end.json",dict(id=self.rid,reason="release"))
        self.link.on_spin=release
        out=self.session.handle(self.rid)
        self.assertEqual((out["phase"],out["stopped"],out["end"]),("released",False,"release"))
        self.assertEqual(self.link.n,3)
        self.assertEqual(self.link.calls[-1],("velocity",0.,0.))

    def test_release_waits_for_late_stand_and_never_resends_velocity(self):
        case=decision(self.root,self.rid,"backward")
        self.link.standing_confirmed=lambda:self.link.n>=82
        def lift():
            if self.link.n==3:atomic(case/"drive-end.json",dict(id=self.rid,reason="release"))
        self.link.on_spin=lift
        self.assertEqual(self.session.handle(self.rid)["phase"],"completed")
        self.assertGreaterEqual(self.link.n,87)
        vs=[v[1:] for v in self.link.calls if v[0]=="velocity"]
        self.assertEqual(vs[vs.index((0.,0.)):],[(0.,0.)])

    def test_frozen_odometry_after_release_is_not_stopped(self):
        case=decision(self.root,self.rid,"backward")
        def lift():
            if self.link.n==3:atomic(case/"drive-end.json",dict(id=self.rid,reason="release"))
            if self.link.n==7:self.last_odom=self.link.odom
            if self.link.n>=7:self.link.odom=self.last_odom
        self.link.on_spin=lift
        with self.assertRaisesRegex(RuntimeError,"未确认真机停稳"):self.session.handle(self.rid)
        self.assertEqual(load(case/"guard-rejection.json")["gate"],"drive_settle")

    def test_stop_cancels_a_playing_gesture_only_once(self):
        case=decision(self.root,self.rid,"wave")
        def stop():
            self.link.player.player_state.value=2 if self.link.n<=2 else 0
            if self.link.n==2:(case/"stop").touch()
            if self.link.n==3:
                self.link.player.player_state.value=3; self.link.player.motion="0"
        self.link.on_spin=stop
        self.assertEqual(self.session.handle(self.rid)["phase"],"stopped")
        self.assertEqual([c for c in self.link.calls if c[0]=="preset"],[("preset",1002,False),("preset",1002,True)])

    def test_rc_can_be_listed_at_start_but_only_one_nonzero_until_ack(self):
        decision(self.root,self.rid,"forward");self.link.mc[1].input_source.name="rc"
        with self.assertRaisesRegex(RuntimeError,"未收到本场"):self.session.handle(self.rid)
        self.assertEqual([v for v in self.link.calls if v[0]=="velocity"],[("velocity",.2,0.)])
    def test_new_owner_ack_then_handset_takeover_no_zero_or_rearm(self):
        decision(self.root,self.rid,"left");self.link.mc[1].input_source.name="rc"
        def switch():
            if self.link.n==2:self.link.mc[1].input_source.name="test"
            if self.link.n==3:
                self.link.mc[1].input_source.name="rc";self.link.rc.epoch+=1;self.link.rc.handset_generation+=1
        self.link.on_spin=switch
        out=self.session.handle(self.rid)
        self.assertEqual((out["phase"],out["end"],out["stopped"]),("yielded","handset_takeover",False))
        self.assertEqual([v for v in self.link.calls if v[0]=="velocity"],[("velocity",0.,.25)]*2)
    def test_release_before_ack_never_sends_second_nonzero(self):
        case=decision(self.root,self.rid,"forward");self.link.mc[1].input_source.name="rc"
        def release_then_ack():
            if self.link.n==1:atomic(case/"drive-end.json",dict(id=self.rid,reason="release"))
            if self.link.n==2:self.link.mc[1].input_source.name="test"
        self.link.on_spin=release_then_ack;self.session.handle(self.rid)
        self.assertEqual([v for v in self.link.calls if v[0]=="velocity"],[("velocity",.2,0.),("velocity",0.,0.)])
    def test_preset_never_uses_rc_standby_as_authority(self):
        decision(self.root,self.rid,"wave");self.link.mc[1].input_source.name="rc"
        with self.assertRaisesRegex(RuntimeError,"控制源"):self.session.handle(self.rid)
        self.assertEqual(self.link.calls,[])

    def test_handset_during_brain_readout_does_not_register_or_replay(self):
        # The old press is queued, both snapshots now say ready and RC has re-centered.
        reg=self.root/"bridge_registration.json";atomic(reg,{**load(reg),"environment":"production"})
        case=decision(self.root,self.rid,"right")
        self.link.rc.handset_generation=1
        atomic(self.root/"next.json",dict(session=self.sid,request_id=self.rid))
        def end_worker():
            if (case/"done.json").exists(): self.session.running=False
        self.link.on_spin=end_worker
        self.session.run()
        self.assertEqual(load(case/"done.json")["phase"],"yielded")
        self.assertFalse((self.root/"failure.json").exists());self.assertEqual(self.link.calls,[])
        # A genuinely new press carrying the current generation can succeed on the same worker.
        new="d"*32;case=decision(self.root,new,"forward")
        atomic(case/"decision.json",{**load(case/"decision.json"),"handset_generation":1})
        self.session.running=True
        self.link.on_spin=lambda:atomic(case/"drive-end.json",dict(id=new,reason="release")) if self.link.vx else None
        self.assertIn(self.session.handle(new)["phase"],("completed","stopped"))
        self.assertTrue(any(v[0]=="velocity" and v[1]>0 for v in self.link.calls))

    def test_handset_during_commissioning_preset_never_cancels_other_player(self):
        decision(self.root,self.rid,"wave")
        def switch():
            self.link.rc.handset_generation+=1;self.link.rc.epoch+=1
        self.link.on_spin=switch
        out=self.session.handle(self.rid)
        self.assertEqual((out["phase"],out["stopped"]),("yielded",False))
        self.assertEqual([c for c in self.link.calls if c[0]=="preset"],[("preset",1002,False)])


class HandoffEvidence(unittest.TestCase):
    def setUp(self):
        self.now=100.;self.f=PhysicalFeedback("test");self.f.unique=self.f.profile_ok=True
        self.patch=patch("time.monotonic",lambda:self.now);self.patch.start();self.addCleanup(self.patch.stop)
    def head(self):
        ns=round(self.now*1e9);return NS(stamp=NS(sec=ns//10**9,nanosec=ns%10**9))
    def frame(self, *,name="rc",priority=None,timeout=1000,mode="STAND_DEFAULT",body=1,speed=0.,fsm=4):
        if priority is None: priority=80 if name=="rc" else 40
        m=NS(header=self.head(),input_source=NS(name=name,priority=priority,timeout=timeout),
             motion_status=NS(player_state=NS(value=0)),body_status=NS(value=body),fsm_state=NS(current_state=fsm),
             action_info=NS(action_desc=mode,status=NS(value=100)))
        self.f._mc(m)
        h=self.head();h.frame_id="leg_odom"
        self.f._odom(NS(header=h,child_frame_id="lidar_imu_chest_front",pose=NS(pose=NS(orientation=NS(x=0.,y=0.,z=0.,w=1.),position=NS(x=0.,y=0.))),
                        twist=NS(twist=NS(linear=NS(x=speed,y=0.),angular=NS(z=0.)))))
    def vel(self,v=0.,name="rc"):
        return NS(source=name,header=self.head(),forward_velocity=v,lateral_velocity=0.,angular_velocity=0.)
    def quiet(self,n=17,**fields):
        for _ in range(n):
            self.now+=.09;self.frame(**fields);self.f.rc.receive(self.vel())
    def test_sticky_rc_only_unlocks_standby_not_ownership_or_presets(self):
        self.frame();self.assertIn("手柄",self.f.ready_reason(idle=True))
        self.quiet(5);self.assertIn("回中",self.f.ready_reason(idle=True))
        self.quiet();self.assertIsNone(self.f.ready_reason(idle=True))
        self.assertFalse(self.f.owns());self.assertFalse(self.f.can_brake())
        for gate in ("drive","preset"):self.assertIsNotNone(self.f.ready_reason(gate=gate))
        self.now+=.01;self.frame(name="test");self.assertIsNone(self.f.ready_reason(gate="preset"))
    def test_zeroes_must_be_fresh_ordered_contiguous_and_cover_real_timeout(self):
        self.quiet(timeout=2600);self.assertIn("回中",self.f.ready_reason(idle=True))
        self.quiet(timeout=2600);self.assertIsNone(self.f.ready_reason(idle=True))
        mark=self.f.rc.epoch;dup=self.vel();self.f.rc.receive(dup);self.assertGreater(self.f.rc.epoch,mark)
        self.assertIsNotNone(self.f.ready_reason(idle=True))
        self.quiet();self.now+=.41;self.frame();self.assertIn("新鲜",self.f.ready_reason(idle=True))
        self.f.rc.receive(self.vel());self.assertIn("回中",self.f.ready_reason(idle=True))
        self.now+=.05;self.frame();self.f.rc.receive(self.vel(float("nan")))
        self.assertIn("手柄",self.f.ready_reason(idle=True))
    def test_single_still_frame_or_duplicate_odom_cannot_make_ready(self):
        self.quiet();self.now+=.02;self.frame(speed=.08)
        self.now+=.02;self.frame();self.assertIn("持续站稳",self.f.ready_reason(idle=True))
        self.quiet();self.assertIsNone(self.f.ready_reason(idle=True))
        self.f.odom=(self.now-1,0.,0.,0.);self.assertIn("新鲜",self.f.ready_reason(idle=True))
    def test_wrong_clock_or_non_rc_packets_cannot_establish_neutral(self):
        self.frame();self.f.rc.receive(self.vel(name="not_rc"));self.assertIsNone(self.f.rc.last)
        self.quiet();self.f.rc.last=(self.now,self.f.rc.last[1]-3_000_000_000)
        self.assertIn("新鲜",self.f.ready_reason(idle=True))
    def test_nonzero_and_takeover_latched_even_if_another_zero_arrives(self):
        self.quiet();self.now+=.01;self.frame(name="test");self.assertTrue(self.f.can_brake())
        old=self.f.rc.epoch;self.now+=.02;self.f.rc.receive(self.vel(.01));self.now+=.02;self.f.rc.receive(self.vel())
        self.assertGreater(self.f.rc.epoch,old);self.assertFalse(self.f.can_brake())
        self.quiet(name="test");old=self.f.rc.epoch;self.now+=.02;self.frame(name="rc")
        self.assertGreater(self.f.rc.epoch,old);self.assertFalse(self.f.can_brake())
    def test_pose_stationarity_other_sources_and_physical_priority_still_gate(self):
        self.quiet()
        for fields in (dict(name="app_proxy"),dict(body=0),dict(mode="DAMPING_DEFAULT"),dict(speed=.08),dict(priority=39),dict(timeout=0)):
            self.now+=.02;self.frame(**fields);self.assertIsNotNone(self.f.ready_reason(idle=True),fields)
        self.quiet(name="rc");self.now+=.01;self.frame(name="test",mode="LOCOMOTION_DEFAULT",fsm=5)
        self.assertIsNone(self.f.ready_reason(gate="drive"))
        self.assertIsNotNone(self.f.ready_reason(idle=True,gate="standby"))
        self.now+=.01;self.frame(name="rc",mode="LOCOMOTION_DEFAULT")
        self.assertIsNotNone(self.f.ready_reason(gate="drive"))

    def test_wave_chest_heading_is_not_a_playback_veto_or_standstill_proof(self):
        self.quiet()
        self.f.mc[1].motion_status.player_state.value=2
        # Field wave: PLAYING, standing FSM 4, planar speed .001737 m/s, raw yaw 0.
        # Derived heading was not logged on the old receiver. Test both possibilities.
        for derived in (.08,None):
            self.f.odom=(self.now,.001737,0.,*self.f.odom[3:5],derived)
            self.assertIsNone(self.f.ready_reason(gate="preset_playback"))
            self.assertFalse(self.f.stationary())
            self.assertIsNotNone(self.f.ready_reason(idle=True))
        for speed,yaw in ((.08,0.),(.001737,.08)):
            self.f.odom=(self.now,speed,yaw,*self.f.odom[3:5],0.)
            self.assertIsNotNone(self.f.ready_reason(gate="preset_playback"))

    def test_passive_preset_tail_is_not_authority_to_start_or_ignore_protection(self):
        self.quiet()
        self.now+=.01; self.frame(speed=.06)
        self.assertIsNone(self.f.ready_reason(gate="preset_settle"))
        self.assertFalse(self.f.stationary())
        self.assertIsNotNone(self.f.ready_reason(idle=True))
        self.assertIsNotNone(self.f.ready_reason(gate="preset_playback"))
        self.f.mc[1].motion_status.player_state.value=2
        self.assertIsNotNone(self.f.ready_reason(gate="preset_settle"))
        self.now+=.01; self.frame(fsm=6)
        self.assertIn("SAFE",self.f.ready_reason(gate="preset_settle"))
        self.now+=1.
        self.assertIsNotNone(self.f.ready_reason(gate="preset_settle"))

    def test_panel_input_accepts_player_not_stale_feedback_or_safe_mode(self):
        self.quiet(); self.f.mc[1].motion_status.player_state.value=2
        self.assertIsNone(self.f.ready_reason(gate="panel_input"))
        self.assertIsNotNone(self.f.ready_reason(idle=True))
        self.f.mc[1].motion_status.player_state.value=8
        self.assertIsNotNone(self.f.ready_reason(gate="panel_input"))
        self.now+=.01; self.frame(fsm=6)
        self.assertIn("SAFE",self.f.ready_reason(gate="panel_input"))
        self.now+=1.
        self.assertIsNotNone(self.f.ready_reason(gate="panel_input"))

    def test_unseen_selection_is_not_a_veto_but_a_known_priority_conflict_is(self):
        self.quiet(name="");self.assertIsNone(self.f.rc_priority)
        self.assertIsNone(self.f.ready_reason(idle=True))
        self.assertFalse(self.f.owns());self.assertIsNotNone(self.f.ready_reason(gate="drive"))
        self.quiet(priority=30);self.assertIn("优先级",self.f.ready_reason(idle=True))
        self.quiet(name="test");self.assertIn("优先级",self.f.ready_reason(idle=True))
        self.quiet();self.assertIsNone(self.f.ready_reason(idle=True))
        self.quiet(name="test",priority=90);self.assertIn("登记",self.f.ready_reason(idle=True))
        self.assertFalse(self.f.can_brake())
        seq=self.f.rc.handset_generation;self.now+=.01;self.f.rc.receive(self.vel(float("nan")))
        self.assertEqual(self.f.rc.handset_generation,seq)
    def test_our_observers_cannot_stand_in_for_robot_velocity_receivers(self):
        node=Mock();typ="aimdk_msgs/msg/McLocomotionVelocity"
        peers=[NS(topic_type=typ,node_name="malecns_x2_test"),NS(topic_type=typ,node_name="malecns_status_test")]
        node.get_subscriptions_info_by_topic.return_value=peers;self.assertEqual(external_velocity_readers(node),0)
        peers.append(NS(topic_type=typ,node_name="robot"));self.assertEqual(external_velocity_readers(node),1)
