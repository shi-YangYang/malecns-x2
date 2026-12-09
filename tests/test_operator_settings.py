"""Operator settings across the authenticated API, simulation and paired receiver. No robot."""
import json
import math
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from malecns_backend.api.routes import COMMANDS, control
from malecns_lab.exhibit.arena import ArenaBlocked, HALF_EXTENTS, check_motion, relative
from malecns_lab.exhibit.arena_calibration import board_center, board_path, effective_origin
from malecns_lab.exhibit.arena_store import ArenaReader
from malecns_lab.exhibit.arena_view import observation
from malecns_lab.exhibit.live import LiveExhibit, Unavailable, atomic, load
from malecns_lab.exhibit.pc2_board import BoardRounds
from malecns_lab.exhibit.pc2_host import HostRounds
from malecns_lab.exhibit.pc2_wire import PROTOCOL


class OperatorSettings(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.epoch=uuid4().hex
        self.boot=(0,0,0,1);self.pose=(1,1.5,1,0)
        self.sid,self.peer=uuid4().hex,uuid4().hex
        self.identity=[str(uuid4()),"verified-writer"]
        self.app=app=LiveExhibit.__new__(LiveExhibit)
        app.mode="dev";app.pc2_client=None;app.simroot=self.root/("robot-"+self.sid);app.simroot.mkdir()
        app.state=dict(session=self.sid,brain="ready",sim="ready",halted=False)
        app.active=app.change=None;app.calibrating=False
        app.closing=threading.Event();app.cv=threading.Condition()
        app.proc=NS(poll=lambda:None);app.rearm_generation=0

    def test_entry_and_write_each_require_panel_pin_and_current_manual_revision(self):
        server=NS(mode_pin="3857",app=Mock(),autonomy=NS(lock=threading.RLock(),mode='manual',rev='r'))
        for route in ('/api/operator-settings','/api/arena/calibrate'):
            self.assertFalse(COMMANDS[route].display_token)
        body=dict(session=self.sid,revision='r',confirmed=True,alignment='forward')
        for pin in (None,"0000",3857):
            self.assertEqual(control.settings_unlock(server,dict(pin=pin))[0],403)
            self.assertEqual(control.calibrate_origin(server,dict(body,pin=pin))[0],403)
        self.assertEqual(control.settings_unlock(server,{"pin":"3857"})[0],200)
        body["pin"]="3857"
        for invalid in (dict(body,x=0),dict(body,confirmed=False),{k:v for k,v in body.items() if k!="alignment"}):
            with self.assertRaises(ValueError):control.calibrate_origin(server,invalid)
        self.assertEqual(control.calibrate_origin(server,dict(body,revision="old"))[0],409)
        server.autonomy.mode="free";self.assertEqual(control.calibrate_origin(server,body)[0],409)
        server.app.calibrate_origin.assert_not_called()
        server.autonomy.mode="manual";self.assertEqual(control.calibrate_origin(server,body)[0],200)
        server.app.calibrate_origin.assert_called_once_with(self.sid)

    def test_sim_requires_current_idle_session_then_sets_both_position_and_heading(self):
        app=self.app;path=app.simroot/"arena-center.json"
        now=time.time()
        frame=dict(session=self.sid,boot_origin=self.boot,raw_pose=self.pose,
                   body_idle_until=now+.45,raw_until=now+.45,calibration_version=2,arena=None)
        for change in ({"session":"old"},{"body_idle_until":0},{"raw_until":0},{"raw_pose":None}):
            atomic(app.simroot/"arena-view.json",dict(frame,**change))
            with self.assertRaises(Unavailable):app.calibrate_origin(self.sid)
            self.assertFalse(path.exists())
        atomic(app.simroot/"arena-view.json",frame)
        app.active="walk"
        with self.assertRaises(Unavailable):app.calibrate_origin(self.sid)
        app.active=None
        app.calibrate_origin(self.sid)
        origin=effective_origin(path,self.sid,self.boot)
        self.assertEqual(relative(origin,self.pose),((0,0),(1,0)))
        self.assertEqual(HALF_EXTENTS,(2,3))
        with self.assertRaises(ArenaBlocked):effective_origin(path,"new",self.boot)

    def _live(self,stamp,**kw):
        data=dict(identity=self.identity,epoch=self.epoch,pose=self.pose,still=True,t=stamp,speed=0,velocity_xy=(0,0))
        path=self.root/"live.json";path.write_text(json.dumps(dict(data,**kw)));path.chmod(0o600)

    def test_stale_motion_new_boot_and_discontinuity_cannot_recenter(self):
        (self.root/"arena-origins").mkdir()
        with patch("malecns_lab.exhibit.arena_store.run_directory",return_value=self.root):
            for stamp,changes in ((10.,{}),(11.,{"still":False}),(11.,{"identity":[str(uuid4()),"other"]})):
                self._live(stamp,**changes)
                with self.assertRaises(ArenaBlocked):board_center(self.root,[*self.identity,self.epoch],11.01)
            self._live(11.,epoch=uuid4().hex)
            with self.assertRaises(ArenaBlocked):board_center(self.root,[*self.identity,self.epoch],11.01)
            self.assertFalse(board_path(self.root,self.identity).exists())

    def test_wireless_round_trip_same_origin_for_map_and_motion_no_move(self):
        root=self.root;app=self.app;app.mode="real";app.pc2_client=True
        hostroot=app.simroot;boardroot=root/"board"/("robot-"+self.peer);boardroot.mkdir(parents=True)
        (root/"arena-origins").mkdir()
        atomic(hostroot/"bridge_registration.json", dict(session_id=self.sid,run_id=hostroot.name,target="real",
              environment="production",mode="interactive",simulation_only=False,transport="pc2-client"))
        clock=time.monotonic
        def board_link():
            atomic(boardroot/"link.json",dict(mode="real",session=self.peer,t=clock(),ready=True,reason=None,
                 handset_generation=2,arena_identity=self.identity,center_calibration=True,free_body_idle=True))
        board_link();self._live(clock())
        host=HostRounds(hostroot);board=BoardRounds(boardroot,'c'*64)
        def exchange():
            issued=clock()
            reply=host.step(dict(protocol=PROTOCOL,session=self.peer,nonce=uuid4().hex,**board.snapshot()))
            for k in ('protocol','session','nonce'):reply.pop(k)
            board.apply(reply,issued)
            return reply
        with patch("malecns_lab.exhibit.arena_store.run_directory",return_value=root):
            exchange()
            self.assertIsNone(app.arena_frame(self.sid)["pose"])
            self.assertTrue(app.arena_frame(self.sid)["needs_center"])
            errors=[]
            def worker():
                try:app.calibrate_origin(self.sid)
                except Exception as exc:errors.append(exc)
            th=threading.Thread(target=worker);th.start();deadline=clock()+1
            while not (hostroot/"center-request.json").exists() and clock()<deadline:time.sleep(.003)
            board_link();self._live(clock())
            command=exchange();self.assertEqual(command["op"],"calibrate_frame")
            self.assertEqual(exchange()["op"],"poll")
            th.join(3);self.assertFalse(th.is_alive());self.assertFalse(errors,errors)
            wire=app.arena_frame(self.sid)["pose"];self.assertEqual([wire[k] for k in ("forward_m","left_m","yaw_deg")],[0,0,0])
            q=(0,-math.sqrt(.5),0,math.sqrt(.5))
            link=NS(profile_ok=True,wire_profile=NS(arena_identity=self.identity),
                    odom=(clock(),0.,0.,q,self.pose[:2],0.))
            origin,pose,*_=ArenaReader(root,root).sample(link)
            self.assertEqual(relative(origin,pose)[0],(0,0))
            edge=(origin[0]+2.16,origin[1],1,0)
            with self.assertRaises(ArenaBlocked):check_motion(origin,edge,0,0,0,forward=.22)
            board.apply(command,clock()) # Replayed identity never translates a second time.
            self.assertFalse((boardroot/"next.json").exists())
            self.assertFalse((hostroot/"next.json").exists())
