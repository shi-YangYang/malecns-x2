"""Admission and stop races isolated from ROS. Body validation belongs to the official simulation."""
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
        app.proc=Mock(); app.proc.poll.return_value=None
        app.brain=Mock(); app.brain.graph_hash="test"
        app.decoder=Mock()
        self.rid="f"*32

    def test_mismatch_is_not_dispatched_and_retry_is_idempotent(self):
        self.app.brain.observe.return_value=([],[{"spikes":2}])
        self.app.decoder.classify.return_value=("left",{"window_votes":["left","left"]})
        self.assertTrue(self.app.submit("forward",self.rid))
        self.app.worker.join(3)
        self.assertEqual(self.app.snapshot()["current"]["phase"],"held")
        self.assertFalse((self.app.simroot/"next.json").exists())
        self.assertFalse(self.app.submit("forward",self.rid))
        with self.assertRaises(Unavailable): self.app.submit("left",self.rid)
        self.app.brain.observe.assert_called_once()

    def test_stop_during_inference_cannot_become_motion(self):
        entered=threading.Event(); again=threading.Event()
        def observe(cue,*,on_frame,cancelled):
            entered.set(); again.wait(3)
            if cancelled(): raise InterruptedError()
            raise AssertionError("stop did not arrive")
        self.app.brain.observe.side_effect=observe
        self.app.submit("forward",self.rid); self.assertTrue(entered.wait(3))
        self.assertEqual(self.app.stop(),self.rid); again.set(); self.app.worker.join(3)
        self.assertEqual(self.app.snapshot()["current"]["phase"],"cancelled")
        self.assertTrue(self.app.snapshot()["halted"])
        self.assertFalse((self.app.simroot/"next.json").exists())
        self.app.decoder.classify.assert_not_called()

    def test_stop_after_terminal_does_not_invent_an_active_motion(self):
        self.app.active=self.rid
        self.app.state["current"]={"id":self.rid,"phase":"completed"}
        self.assertIsNone(self.app.stop())
        self.assertEqual(self.app.state["current"]["phase"],"completed")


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
