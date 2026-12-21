"""Admission and stop races isolated from ROS. Body validation belongs to the official simulation."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from malecns_lab.exhibit.live import LiveExhibit, Unavailable


class InteractionGates(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        # No booted brain, background monitor or SDK in this test.
        with patch.object(threading.Thread,"start"):
            app=LiveExhibit("unused","unused","unused",Path(tmp.name)/"run", auto_start=False)
        self.app=app; self.addCleanup(app.journal.close)
        app.simroot=app.output/"test"; (app.simroot/"requests").mkdir(parents=True)
        app.state.update(brain="ready",sim="ready",session="test")
        app.arena_frame=Mock(return_value={"pose":{"forward_m":0,"left_m":0,"yaw_deg":0,"ttl_ms":500}})
        app.proc=Mock(); app.proc.poll.return_value=None
        app.brain=Mock(); app.brain.graph_hash="test"
        app.decoder=Mock()
        self.rid="f"*32; self.key="e"*32

    def test_energy_follows_actual_outcomes_and_never_rejects_a_button(self):
        app=self.app
        from malecns_lab.exhibit.dances import DANCES
        with app.cv:
            for cue, phase, expected in [("wave","not_started",70),("wave","accepted",67),
                                         (next(iter(DANCES)),"accepted",55),("forward","released",55)]:
                app.state["current"]={"phase":"sent","decoded":cue}
                app._finish(self.rid,phase,"fixture")
                self.assertEqual(app.energy.value,expected)
        for _ in range(5): app.energy.performance(dance=True)
        self.assertEqual(app.energy.value,0)
        with patch.object(app,"_interact"):
            self.assertTrue(app.submit_from_panel("test","wave",self.rid))
            app.worker.join(1)

    def test_area_receipt_is_not_a_fault_or_a_claim_of_physical_standstill(self):
        app=self.app;app.mode="real";app.environment="production"
        case=app.simroot/"requests"/self.rid;case.mkdir()
        for phase,key in (("cancelled","forward"),("not_started","wave")):
            app.state["current"]={"phase":"sent","decoded":key}
            (case/"done.json").write_text(json.dumps(dict(target="real",session="test",request_id=self.rid,
                phase=phase,end="arena_boundary",message="靠近活动区边界，未留足动作空间",stopped=False)))
            app._await_feedback(self.rid,case,app.simroot,key)
            self.assertEqual(app.state["current"]["phase"],phase)
            self.assertIs(app.state["current"]["result"]["stopped"],False)
            self.assertFalse(app.state["halted"])
        app.mode="simulation";app.state["current"]={"phase":"sent","decoded":"forward"}
        with app.cv:
            app._drive_result(self.rid,"forward",{"exit_code":0},
                              dict(request_id=self.rid,drive_end="arena_boundary",sent_motion=False,failure=None))
        self.assertEqual(app.state["current"]["phase"],"not_started")

    def test_mismatch_is_not_dispatched_and_retry_is_idempotent(self):
        self.app.brain.observe.return_value=([],[{"spikes":2}])
        self.app.decoder.classify.return_value=("left",{"window_votes":["left","left"]})
        self.assertTrue(self.app.submit("forward",self.rid,grip=self.key))
        self.assertTrue(self.app.renew_drive(self.rid,self.key,1))
        self.app.worker.join(3)
        self.assertEqual(self.app.snapshot()["current"]["phase"],"held")
        self.assertFalse((self.app.simroot/"next.json").exists())
        self.assertFalse(self.app.submit("forward",self.rid,grip=self.key))
        with self.assertRaises(Unavailable): self.app.submit("left",self.rid,grip=self.key)
        self.app.brain.observe.assert_called_once()

    def test_stop_during_inference_cannot_become_motion(self):
        entered=threading.Event(); again=threading.Event()
        def observe(cue,*,on_frame,cancelled):
            entered.set(); again.wait(3)
            if cancelled(): raise InterruptedError()
            raise AssertionError("stop did not arrive")
        self.app.brain.observe.side_effect=observe
        self.app.submit("forward",self.rid,grip=self.key); self.assertTrue(entered.wait(3))
        self.assertEqual(self.app.stop(),self.rid); again.set(); self.app.worker.join(3)
        self.assertEqual(self.app.snapshot()["current"]["phase"],"cancelled")
        self.assertTrue(self.app.snapshot()["halted"])
        self.assertFalse((self.app.simroot/"next.json").exists())
        self.app.decoder.classify.assert_not_called()

    def test_release_during_inference_does_not_latch_or_dispatch(self):
        entered, finish=threading.Event(),threading.Event()
        def observe(cue,*,on_frame,cancelled):
            entered.set(); finish.wait(2)
            if cancelled(): raise InterruptedError()
            raise AssertionError("release missed")
        self.app.brain.observe.side_effect=observe
        self.app.submit("backward",self.rid,grip=self.key)
        self.assertTrue(entered.wait(2))
        self.assertTrue(self.app.renew_drive(self.rid,self.key,1))
        self.assertFalse(self.app.release_drive(self.rid,"0"*32))
        self.assertTrue(self.app.release_drive(self.rid,self.key,"pointer_cancel"))
        self.assertFalse(self.app.renew_drive(self.rid,self.key,2))
        finish.set();self.app.worker.join(2)
        self.assertFalse((self.app.simroot/"next.json").exists())
        self.assertEqual(self.app.state["current"]["result"]["end"],"release")
        self.assertEqual(self.app.state["current"]["result"]["input_cause"],"pointer_cancel")
        self.assertFalse(self.app.state["halted"])

    def test_release_before_press_ack_never_authorises_motion(self):
        self.assertFalse(self.app.release_drive(self.rid,self.key))
        self.app.brain.observe.return_value=([],[])
        self.app.decoder.classify.return_value=("left",{"window_votes":["left","left"]})
        self.app.submit("left",self.rid,grip=self.key)
        self.app.worker.join(2)
        self.assertFalse((self.app.simroot/"next.json").exists())
        self.assertEqual(self.app.state["current"]["result"]["end"],"expired")
        self.assertFalse(self.app.renew_drive(self.rid,self.key,1))

    def test_stale_release_or_repeat_renewal_does_not_grant_time(self):
        with patch.object(threading.Thread,"start"):
            self.app.submit("right",self.rid,grip=self.key)
        self.assertFalse(self.app.renew_drive(self.rid,"9"*32,1))
        self.assertTrue(self.app.renew_drive(self.rid,self.key,1))
        old=self.app.grip.until
        self.assertFalse(self.app.renew_drive(self.rid,self.key,1))
        self.assertEqual(self.app.grip.until,old)
        self.assertFalse(self.app.release_drive("0"*32,self.key))
        self.app.grip.until=0
        self.assertFalse(self.app.renew_drive(self.rid,self.key,2))
        self.assertEqual(self.app.grip.ended,"expired")
        self.assertFalse(self.app.state["halted"])

    def test_legacy_click_does_not_move_and_grip_cannot_trigger_a_gesture(self):
        with self.assertRaises(ValueError):self.app.submit("forward", self.rid)
        with self.assertRaises(ValueError):self.app.submit("wave", self.rid, grip=self.key)

    def test_stop_after_terminal_does_not_invent_an_active_motion(self):
        self.app.active=self.rid
        self.app.state["current"]={"id":self.rid,"phase":"completed"}
        self.assertIsNone(self.app.stop())
        self.assertEqual(self.app.state["current"]["phase"],"completed")

    def test_heading_guard_revokes_press_and_only_a_confirmed_stop_reopens_control(self):
        from malecns_lab.exhibit.drive import HEADING_GUARD
        from malecns_lab.exhibit.live import atomic
        rid=self.rid
        with patch.object(threading.Thread,"start"):
            self.app.submit("backward",rid,grip=self.key)
            self.assertTrue(self.app.renew_drive(rid,self.key,1))
            case=self.app.case
            evidence=dict(symbols=["left","right"],window_votes=[["left","left"],["right","right"]])
            atomic(case/"feedback.json",dict(request_id=rid,t=1.,forward_m=-.67,yaw_deg=28.7,
                                           drive_end=HEADING_GUARD,trip_yaw_rad=.501))
            def brake(_):
                self.assertEqual(self.app.state["current"]["phase"],"stopping")
                self.assertFalse(self.app.renew_drive(rid,self.key,2))
                with self.assertRaises(Unavailable): self.app.submit("forward","b"*32,grip="c"*32)
                atomic(case/"base-feedback.json",dict(request_id=rid,sent_motion=True,final_stop=True,
                       drive_end=HEADING_GUARD,trip_yaw_rad=.501,failure=None,interrupted=None,
                       actions=[dict(skill="RETREAT",forward_m=-.69,lateral_m=-.16,yaw_rad=.56,stopped=True)]))
                atomic(case/"done.json",dict(request_id=rid,started=True,exit_code=0))
            with patch("malecns_lab.exhibit.live.observe_action",return_value=("backward",evidence,[])), \
                 patch("malecns_lab.exhibit.live.time.sleep",side_effect=brake):
                self.app.worker.run()
            self.assertEqual(self.app.state["current"]["phase"],"stopped")
            self.assertFalse(self.app.state["halted"] or (self.app.simroot/"shutdown").exists())
            self.assertTrue(self.app.submit("forward","b"*32,grip="c"*32))

    def test_expiry_while_taking_first_step_reports_stop_not_direction_success(self):
        # The simulated base can rock forwards a few cm while braking out of reverse.
        body=dict(request_id=self.rid,drive_end="expired",failure=None,final_stop=True,sent_motion=True,
                  actions=[dict(skill="RETREAT",forward_m=.032,lateral_m=.022,yaw_rad=-.047,stopped=True)])
        self.app.state["current"]=dict(id=self.rid,cue="backward",decoded="backward")
        with self.app.cv:
            self.app._drive_result(self.rid,"backward",dict(started=True,exit_code=0),body)
        self.assertEqual(self.app.state["current"]["phase"],"stopped")
        self.assertEqual(self.app.state["current"]["result"]["end"],"expired")

    def test_stalled_real_turn_revokes_only_its_grip_before_settle(self):
        from malecns_lab.exhibit.live import atomic, load
        from malecns_lab.exhibit.drive import Grip, TURN_STALLED
        import time
        app=self.app;app.mode="real";app.active=self.rid
        app.case=app.simroot/"requests"/self.rid;app.case.mkdir()
        app.grip=Grip(self.key,time.monotonic()+.7,1)
        app.state["current"]=dict(id=self.rid,cue="right",decoded="right",phase="sent")
        atomic(app.case/"feedback.json",dict(request_id=self.rid,t=1.,measured=False,drive_end=TURN_STALLED))
        def settle(_):
            self.assertEqual(app.state["current"]["phase"],"stopping");self.assertFalse(app.renew_drive(self.rid,self.key,2))
            self.assertEqual(load(app.case/"drive-end.json")["reason"],TURN_STALLED)
            atomic(app.case/"done.json",dict(request_id=self.rid,session="test",target="real",phase="stopped",
                                            stopped=True,end=TURN_STALLED,message="已停稳，未确认持续转向。"))
        with patch("malecns_lab.exhibit.live.time.sleep",settle):app._await_feedback(self.rid,app.case,app.simroot,"right")
        self.assertEqual(app.state["current"]["phase"],"stopped");self.assertFalse(app.state["halted"])

    def test_sim_stall_must_match_direction_and_confirm_braking(self):
        from malecns_lab.exhibit.drive import LINEAR_STALLED, TURN_STALLED
        from malecns_lab.exhibit.contract import BASE
        done=dict(started=True,exit_code=0)
        for key,end in (("right",TURN_STALLED),("backward",LINEAR_STALLED)):
            row=dict(skill=BASE[key]["skill"],forward_m=0.,lateral_m=0.,yaw_rad=0.,stopped=True)
            body=dict(request_id=self.rid,drive_end=end,failure=None,final_stop=True,sent_motion=True,actions=[row])
            with patch.object(self.app,"_finish") as finish:
                self.app._drive_result(self.rid,key,done,body)
                self.assertEqual(finish.call_args.args[1],"stopped")
            for bad in (dict(final_stop=False),dict(sent_motion=False),
                        dict(drive_end=LINEAR_STALLED if key=="right" else TURN_STALLED)):
                with self.assertRaises(RuntimeError):self.app._drive_result(self.rid,key,done,{**body,**bad})

    def test_confirmed_sim_gait_refusal_is_not_a_connection_failure(self):
        row=dict(skill="TURN_LEFT",forward_m=0.,lateral_m=0.,yaw_rad=0.,stopped=True)
        body=dict(request_id=self.rid,drive_end="gait_transition_rejected",failure=None,
                  final_stop=True,sent_motion=True,actions=[row])
        done=dict(started=True,exit_code=0)
        with patch.object(self.app,"_finish") as finish:
            self.app._drive_result(self.rid,"left",done,body)
            self.assertEqual(finish.call_args.args[1],"stopped")
        for bad in (dict(final_stop=False),dict(failure="ownership_lost"),dict(request_id="stale"),
                    dict(sent_motion=False),dict(actions=[{**row,"stopped":False}])):
            with self.subTest(bad=bad),self.assertRaises(RuntimeError):
                self.app._drive_result(self.rid,"left",done,{**body,**bad})

    def test_invalid_guard_is_never_a_recoverable_receipt(self):
        from malecns_lab.exhibit.drive import HEADING_GUARD
        body=dict(request_id=self.rid,drive_end=HEADING_GUARD,failure=None,final_stop=True,sent_motion=True,
                  trip_yaw_rad=-.52,actions=[dict(skill="RETREAT",forward_m=-.7,lateral_m=0.,yaw_rad=-.55,stopped=True)])
        done=dict(started=True,exit_code=0)
        for change in (dict(final_stop=False),dict(failure="MC unavailable"),dict(request_id="0"*32),
                       dict(trip_yaw_rad=-.49),dict(trip_yaw_rad=float("nan")),dict(sent_motion=False)):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                self.app._drive_result(self.rid,"backward",done,{**body,**change})



class BaseFeedback(unittest.TestCase):
    def test_reverse_requires_signed_body_travel(self):
        from scripts.sim_base import measured_motion
        self.assertTrue(measured_motion("RETREAT", -.18, .02, .03))
        for dx,dy,yaw in [(+.18,0.,0.),(-.06,0.,0.),(-.18,.2,0.),(-.18,0.,2.9)]:
            with self.subTest(dx=dx,dy=dy,yaw=yaw):
                self.assertFalse(measured_motion("RETREAT", dx, dy, yaw))
        self.assertFalse(measured_motion("ADVANCE", -.18, .02, .03))


class CatalogAdmission(unittest.TestCase):
    def test_only_catalogued_stable_same_session_fresh_words_can_enter(self):
        import json
        import time
        from malecns_lab.exhibit.codec import symbols_for
        from malecns_lab.exhibit.contract import intent_for, read_decision
        sid, rid, k = "a"*32, "b"*32, "preset_1003_1"
        symbols = list(symbols_for(k))
        with tempfile.TemporaryDirectory() as tmp:
            session=Path(tmp)/("live-"+sid)
            case=session/"requests"/rid;case.mkdir(parents=True)
            (session/"bridge_registration.json").write_text(json.dumps(dict(
                session_id=sid, mode="interactive", simulation_only=True, graph_sha256="g")))
            decision=dict(schema="malecns.live-decision.v2", session=sid, request_id=rid,
                          graph_sha256="g", created_mono=time.monotonic(), decoded=k,
                          intent=intent_for(k), symbols=symbols, window_votes=[[s,s] for s in symbols])
            def check(**change):
                (case/"decision.json").write_text(json.dumps({**decision, **change}))
                return read_decision(session,rid)[0]["intent"]
            self.assertEqual(check(),["preset",1003,1])
            for change in (dict(intent=["preset",1003,2]), dict(window_votes=[["left","left"]]),
                           dict(decoded="2001"),dict(created_mono=time.monotonic()-6),dict(session="x")):
                with self.subTest(change=change), self.assertRaises(ValueError): check(**change)
            idle=dict(decoded="idle",intent=["hold",0],symbols=["idle"],window_votes=[["idle","idle"]])
            with self.assertRaises(ValueError): check(**idle,idle_relative_norms=[[.1,.1]])
            self.assertEqual(check(**idle,idle_relative_norms=[[.01,.02]]),["hold",0])

    def test_ack_without_measured_body_is_not_completion(self):
        import json
        from malecns_lab.exhibit.contract import PRESETS
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp)
            p=PRESETS["wave"];rid="b"*32
            (case/"preset-feedback.json").write_text(json.dumps(dict(request_id=rid,key="wave",motion=1002,
                area=2, asset_sha256=p["sha256"], failure=None, ack=dict(code=0,state=400), settled=False,outcome=None)))
            with self.assertRaisesRegex(RuntimeError,"未获得归稳"):
                LiveExhibit._preset_result(Mock(),rid,case,"wave",{"exit_code":0})
