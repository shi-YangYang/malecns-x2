"""Authenticated, manual walking policy; all cases run on local data without motors."""
from collections import deque
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Condition
import time
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from malecns_backend.api.routes import COMMANDS, control
from malecns_lab.exhibit.arena import ArenaBlocked, check_motion
from malecns_lab.exhibit.contract import PRESETS
from malecns_lab.exhibit.live import LiveExhibit, Unavailable, atomic, load
from malecns_lab.exhibit.pc2_board import BoardRounds
from malecns_lab.exhibit.pc2_host import HostRounds
from malecns_lab.exhibit.pc2_wire import PROTOCOL
from test_pc2_wifi import GRAPH, package


class WalkingMode(TestCase):
    def test_all_four_edges_and_validity(self):
        origin=(13,-5,0,1)
        for dx,dy in ((4,0),(-4,0),(0,3),(0,-3)):
            pose=(13+dx,-5+dy,1,0)
            for mode in ("bounded","unknown"):
                with self.assertRaises(ArenaBlocked):
                    check_motion(origin,pose,0.,0.,0.,forward=.2,walking_mode=mode)
            for v,w in ((.2,0.),(-.2,0.),(0.,.3),(.12,-.3)):
                self.assertEqual(check_motion(origin,pose,0,0,0,forward=v,turn=w,walking_mode="open"),(v,w))
            for flags in ({"autonomous":True},{"extended":True},{"preset":next(iter(PRESETS.values()))}):
                with self.assertRaises(ArenaBlocked):
                    check_motion(origin,pose,0,0,0,walking_mode="open",**flags)
        for age,vector in ((1,None),(0,(math.nan,0))):
            with self.assertRaises(ArenaBlocked):
                check_motion(origin,origin,0,0,age,vector,forward=.2,walking_mode="open")

    def test_policy_switch_authorization_session_and_grips(self):
        app=LiveExhibit.__new__(LiveExhibit);app.mode="dev";app.cv=Condition()
        app.state=dict(session="session",halted=False,walking_revision=0,walking_mode="bounded")
        app.active=app.change=None;app.calibrating=False;app.open_grips=deque(maxlen=8);app.walk_ticket=None
        app._available=lambda _: True;app._free_body_idle=Mock(return_value=False);app.arena_frame=lambda _:{"pose":{"ttl_ms":500}}
        app._event=Mock();app.submit=Mock(return_value=True)
        free=NS(lock=app.cv,mode="manual",rev="rev")
        server=NS(app=app,autonomy=free,mode_pin="3857")
        req=dict(pin="3857",session="session",revision="rev",walking_revision=0,confirmed=True,mode="open")
        self.assertFalse(COMMANDS["/api/arena/walking-mode"].display_token)
        self.assertEqual(control.walking_mode(server,dict(req,pin="0000"))[0],403)
        free.mode="free";self.assertEqual(control.walking_mode(server,req)[0],409);free.mode="manual"
        for invalid in (dict(req,session="other"),dict(req,walking_revision=1),dict(req,confirmed=False)):
            with self.assertRaises(ValueError):control.walking_mode(server,invalid)
        app.active="already-moving"
        with self.assertRaises(Unavailable):control.walking_mode(server,req)
        app.active=None;app.state["face_busy"]=True
        code,reply=control.walking_mode(server,req);self.assertEqual(code,200)
        app._free_body_idle.assert_not_called()
        ticket=reply["walk_ticket"];self.assertNotIn(ticket,str(app.state));app.submit.assert_not_called()
        for key in (None,"wrong"):
            with self.assertRaises(Unavailable):
                app.submit_from_panel("session","left","a"*32,grip="b"*32,walk_ticket=key)
        app.submit_from_panel("session","left","c"*32,grip="d"*32,walk_ticket=ticket)
        self.assertTrue(app.submit.call_args.kwargs["panel"])
        self.assertEqual(list(app.open_grips),["c"*32])
        with self.assertRaises(Unavailable):control.walking_mode(server,req)
        control.walking_mode(server,dict(req,walking_revision=1,mode="bounded"))
        self.assertIsNone(app.walk_ticket);self.assertFalse(app.open_grips)

    def test_only_panel_open_walk_can_start_before_the_first_calibration(self):
        app=LiveExhibit.__new__(LiveExhibit);app.mode="dev";app.cv=Condition()
        app.state=dict(session="s",halted=False,walking_revision=0,walking_mode="open",face_busy=False)
        app.active=app.change=None;app.calibrating=False;app.seen={};app.walk_ticket=None
        app.walk_stamp=app._walking_stamp({});app.open_grips=deque(maxlen=8)
        app.arena_frame=lambda _:{"pose":None};app._available=lambda _:True
        app.environment="development";app._start_round=Mock()
        self.assertTrue(app.submit_from_panel("s","forward","a"*32,grip="b"*32))
        app._start_round.assert_called_once()
        with self.assertRaisesRegex(Unavailable,"标定"): app.set_walking_mode("s",0,"bounded")
        with self.assertRaisesRegex(Unavailable,"标定"): app.submit("forward","c"*32,grip="d"*32)
        app.state["walking_mode"]="bounded"
        with self.assertRaisesRegex(Unavailable,"标定"): app.submit_from_panel("s","forward","e"*32,grip="f"*32)
        self.assertEqual(app._start_round.call_count,1)
        self.assertEqual(check_motion(None,(1,2,1,0),0,0,.05,forward=.1,walking_mode="open"),(.1,0))
        for restriction in ({"autonomous":True},{"extended":True}):
            with self.assertRaises(ArenaBlocked): check_motion(None,(1,2,1,0),0,0,.05,forward=.1,walking_mode="open",**restriction)

    def test_only_explicit_open_panel_admits_uncalibrated_gestures(self):
        app=LiveExhibit.__new__(LiveExhibit);app.mode="real";app.cv=Condition()
        app.state=dict(session="s",halted=False,walking_revision=0,walking_mode="open",face_busy=False)
        app.active=app.change=None;app.calibrating=False;app.seen={};app.environment="production"
        report={"pc2_session":"a","handset_generation":1,"manual_open_action":True}
        app.walk_stamp=app._walking_stamp(report);app.simroot=True
        app._available=lambda _:True;app._robot_frame=lambda:report;app._robot_status=lambda _:("ready",None,True)
        app._start_round=Mock()
        frame={"pose":None,"needs_center":True}
        app.arena_frame=lambda _:frame
        self.assertTrue(app.submit_from_panel("s","wave","a"*32))
        self.assertTrue(app._start_round.call_args.kwargs["open_action"])
        with self.assertRaises(Unavailable): app.submit("wave","b"*32)
        for mode,fresh,support,generation in [("bounded",True,True,1),("open",False,True,1),
                                               ("open",True,False,1),("open",True,True,2)]:
            app.state["walking_mode"]=mode
            frame["needs_center"]=fresh
            report.update(manual_open_action=support,handset_generation=generation)
            with self.assertRaises(Unavailable): app.submit_from_panel("s","wave","c"*32)
        app._start_round.assert_called_once()

    def test_current_peer_only_and_legacy_receiver(self):
        app=LiveExhibit.__new__(LiveExhibit);app.mode="real"
        app.cv=Condition();app.calibrating=False;app.active=app.change=None
        app.state=dict(session="s",walking_revision=0,walking_mode="bounded",halted=False)
        app.open_grips=deque(maxlen=8);app._event=Mock();app._available=lambda _:True
        app._free_body_idle=lambda _:True;app.arena_frame=lambda _:{"pose":{"ttl_ms":950}}
        report={"pc2_session":"a","handset_generation":1}
        app._robot_frame=lambda:report
        with self.assertRaises(Unavailable):app.set_walking_mode("s",0,"open")
        report["manual_open_walk"]=True;app.set_walking_mode("s",0,"open")
        app._robot_report=lambda:dict(report,pc2_session="b")
        app._motion_frame=lambda x:x;app._robot_status=lambda _:("waiting",None,False)
        app._sim_status=Mock();app.pc2_client=True;app.state.update(sim="waiting",sim_error=None)
        app._refresh_robot_status()
        self.assertEqual(app.state["walking_mode"],"open")
        self.assertIsNone(app.walk_ticket)
        self.assertIsNone(app.walk_stamp)
        with self.assertRaises(Unavailable):
            app.submit_from_panel("s","forward","d"*32,grip="e"*32)

    def test_paired_transport_only_tags_one_manual_hold_and_refuses_old_worker(self):
        for capable in (False,True):
            with self.subTest(capable=capable), TemporaryDirectory() as tmp:
                sid,peer,rid=[uuid4().hex for _ in range(3)]
                hostroot=Path(tmp)/("robot-"+sid);boardroot=Path(tmp)/"board"/("robot-"+peer)
                for root in (hostroot,boardroot):(root/"requests").mkdir(parents=True)
                reg=dict(mode="interactive",target="real",environment="production",transport="pc2-client",
                         session_id=sid,run_id=hostroot.name,simulation_only=False,graph_sha256=GRAPH)
                atomic(hostroot/"bridge_registration.json",reg)
                atomic(boardroot/"link.json",dict(mode="real",session=peer,t=time.monotonic(),ready=True,reason=None,
                      handset_generation=1,manual_open_walk=capable))
                host=HostRounds(hostroot);board=BoardRounds(boardroot,GRAPH)
                case=package(hostroot,reg,rid,"forward",peer,1)
                atomic(case/"decision.json",dict(load(case/"decision.json"),manual_open_walk=True))
                issued=time.monotonic();packet=host.step(dict(protocol=PROTOCOL,session=peer,nonce=uuid4().hex,**board.snapshot()))
                for key in ("protocol","session","nonce"):packet.pop(key)
                if not capable:
                    self.assertEqual(packet,{"op":"poll"});self.assertEqual(load(case/"done.json")["end"],"not_admitted")
                else:
                    self.assertTrue(packet["manual_open_walk"])
                    with self.assertRaises(ValueError):board.apply(dict(packet,autonomous=True),issued)
                    board.apply(packet,issued)
                    self.assertIs(load(boardroot/"requests"/rid/"decision.json")["manual_open_walk"],True)


    def test_panel_hold_is_negotiated_without_granting_open_walk(self):
        for capable in (False,True):
            with self.subTest(capable=capable), TemporaryDirectory() as td:
                sid,peer,rid=[uuid4().hex for _ in range(3)]
                local=Path(td)/("robot-"+sid); remote=Path(td)/("robot-"+peer)
                for root in (local,remote): (root/"requests").mkdir(parents=True)
                reg=dict(mode="interactive",target="real",environment="production",transport="pc2-client",
                         session_id=sid,run_id=local.name,simulation_only=False,graph_sha256=GRAPH)
                atomic(local/"bridge_registration.json",reg)
                atomic(remote/"link.json",dict(mode="real",session=peer,t=time.monotonic(),ready=True,reason=None,
                      handset_generation=1,panel_turn_handoff=capable))
                case=package(local,reg,rid,"left",peer,1)
                atomic(case/"decision.json",dict(load(case/"decision.json"),panel_hold=True))
                board=BoardRounds(remote,GRAPH); host=HostRounds(local)
                issued=time.monotonic()
                packet=host.step(dict(protocol=PROTOCOL,session=peer,nonce=uuid4().hex,**board.snapshot()))
                for key in ("protocol","session","nonce"):packet.pop(key)
                self.assertEqual("panel_hold" in packet,capable)
                if capable:
                    with self.assertRaises(ValueError):board.apply(dict(packet,autonomous=True),issued)
                board.apply(packet,issued)
                received=load(remote/"requests"/rid/"decision.json")
                self.assertEqual("panel_hold" in received,capable)
                self.assertNotIn("manual_open_walk",received)
