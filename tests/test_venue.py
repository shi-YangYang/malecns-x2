"""Venue profile, browser/worker handoff and physical network selection. No DDS or hardware."""
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from scripts.start_exhibit import arguments
from malecns_lab.exhibit.contract import MENU, PRESETS, intent_for, read_robot_decision
from malecns_lab.exhibit.live import LiveExhibit, Unavailable, atomic, load
from malecns_lab.exhibit.venue import wired_profile


class Profiles(unittest.TestCase):
    def test_targets_do_not_mix(self):
        for argv,expected in (([],("development","dev")),(["--mode","real"],("commissioning","real")),
                              (["--environment","production"],("production","real"))):
            a=arguments(argv);self.assertEqual((a.environment,a.mode),expected)
        for argv in (["--mode","dev","--environment","production"],["--environment","production","--output","/tmp/log"]):
            with self.assertRaises(SystemExit),redirect_stderr(StringIO()): arguments(argv)

    def test_wired_route_not_ssid_or_host_reachability(self):
        site=dict(interface="enp3s0",local_ip="192.0.2.2",robot_ip="192.0.2.41")
        r=dict(dst=site["robot_ip"],dev=site["interface"],prefsrc=site["local_ip"])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);dev=root/site["interface"];(dev/"device").mkdir(parents=True)
            (dev/"carrier").write_text("1");(dev/"type").write_text("1")
            xml=ET.fromstring(wired_profile(site,[r],root))
            self.assertEqual([v.text for v in xml.findall(".//{*}interfaceWhiteList/{*}address")],[site["local_ip"]])
            self.assertEqual(xml.findtext(".//{*}useBuiltinTransports"),"false")
            self.assertEqual(xml.findtext(".//{*}initialPeersList//{*}address"),site["robot_ip"])
            for changes in (dict(dev="wlan0"),dict(prefsrc="192.0.2.3"),dict(gateway="192.0.2.1"),dict(dst="192.0.2.42")):
                with self.assertRaises(ValueError): wired_profile(site,[{**r,**changes}],root)
            (dev/"wireless").mkdir()
            with self.assertRaises(ValueError): wired_profile(site,[r],root)
            (dev/"wireless").rmdir();(dev/"carrier").write_text("0")
            with self.assertRaises(ValueError): wired_profile(site,[r],root)


class VenueHandoff(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        p=patch.object(threading.Thread,"start");p.start();self.addCleanup(p.stop)
        p=patch("subprocess.Popen");self.spawn=p.start();self.addCleanup(p.stop)
        a=self.app=LiveExhibit("ref","prefix","real_x2.py",Path(td.name)/"run",mode="real",environment="production")
        self.addCleanup(a.journal.close);self.assertFalse(a.auto_start);self.spawn.assert_not_called()
        a.brain=Mock(graph_hash="graph");a.decoder=Mock();a.state["brain"]="ready";a.start_target()
        self.addCleanup(a.stream.close);self.spawn.return_value.poll.return_value=None
        self.link=a.simroot/"link.json"
        self.update(11)
        with a.cv: a._refresh_robot_status()

    def update(self,gen):
        atomic(self.link,dict(mode="real",session=self.app.state["session"],t=time.monotonic(),
                              ready=True,presets_ready=True,manual_open_walk=True,handset_generation=gen,center_frame=["boot","writer","f"*32],
                              arena=dict(forward_m=0,left_m=0,yaw_deg=0,until=time.monotonic()+.9)))

    def press(self):
        a=self.app
        self.rid="a"*32;self.key="c"*32
        a.submit("forward",self.rid,grip=self.key);self.assertTrue(a.renew_drive(self.rid,self.key,1))
        self.assertEqual(a.press_generation,11)

    def test_only_same_live_grip_can_nominate_and_takeover_discards_it(self):
        self.press();a=self.app;sid=a.state["session"];rid,key="b"*32,"d"*32
        with self.assertRaises(Unavailable):
            a.submit_from_panel(sid,"right",rid,grip=key,previous=dict(id=self.rid,grip=key))
        self.assertIsNone(a.grip.ended)
        previous=dict(id=self.rid,grip=self.key)
        a.release_drive(self.rid,self.key,"key_up")
        with self.assertRaises(ValueError):a.submit_from_panel(sid,"wave",rid,grip=key,previous=previous)
        self.assertTrue(a.submit_from_panel(sid,"right",rid,grip=key,previous=previous))
        self.assertFalse((a.case/"next-grip.json").exists())
        self.assertTrue(a.renew_drive(rid,key,1))
        self.assertEqual(load(a.case/"next-grip.json")["next"],rid)
        self.update(12)
        with a.cv:a._refresh_robot_status()
        self.assertIsNone(a.change);self.assertFalse((a.case/"next-grip.json").exists())
        self.update(11);self.assertFalse(a.renew_drive(rid,key,2))
        self.assertFalse((a.simroot/"requests"/rid).exists())

    def test_three_fast_directions_never_issue_an_unheld_middle_key(self):
        self.press();a=self.app;sid=a.state["session"];b,g,c,k="b"*32,"d"*32,"e"*32,"f"*32
        a.submit_from_panel(sid,"right",b,grip=g,previous=dict(id=self.rid,grip=self.key))
        a.release_drive(b,g,"key_up")   # before the first positive lease
        self.assertTrue(a.submit_from_panel(sid,"left",c,grip=k,previous=dict(id=b,grip=g)))
        self.assertFalse(a.renew_drive(b,g,1))
        self.assertTrue(a.renew_drive(c,k,1))
        self.assertEqual(load(a.case/"next-grip.json")["next"],c)
        self.assertFalse((a.simroot/"requests"/b).exists())

    def test_released_chord_with_issued_ticket_cannot_start_or_retarget_old_ticket(self):
        self.press();a=self.app;sid=a.state["session"]
        b,g,c,k="b"*32,"d"*32,"e"*32,"f"*32
        a.submit_from_panel(sid,"forward_left",b,grip=g,previous=dict(id=self.rid,grip=self.key))
        self.assertTrue(a.renew_drive(b,g,1))
        a.release_drive(b,g,"direction_change")
        a.submit_from_panel(sid,"left",c,grip=k,previous=dict(id=b,grip=g))
        self.assertFalse(a.renew_drive(b,g,2))
        self.assertTrue(a.renew_drive(c,k,1))
        self.assertEqual(a.issued_change,b)
        self.assertFalse((a.case/"next-grip.json").exists())
        a.active=None
        self.assertTrue(a.renew_drive(c,k,2))
        self.assertEqual((a.active,a.state["current"]["cue"]),(c,"left"))
        self.assertFalse((a.simroot/"requests"/b).exists())

    def test_media_in_flight_only_serializes_its_own_transport(self):
        a=self.app; sid=a.state["session"]
        def on_face(*_,**kw):
            self.assertTrue(a.submit_from_panel(sid,"wave","f"*32))
            with self.assertRaises(Unavailable):a.expression("wink",sid)
            return True
        with patch.object(a.media,"request",side_effect=on_face):
            self.assertEqual(a.expression("wink",sid)["status"],"accepted")
        with patch.object(a.media,"request",return_value=True):
            self.assertEqual(a.expression("starry",sid)["status"],"accepted")

    def test_held_drive_accepts_face_but_no_delayed_body_command(self):
        self.press();a=self.app;sid=a.state["session"]
        with patch.object(a.media,"request",return_value=True):
            self.assertEqual(a.expression("wink",sid)["status"],"accepted")
            with self.assertRaises(Unavailable):a.submit_from_panel(sid,"wave","f"*32)
            a.release_drive(self.rid,self.key,"pointer_up")
            self.assertEqual(a.expression("starry",sid)["status"],"accepted")
        self.assertNotIn("f"*32,a.seen)
        self.assertIsNone(a.change)

    def test_new_preset_after_acceptance_does_not_wait_for_playback(self):
        a=self.app;sid=a.state["session"]
        first,second="f"*32,"e"*32
        self.assertTrue(a.submit_from_panel(sid,"wave",first))
        with a.cv:
            a._finish(first,"accepted","接单",end="preset_accepted",stopped=False)
            a.active=a.case=None
        with patch.object(a.cv,"wait_for",side_effect=AssertionError("waiting for completion")):
            self.assertTrue(a.submit_from_panel(sid,"wave",second))
            self.assertFalse(a.submit_from_panel(sid,"wave",second))
        self.assertEqual([x["request_id"] for x in a.history if x["kind"]=="stimulus"],[first,second])

    def test_tap_during_preset_dispatch_uses_receipt_not_player_idle(self):
        a=self.app;sid=a.state["session"];first,second="1"*32,"2"*32
        self.assertTrue(a.submit_from_panel(sid,"wave",first))
        def acknowledge(released,timeout):
            self.assertFalse(released())
            a._finish(first,"accepted","接单",end="preset_accepted",stopped=False)
            a.active=a.case=None
            # The wire already carries the receipt's frame, but the monitor
            # still displays the preceding busy frame. Playback has not ended.
            a.state.update(sim="waiting",real_presets_ready=False)
            atomic(self.link,dict(load(self.link),free_body_idle=False,t=time.monotonic()))
            return released()
        with patch.object(a.cv,"wait_for",side_effect=acknowledge) as slot:
            self.assertFalse(a.submit_from_panel(sid,"wave",first))
            self.assertTrue(a.submit_from_panel(sid,"preset_1003_2",second))
            self.assertFalse(a.submit_from_panel(sid,"preset_1003_2",second))
        self.assertEqual(slot.call_count,1)
        self.assertEqual(a.active,second)
        self.assertEqual([x["request_id"] for x in a.history if x["kind"]=="stimulus"],[first,second])

    def test_tap_during_preset_exchange_does_not_cross_takeover_or_replay(self):
        a=self.app;sid=a.state["session"];first,second="1"*32,"2"*32
        a.submit_from_panel(sid,"wave",first)
        with patch.object(a.cv,"wait_for",return_value=False), self.assertRaises(Unavailable):
            a.submit_from_panel(sid,"wave",second)
        self.assertEqual(a.active,first)
        def takeover(released,timeout):
            a.active=a.case=None
            self.update(12)
            return released()
        with patch.object(a.cv,"wait_for",side_effect=takeover), self.assertRaises(Unavailable):
            a.submit_from_panel(sid,"wave","3"*32)
        self.assertEqual(a.seen,{first:"wave"})
        self.assertFalse((a.simroot/"next.json").exists())

    def test_pressed_during_preset_dispatch_needs_own_renewal(self):
        a=self.app;sid=a.state["session"];first="1"*32
        a.submit_from_panel(sid,"wave",first)
        def accept(*_):
            a._finish(first,"accepted","运控已接受本次动作。",stopped=False,end="preset_accepted")
            a.active=a.case=None
        with patch.object(a.cv,"wait_for",side_effect=accept):
            self.assertTrue(a.submit_from_panel(sid,"forward","3"*32,grip="4"*32))
        self.assertEqual(a.grip.seq,0)
        a.release_drive("3"*32,"4"*32,"pointer_up")
        self.assertFalse(a.renew_drive("3"*32,"4"*32,1))
        self.assertFalse((a.simroot/"next.json").exists())

    def test_release_receipt_never_claims_physical_standstill(self):
        self.press();a=self.app;a.release_drive(self.rid,self.key,"pointer_up")
        receipt=dict(request_id=self.rid,session=a.state["session"],target="real",phase="released",
                     end="release",stopped=False,message="方向输入已结束。")
        for bad in (dict(stopped=True),dict(end="wrong"),dict(phase="accepted")):
            atomic(a.case/"done.json",{**receipt,**bad})
            with self.assertRaises(RuntimeError):a._await_feedback(self.rid,a.case,a.simroot,"forward")
        atomic(a.case/"done.json",receipt);a._await_feedback(self.rid,a.case,a.simroot,"forward")
        self.assertFalse(a.state["current"]["result"]["stopped"])

    def test_cancelled_pointer_or_released_successor_never_starts_a_round(self):
        self.press();a=self.app;sid=a.state["session"]
        p=dict(id=self.rid,grip=self.key);rid,key="b"*32,"d"*32
        a.release_drive(self.rid,self.key,"pointer_up")
        a.submit_from_panel(sid,"left",rid,grip=key,previous=p)
        self.assertTrue(a.release_drive(rid,key,"pointer_up"))
        self.assertFalse(a.renew_drive(rid,key,2))
        self.assertFalse((a.simroot/"requests"/rid).exists())
        a.state["current"]["input_cause"]="pointer_cancel"
        with self.assertRaises(Unavailable):a.submit_from_panel(sid,"right","e"*32,grip=key,previous=p)

    def test_press_during_decoding_followed_by_fast_takeover(self):
        self.press();a=self.app
        def observe(*args,**kw):
            self.update(12)
            return "forward",dict(symbols=["forward"],window_votes=[["forward","forward"]]),[]
        with patch("malecns_lab.exhibit.live.observe_action",observe):
            a._interact(self.rid,"forward",a.case,a.simroot)
        self.assertFalse((a.simroot/"next.json").exists())
        self.assertFalse((a.simroot/"shutdown").exists())
        self.assertEqual(a.snapshot()["current"]["phase"],"yielded")
        self.assertFalse(a.renew_drive(self.rid,self.key,2))

    def test_stale_grip_and_yield_receipt_do_not_mark_chassis_stopped(self):
        self.press();a=self.app;case=a.case;self.update(12)
        self.assertFalse(a.renew_drive(self.rid,self.key,2))
        receipt=dict(request_id=self.rid,session=a.state["session"],target="real",phase="yielded",
                     end="handset_takeover",stopped=False,handset_generation=12,message="手柄已接管")
        for bad in (dict(session="wrong"),dict(handset_generation=11),dict(stopped=True),dict(end="release")):
            atomic(case/"done.json",{**receipt,**bad})
            with self.assertRaises(RuntimeError):a._await_feedback(self.rid,case,a.simroot,"forward")
        atomic(case/"done.json",receipt);a._await_feedback(self.rid,case,a.simroot,"forward")
        self.assertFalse(a.snapshot()["current"]["result"]["stopped"])
        self.assertFalse(a.state["halted"]);self.assertFalse((a.simroot/"shutdown").exists())

    def test_shared_catalog_requires_live_preset_capability_and_same_session(self):
        a=self.app;self.assertTrue(a._robot_status()[2])
        self.assertEqual(a.snapshot()["catalog"],MENU)
        self.assertEqual(len(PRESETS),29)
        rid="a"*32
        with self.assertRaises(Unavailable):a.submit_from_panel("old","wave",rid)
        for capability in (False,None):
            atomic(self.link,{**load(self.link),"presets_ready":capability})
            with self.assertRaises(Unavailable):a.submit("wave",rid)
        with self.assertRaises(Unavailable):a.submit("idle",rid)
        case=a.simroot/"requests"/rid;case.mkdir()
        d=dict(decoded="idle",handset_generation=11,intent=intent_for("idle"))
        atomic(case/"decision.json",d)
        with self.assertRaisesRegex(ValueError,"目录"):read_robot_decision(a.simroot,rid)
        atomic(case/"decision.json",dict(decoded="forward"))
        with self.assertRaisesRegex(ValueError,"手柄状态"):read_robot_decision(a.simroot,rid)

    def test_all_tabs_share_backoff_and_connect_does_not_resume_or_dispatch(self):
        a=self.app
        self.assertEqual(a.ensure_target()["session"],a.state["session"])
        self.assertEqual(self.spawn.call_count,1)
        a.proc=None;a.state.update(sim="off",halted=True)
        now=100.
        with patch("time.monotonic",side_effect=lambda:now), patch.object(a,"start_target",side_effect=OSError("offline")) as launch:
            for delay in (5,10,20,30,30):
                self.assertEqual(a.ensure_target()["retry_after_ms"],delay*1000)
                n=launch.call_count
                for _ in range(3): a.ensure_target()
                self.assertEqual(launch.call_count,n)
                now+=delay
        self.assertEqual(launch.call_count,5)
        self.assertTrue(a.state["halted"]);self.assertIsNone(a.active)
        self.assertFalse((a.simroot/"next.json").exists())

    def test_pc2_powered_on_late_does_not_lose_the_unused_startup_profile(self):
        a=self.app
        a.pc2_client=Path("site.json")
        a.walk_stamp=None  # First wireless report, not the wired fixture's stamp.
        a.state.update(sim="waiting",arena_tracking="uncalibrated")
        ready=dict(load(self.link),pc2_session="1"*32,manual_open_walk=True,owner_observed=True,
                   arena=None,needs_center=True)
        def refresh(**changes):
            atomic(self.link,dict(ready,t=time.monotonic(),**changes))
            a._refresh_robot_status()
        with a.cv:
            refresh()
            stamp=a.walk_stamp
            self.assertIsNotNone(stamp)
            refresh(ready=False,owner_observed=False,handset_generation=0,manual_open_walk=False)
            self.assertEqual(a.state["sim"],"waiting")
            self.assertFalse(a._available())
            self.link.unlink()
            a._refresh_robot_status()
            refresh()
            self.assertEqual((a.state["sim"],a.state["walking_mode"],a.state["walking_revision"]),
                             ("ready","open",0))
            self.assertEqual(a.walk_stamp,stamp)
            self.assertIsNone(a.active)
            self.assertFalse((a.simroot/"next.json").exists())
            with self.assertRaises(Unavailable):
                a.submit_from_panel(a.state["session"],"wave","c"*32)
            refresh(handset_generation=12)
            self.assertEqual(a.state["walking_mode"],"open")
            self.assertEqual(a.walk_stamp,(a.state["session"],"1"*32,12))
            self.assertTrue(a.submit_from_panel(a.state["session"],"forward","d"*32,grip="e"*32))

    def test_manual_boundary_is_for_this_controller_only(self):
        a=self.app
        a.pc2_client=Path("site.json")
        sid=a.state["session"]
        def refresh(peer,**fields):
            atomic(self.link,dict(load(self.link),pc2_session=peer,t=time.monotonic(),**fields))
            a._refresh_robot_status()
        with a.cv:
            refresh("1"*32)
            a.set_walking_mode(sid,0,"bounded")
            refresh("1"*32,ready=False,owner_observed=False,handset_generation=0)
            refresh("1"*32,ready=True,owner_observed=True,handset_generation=11)
            self.assertEqual(a.state["walking_mode"],"bounded")
            refresh("2"*32)
            self.assertEqual((a.state["walking_mode"],a.state["walking_revision"]),("open",2))
            self.assertEqual(a.walk_stamp,(sid,"2"*32,11))
            self.assertIsNone(a.active)
            self.assertFalse(a.open_grips)
            self.assertTrue(any(e["kind"]=="system" and e["data"].get("walking_mode")=="open"
                                and e["data"]["walking_revision"]==2 for e in a.history))

    def test_autonomous_ownership_loss_restores_manual_default_without_a_press(self):
        from malecns_lab.exhibit.free_stage import FreeStage
        a=self.app
        a.set_walking_mode(a.state["session"],0,"bounded")
        FreeStage(a).revoke("authority_lost")
        self.assertEqual((a.state["walking_mode"],a.state["walking_revision"]),("open",2))
        self.assertFalse(a.open_grips)
        self.assertIsNone(a.active)

    def test_pc2_default_survives_idle_reconnect_after_a_completed_round(self):
        a=self.app
        a.pc2_client=Path("site.json")
        a.walk_stamp=None
        old_session=a.state["session"]
        a.seen["a"*32]="forward"
        a.open_grips.append("a"*32)
        report=dict(load(self.link),pc2_session="1"*32,owner_observed=True,arena=None,needs_center=True)
        with a.cv:
            atomic(self.link,report)
            a._refresh_robot_status()
            atomic(self.link,dict(report,ready=False,owner_observed=False,handset_generation=0,manual_open_walk=False))
            a._refresh_robot_status()
            self.assertEqual((a.state["sim"],a.state["walking_mode"]),("waiting","open"))
            self.assertFalse(a._available())
            a._sim_status("error","offline")
            self.assertIsNone(a.walk_stamp)
            self.assertFalse(a.open_grips)
            a.stream.close();a.proc=None
            sid=a.start_target()
            self.addCleanup(a.stream.close)
            self.assertNotEqual(sid,old_session)
            self.assertIsNone(a.walk_stamp)
            atomic(a.simroot/"link.json",dict(report,session=sid,pc2_session="2"*32,t=time.monotonic()))
            a._refresh_robot_status()
            self.assertEqual((a.state["walking_mode"],a.state["walking_revision"]),("open",0))
            self.assertEqual(a.walk_stamp,(sid,"2"*32,11))
            self.assertFalse((a.simroot/"next.json").exists())
            with self.assertRaises(Unavailable):
                a.submit_from_panel(old_session,"forward","b"*32,grip="c"*32)
            self.assertTrue(a.submit_from_panel(sid,"forward","d"*32,grip="e"*32))

    def test_pc2_startup_retry_rebinds_but_drops_grant_on_active_link_loss(self):
        a=self.app
        a.pc2_client=Path("site.json")
        with a.cv, patch("time.monotonic",return_value=100.) as clock:
            old_session=a.state["session"]
            a.walk_stamp=a._walking_stamp(dict(pc2_session="1"*32,handset_generation=1))
            a.stream.close();a.proc=None
            a.connect_attempts=4
            a._sim_status("error","offline")
            self.assertIsNone(a.walk_stamp)
            self.assertEqual(a.state["walking_mode"],"open")
            self.assertEqual(a.ensure_target()["retry_after_ms"],5000)
            self.assertEqual(self.spawn.call_count,1)
            clock.return_value+=5
            sid=a.ensure_target()["session"]
            self.addCleanup(a.stream.close)
            self.assertNotEqual(sid,old_session)
            self.assertIsNone(a.walk_stamp)
            atomic(a.simroot/"link.json",dict(load(self.link),session=sid,t=clock.return_value,
                   pc2_session="2"*32,manual_open_walk=True))
            a._refresh_robot_status()
            self.assertEqual(a.walk_stamp,(sid,"2"*32,11))
            self.assertTrue(a.submit_from_panel(a.state["session"],"forward","a"*32,grip="b"*32))
            a._sim_status("error","link lost")
            self.assertIsNone(a.walk_stamp)
            self.assertEqual(a.state["walking_mode"],"open")
            self.assertFalse(a.open_grips)

    def test_unknown_wireless_round_seals_old_session_without_pausing_next_visitor(self):
        from malecns_lab.exhibit.codec import symbols_for
        a=self.app; rid="c"*32
        a.pc2_client=Path("site.json")
        def report(peer,ready):
            atomic(a.simroot/"link.json",dict(mode="real",t=time.monotonic(),session=a.state["session"],
                   ready=ready,presets_ready=ready,pc2_session=peer,handset_generation=11,manual_open_walk=True,
                   center_frame=["boot","writer","f"*32],arena=dict(forward_m=0,left_m=0,yaw_deg=0,until=time.monotonic()+.9)))
            a._refresh_robot_status()
        with a.cv: report("1"*32,True)
        a.set_walking_mode(a.state["session"],0,"bounded")
        a.submit("wave",rid)
        word=list(symbols_for("wave"))
        with patch("malecns_lab.exhibit.live.observe_action",return_value=("wave",dict(symbols=word,window_votes=[[v,v] for v in word]),[])), patch.object(a,"_await_feedback",side_effect=RuntimeError("missing receipt")):
            a._interact(rid,"wave",a.case,a.simroot)
        self.assertTrue((a.simroot/"shutdown").exists())
        self.assertFalse(a.state["halted"]);self.assertEqual(a.state["current"]["phase"],"failed")
        with self.assertRaises(Unavailable):a.submit("wave","d"*32)
        a.stream.close();a.proc=None;a.state["sim"]="off"; a.start_target();self.addCleanup(a.stream.close)
        with a.cv: report("2"*32,False)
        with self.assertRaises(Unavailable):a.submit("wave","d"*32)
        with a.cv: report("2"*32,True)
        self.assertEqual(a.state["walking_mode"],"open")
        self.assertEqual(a.walk_stamp,(a.state["session"],"2"*32,11))
        self.assertIsNone(a.active)
        self.assertTrue(a._available());self.assertFalse((a.simroot/"next.json").exists())
        a.stop();self.assertTrue(a.state["halted"])
        with self.assertRaises(Unavailable):a.submit("wave","e"*32)

    def test_brief_new_outage_does_not_inherit_a_previous_30s_penalty(self):
        a=self.app
        with patch("time.monotonic",return_value=100), a.cv:
            a.connect_after=130; a.connect_attempts=4
            a._sim_status("ready")
            a._sim_status("error","offline")
            self.assertEqual(a.ensure_target()["retry_after_ms"],5000)

    def test_final_receipt_published_while_checking_worker_exit(self):
        self.press()
        a=self.app;case=a.case
        # The worker writes its final receipt and exits between is_file() and poll().
        def exiting():
            atomic(case/"done.json",dict(request_id=self.rid,session=a.state["session"],target="real",
                   phase="completed",message="done",stopped=True))
            return 0
        self.spawn.return_value.poll.side_effect=exiting
        a._await_feedback(self.rid,case,a.simroot,"forward")
        self.assertEqual(a.state["current"]["phase"],"completed")
        self.assertFalse(a.state["halted"])

    def test_shutdown_waits_on_the_original_worker_if_monitor_reaps_it(self):
        a=self.app;proc=a.proc;root=a.simroot
        def reap(**_):
            proc.returncode=0
            a.proc=None
            return 0
        proc.wait.side_effect=reap
        with patch.object(a.monitor,"join"), patch.object(a.boot,"join"), patch.object(a,"_note_reaped") as reaped:
            a.close()
        reaped.assert_called_once_with(root,0)

    def test_takeover_receipt_fences_even_a_fresh_pre_takeover_ready_snapshot(self):
        self.press();a=self.app
        atomic(a.case/"done.json",dict(request_id=self.rid,session=a.state["session"],target="real",phase="yielded",
               end="handset_takeover",stopped=False,handset_generation=13,message="手柄已接管"))
        a._await_feedback(self.rid,a.case,a.simroot,"forward")
        self.assertEqual(a.snapshot()["target_status"],"waiting");self.assertFalse(a._available())
        self.update(12);self.assertEqual(a._robot_status()[0],"waiting")
        self.update(13);self.assertEqual(a._robot_status()[0],"ready")


if __name__=="__main__":unittest.main()
