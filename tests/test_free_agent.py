"""Autonomous ownership, shared web observations and receiver constraints. No cloud, ROS or hardware."""
from datetime import datetime, timezone
from email.utils import format_datetime
from http.client import HTTPConnection
import json
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Condition, Event, Thread
import time
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from malecns_backend.api.server import Server
from malecns_backend.free_mode import FreeMode
from malecns_lab.exhibit import free_planner
from malecns_lab.exhibit.arena import ArenaBoundary, check_motion
from malecns_lab.exhibit.codec import symbols_for
from malecns_lab.exhibit.contract import MENU, PRESETS
from malecns_lab.exhibit.free_stage import FreeStage, in_room
from malecns_lab.exhibit.live import LiveExhibit, Unavailable
from malecns_lab.exhibit.media_ros import RosMedia
from malecns_lab.exhibit.pc2_board import BoardRounds
from malecns_lab.exhibit.pc2_host import HostRounds
from malecns_lab.exhibit.pc2_wire import LINK_WINDOW, PROTOCOL
from malecns_lab.exhibit.robot_session import RobotSession
from malecns_lab.exhibit.world_tools import WorldTools, WEATHER, NEWS, FORECAST, intent
from malecns_lab.exhibit.visitor_interactions import QUIZ, COMPARE
from pip_provider_fixture import provider, tool, words

POSE = dict(forward_m=0.,left_m=0.,yaw_deg=0.,ttl_ms=500)


class Stage:
    def __init__(self):
        self.data=dict(stamp=("sim",0,"pc2"),live=True,idle=True,pose=POSE,phase=None,
                       moves=["forward","backward","left","right"],gestures={"wave":"挥手"},faces={"blink":"眨眼"})
        self.calls=[]
    def view(self): return self.data.copy()
    def start(self,*args): self.calls.append(args)
    def stop_body(self,reason=None): pass
    def revoke(self,reason=None): pass


def fixture():
    app=Obj(mode="dev",cv=Condition(),state={},_event=lambda *a,**k:None,snapshot=lambda:{"seq":0,"current":None,"catalog":MENU})
    return Obj(app=app,voice=None,agent=Obj(cloud=True,local_model=None,world=WorldTools({})))


def enable(free):
    return free.switch(dict(revision=free.rev,mode="free",supervised=True,language="zh"))


class Arbitration(unittest.TestCase):
    def setUp(self):
        self.stage, self.server = Stage(), fixture()
        self.now=100.
        self.free=FreeMode(self.server,stage=self.stage,clock=lambda:self.now)
        self.loops = [patch.object(self.free, method, lambda *args: None) for method in ("watch","run")]
        for mock in self.loops: mock.start();self.addCleanup(mock.stop)
        self.addCleanup(self.free.close)

    def test_enter_and_return_reject_stale_manual_even_after_reentry(self):
        old=self.free.rev
        with self.free.manual(old),self.assertRaises(Unavailable): enable(self.free)
        self.server.voice_input=Mock()
        self.server.voice_input.command.return_value={"state":"occupied"}
        with self.assertRaises(Unavailable): enable(self.free)
        self.server.voice_input=None
        ticket=enable(self.free)
        self.assertNotIn("owner",self.free.state())
        with self.assertRaises(Unavailable),self.free.manual(old): pass
        self.free.switch(dict(revision=ticket["revision"],mode="manual"))
        for stale in (old,ticket["revision"],None):
            with self.assertRaises(Unavailable),self.free.manual(stale):pass
        with self.free.manual(self.free.rev): pass

    def test_profile_handoff_keeps_open_walk_if_current_pose_is_outside(self):
        app = self.server.app
        app.state.update(session="sim", walking_mode="open", walking_revision=3)
        app.walk_ticket = "existing"
        request = dict(profile="autonomous", language="zh", revision=self.free.rev, session="sim",
                       walking_revision=3, confirmed=True)
        self.stage.data["pose"] = {**POSE, "forward_m":3.}
        with self.assertRaisesRegex(Unavailable, "请先将机器人移回标定区"):
            self.free.select_profile(request)
        self.assertEqual((self.free.rev, self.free.mode, app.state["walking_mode"], app.walk_ticket),
                         (request["revision"], "manual", "open", "existing"))
        self.assertFalse(self.stage.calls)

    def test_no_page_or_head_screen_ack_is_needed_for_a_new_gesture(self):
        f=self.free; rev=enable(f)["revision"]
        self.now+=120
        f.discovery_after=float("inf")
        f.planner=lambda *_:("gesture","wave")
        f.turn(rev)
        self.assertEqual((f.mode,f.rev,self.stage.calls),("free",rev,[(f.stamp,"gesture","wave")]))

    def test_monitor_read_error_then_outside_pose_does_not_change_authority(self):
        f=self.free; rev=enable(f)["revision"]
        self.stage.data["pose"]={**POSE,"left_m":4.}
        self.stage.view=Mock(side_effect=[OSError("transient read"),self.stage.data.copy()])
        stop=Mock();stop.wait.side_effect=[False,False,True]
        with self.assertLogs("malecns_backend.free_mode",level="ERROR"):
            FreeMode.watch(f,rev,stop)
        self.assertEqual((f.mode,f.rev),("free",rev))
        self.assertFalse(in_room(self.stage.data["pose"],"forward"))

    def test_manual_settings_use_walking_result_not_chat_or_speech_state(self):
        f=self.free; app=self.server.app
        app.state.update(session="sim",walking_revision=0)
        app.set_walking_mode=Mock(return_value={"walking_mode":"open"})
        self.server.voice=Mock();self.server.voice.busy.return_value=True
        req=dict(profile="manual_open",language="zh",session="sim",revision=f.rev,walking_revision=0,confirmed=True)
        with f.admission(f.rev,visitor=True):
            self.assertEqual(f.select_profile(req)["walking_mode"],"open")
        app.set_walking_mode.assert_called_once_with("sim",0,"open",notify=True)
        self.server.voice.busy.assert_not_called()
        self.assertEqual(self.stage.calls,[])

    def test_failed_open_handoff_keeps_free_authority(self):
        ticket=enable(self.free);app=self.server.app
        app.state.update(session="sim",walking_revision=0)
        app.set_walking_mode=Mock(side_effect=Unavailable("active drive"))
        req=dict(profile="manual_open",language="zh",session="sim",revision=ticket["revision"],walking_revision=0,confirmed=True)
        with self.assertRaisesRegex(Unavailable,"active drive"):self.free.select_profile(req)
        self.assertEqual((self.free.mode,self.free.rev),("free",ticket["revision"]))

    def test_stale_profile_and_stale_pose_are_not_an_outside_arena_error(self):
        app = self.server.app
        app.state.update(session="sim", walking_mode="open", walking_revision=3)
        request = dict(profile="autonomous", language="en", revision=self.free.rev, session="sim",
                       walking_revision=2, confirmed=True)
        with self.assertRaisesRegex(Unavailable, "重新进入设置"):
            self.free.select_profile(request)
        self.stage.data["pose"] = {**POSE, "ttl_ms":0}
        with self.assertRaisesRegex(Unavailable, "定位"):
            self.free.select_profile({**request,"walking_revision":3})

    def test_completion_after_reclaim_is_never_applied(self):
        ticket=enable(self.free)
        def delayed(*args):
            self.free.close()
            enable(self.free)
            return "move","forward"
        self.free.planner=delayed
        self.free.turn(ticket["revision"])
        self.assertEqual(self.stage.calls,[])

    def test_authority_loss_returns_to_ordinary_manual_without_replaying(self):
        f = self.free
        for change,reason in (("stamp","owner"),("live","link")):
            with self.subTest(reason=reason):
                self.stage.data.update(stamp=("sim",0,"pc2"), live=True, pose=POSE)
                rev=enable(f)["revision"]
                self.stage.data[change]={"stamp":("sim",1,"pc2"),"live":False}[change]
                self.assertIsNone(f.valid(rev))
                self.assertEqual((f.mode,f.phase,f.reason),("manual","manual",reason))
                with self.assertRaises(Unavailable), f.manual(rev): pass
                with f.manual(f.rev): pass  # authority, not hardware readiness
                with f.admission(f.rev,visitor=True) as read_only: self.assertFalse(read_only)
                self.assertFalse(self.stage.calls)

    def test_missing_pose_after_release_only_removes_body_tools(self):
        f=self.free; rev=enable(f)["revision"]
        self.stage.stop_body=Mock()
        self.stage.data.update(phase="released",pose=None)
        for _ in range(5):
            self.now+=10
            opts=f.choices(f.valid(rev))
            self.assertFalse({"move","gesture"} & opts.keys())
            self.assertIn("expression",opts)
        self.stage.stop_body.assert_not_called()
        f.discovery_after=float("inf"); f.planner=lambda *_:("expression","blink")
        f.turn(rev)
        self.assertEqual(self.stage.calls,[(f.stamp,"expression","blink")])
        self.stage.data["pose"]=POSE
        self.assertIn("move",f.choices(f.valid(rev))); self.assertEqual(f.rev,rev)
        self.assertEqual(len(self.stage.calls),1)  # recovery does not issue a command

    def test_old_motion_decision_cannot_cross_a_pose_gap(self):
        f=self.free; rev=enable(f)["revision"]
        def delayed(*_):
            self.stage.data["pose"]={**POSE,"ttl_ms":0}; f.valid(rev)
            self.stage.data["pose"]=POSE; f.valid(rev)
            return "move","right"
        f.planner=delayed; f.turn(rev)
        self.assertEqual((f.mode,f.rev,self.stage.calls),("free",rev,[]))
        f.planner=lambda *_:("move","left"); f.turn(rev)
        self.assertEqual(self.stage.calls,[(f.stamp,"move","left")])

    def test_late_physical_choice_does_not_cross_even_a_recovered_busy_gap(self):
        f=self.free; rev=enable(f)["revision"]
        for answer in (("move","right"),("gesture","wave"),("expression","blink")):
            def delayed(*_):
                self.stage.data["idle"]=False; f.valid(rev)
                self.stage.data["idle"]=True; f.valid(rev)
                return answer
            f.planner=delayed; f.turn(rev)
            self.assertEqual((f.mode,self.stage.calls),("free",[]))
        f.planner=lambda *_:("move","left"); f.turn(rev)
        self.assertEqual(self.stage.calls,[(f.stamp,"move","left")])

    def test_worker_heartbeat_gap_is_not_handset_zero_or_permission_to_dispatch(self):
        f=self.free
        for outcome in ("same","changed","peer","expired","late_recovery"):
            with self.subTest(outcome=outcome):
                self.stage.data.update(stamp=("s",4,"p"),idle=True,owner_observed=True)
                rev=enable(f)["revision"]
                self.stage.data.update(stamp=("s",None,"p"),idle=False,owner_observed=False)
                f.planner=Mock(); f.turn(rev)
                f.planner.assert_not_called()
                if outcome=="expired": self.now+=LINK_WINDOW+.01
                elif outcome=="late_recovery":
                    self.now+=LINK_WINDOW+.01
                    self.stage.data.update(owner_observed=True,idle=True,stamp=("s",4,"p"))
                elif outcome=="peer": self.stage.data["stamp"]=("s",None,"new")
                else: self.stage.data.update(owner_observed=True,idle=True,stamp=("s",4 if outcome=="same" else 5,"p"))
                f.valid(rev)
                self.assertEqual((f.mode,f.reason),{"same":("free",""),"expired":("free",""),
                                "peer":("manual","owner"),"changed":("manual","owner"),"late_recovery":("free","")}[outcome])
                f.close()
        self.assertEqual(self.stage.calls,[])

    def test_long_settle_keeps_discovery_and_speech_without_physical_tools(self):
        from malecns_backend.native_voice import NativeNarrator
        voice=self.server.voice=NativeNarrator();voice.connected(True)
        f=self.free; rev=enable(f)["revision"]
        self.stage.data.update(idle=False,can_narrate=True)
        f.planner=Mock(side_effect=[(WEATHER,({}, "wave")),("share","今天深圳有点热。"),
                                    ("speak","wonder"),("narrate","我想看看那片叶子。")])
        self.server.agent.world.lookup=Mock(return_value=dict(kind=WEATHER,available=True,time="12:00"))
        f.turn(rev); f.planner.assert_not_called()
        self.now+=60; f.turn(rev)
        self.assertEqual(voice.take_text(),"今天深圳有点热。")
        self.assertEqual(f.planner.call_args_list[0].args[1]["gesture_labels"],{})
        voice.receipt(True,True); self.now+=40; f.turn(rev)
        self.assertEqual(f.planner.call_count,2)
        voice.receipt(True,False)
        f.discovery_after=float("inf"); f.turn(rev)
        self.assertEqual(voice.take_text(),"我想看看那片叶子。")
        for call in f.planner.call_args_list:
            self.assertFalse({"move","gesture","expression"} & call.args[2].keys())
        self.assertEqual((f.mode,f.rev,self.stage.calls),("free",rev,[]))

    def test_ready_mid_narration_cannot_upgrade_readonly_choice(self):
        f=self.free; rev=enable(f)["revision"];f.discovery_after=float("inf")
        self.stage.data.update(idle=False,can_narrate=False)
        f.planner=Mock()
        f.turn(rev); self.now+=3600; f.turn(rev)
        f.planner.assert_not_called()
        self.stage.data["can_narrate"]=True
        def recover(*args):
            self.assertNotIn("move",args[-1])
            self.stage.data["idle"]=True
            return "move","left"
        f.planner=recover;f.turn(rev)
        self.assertEqual(self.stage.calls,[])
        f.planner=lambda *_:("move","right");f.turn(rev)
        self.assertEqual(self.stage.calls,[(f.stamp,"move","right")])

    def test_wave_receipt_and_real_status_are_independent_across_board_and_host(self):
        with TemporaryDirectory() as td:
            root=Path(td); sid=uuid4().hex; peer=uuid4().hex
            hw=root/("robot-"+peer); hw.mkdir()
            pc=root/("robot-"+sid); pc.mkdir()
            b=BoardRounds(hw,"f"*64)
            (pc/"bridge_registration.json").write_text(json.dumps(dict(session_id=sid,run_id=pc.name,target="real",
                    environment="production",mode="interactive",simulation_only=False,transport="pc2-client")))
            host=HostRounds(pc)
            a=LiveExhibit.__new__(LiveExhibit)
            a.cv=Condition(); a.mode="real"; a.closing=Event(); a.proc=Mock(); a.proc.poll.return_value=None
            a.simroot=pc; a.pc2_client=True; a.active=a.change=None; a.rearm_generation=0
            a.state=dict(session=sid,halted=False,brain="ready",sim="ready",catalog=[],walking_mode="bounded",walking_revision=0)
            a.walk_ticket=None; a.open_grips=set()
            a.arena_frame=lambda _:{"pose":POSE}; a.media=Mock(); a.media.request.return_value=True
            a._event=Mock()
            f=self.free; f._stage=stage=FreeStage(a); f.server.app=a
            def frame(ready,reason=None,gen=4,**extra):
                (hw/"link.json").write_text(json.dumps(dict(mode="real",session=peer,t=time.monotonic(),
                    ready=ready,reason=reason,handset_generation=gen,**extra)))
                report=b.link()
                self.assertEqual(host.step(dict(session=peer,nonce=uuid4().hex,protocol=PROTOCOL,link=report))["op"],"poll")
                a.state["sim"]="ready" if ready else "waiting"
            frame(True,free_body_idle=True); rev=enable(f)["revision"]
            f.planner=Mock()
            for active,why in (("wave","等待机器人结束当前动作"),(None,"等待机器人结束当前动作"),(None,"等待机器人持续站稳")):
                a.active=active; frame(False,why); f.turn(rev)
                self.assertEqual((f.mode,f.rev,stage.view()["idle"]),("free",rev,False))
                self.assertEqual(stage.view()["can_narrate"],active is None)
            frame(True,free_body_idle=False); f.turn(rev)
            self.assertEqual(f.mode,"free"); f.planner.assert_not_called()
            frame(True,free_body_idle=True); self.assertTrue(f.valid(rev)["idle"])
            # Host motion freshness is stricter than the transport deadline.
            path=pc/"link.json"; data=json.loads(path.read_bytes()); data["t"]=time.monotonic()-1.03
            path.write_text(json.dumps(data)); self.assertFalse(f.valid(rev)["idle"])
            self.assertEqual(f.mode,"free")
            # Missing worker data does not create a fake physical-controller generation.
            (hw/"link.json").unlink()
            host.step(dict(session=peer,nonce=uuid4().hex,protocol=PROTOCOL,link=b.link()))
            self.assertFalse(f.valid(rev)["owner_observed"])
            self.assertFalse(stage.view()["can_narrate"])
            frame(False,"等待机器人持续站稳",gen=5); self.assertIsNone(f.valid(rev))
            self.assertEqual((f.mode,f.reason),("manual","owner"))
            self.assertEqual(a.state["walking_mode"],"open")
            frame(True,gen=5,free_body_idle=True)
            rev=f.select_profile(dict(profile="autonomous",language="zh",revision=f.rev,session=sid,
                                      walking_revision=a.state["walking_revision"],confirmed=True))["revision"]
            for reason in ("X2 运控报告 SAFE","未知执行端故障"):
                frame(False,reason,gen=5); f.turn(rev)
                self.assertEqual((f.mode,f.rev,stage.view()["idle"]),("free",rev,False))
                with self.assertRaises(Unavailable): stage.start(f.stamp,"move","left")
            frame(True,gen=5,free_body_idle=True); self.assertTrue(f.valid(rev)["idle"])
            path.unlink(); self.assertIsNone(f.valid(rev)); self.assertEqual(f.reason,"link")
            f.planner.assert_not_called()

    def test_face_does_not_require_odometry_but_body_still_does(self):
        stage=FreeStage(Mock(cv=Condition()))
        stamp=self.stage.data["stamp"]
        stage.app._agent_origin.return_value=stamp
        stage.view=Mock(return_value={**self.stage.data,"pose":None})
        stage.start(stamp,"expression","blink")
        stage.app._play_agent_face.assert_called_once_with("blink",stamp[0])
        for name,key in (("move","left"),("gesture","wave")):
            with self.assertRaises(Unavailable): stage.start(stamp,name,key)
        stage.app._begin_agent_move.assert_not_called()

    def test_date_tools_use_local_day_and_reject_stale_or_inconsistent_records(self):
        now=datetime(2026,12,7,20,tzinfo=timezone.utc).timestamp()
        row=dict(time=["2026-12-09"],temperature_2m_min=[16],temperature_2m_max=[23],precipitation_probability_max=[35])
        read=Mock(side_effect=lambda url:json.dumps(dict(timezone="Asia/Shanghai",daily=row)).encode())
        with patch("malecns_lab.exhibit.world_tools.time.time",return_value=now):
            w=WorldTools({},read=read)
            self.assertIsNone(intent("深圳几点日落"))
            self.assertEqual(intent("明天会下雨吗"),FORECAST)
            item=w.lookup(FORECAST,date="2026-12-09")
            self.assertTrue(item["available"])
            self.assertEqual("2026-12-09",item["time"])
            row["time"]=["2026-12-07"]
            self.assertFalse(WorldTools({},read=read).lookup(FORECAST,date="2026-12-09")["available"])
            row["time"]=["2026-12-09"];row["precipitation_probability_max"][0]=150
            self.assertFalse(WorldTools({},read=read).lookup(FORECAST,date="2026-12-09")["available"])

    def test_discovery_reaches_both_sources_without_motor_planner_or_open_mic(self):
        from malecns_backend.native_voice import NativeNarrator
        self.server.voice=voice=NativeNarrator();voice.connected(True)
        world=self.server.agent.world
        world.coords=(22.54,114.06)
        seen=[]
        def lookup(kind,lang):
            self.assertIsNotNone(voice.thinking_ticket())
            self.assertEqual(self.free.phase,kind)
            seen.append(kind)
            return dict(kind=kind,available=True,time="2026-12-08T00:00:00+00:00",url="fixture",
                        title="科学发现",source="中国科学院",celsius=22,precip_mm=0,venue="深圳")
        world.lookup=lookup
        def pick(agent,obs,menu):
            if "discovery" in obs:
                self.assertFalse({"move","expression","gesture"} & menu.keys())
                name=(NEWS,WEATHER)[len(seen)]
                self.assertIn(name,menu)
                return name,None
            self.assertEqual(set(menu),{"share","wait"})
            return "share","深圳天气" if seen[-1]==WEATHER else "一则新闻"
        f=self.free;f.planner=pick;rev=enable(f)["revision"]
        # Exercise two public-source slots; the first default slot now invites the visitor.
        f.source_after.update({QUIZ:float("inf"),COMPARE:float("inf")})
        for seconds in (int(f.FIRST_DISCOVERY),int(f.DISCOVERY_INTERVAL)):
            for step in range(seconds):
                self.now+=1
            f.turn(rev)
            self.assertIsNone(voice.thinking_ticket())
            self.assertEqual(f.phase,"share");self.assertTrue(voice.take_text())
            voice.receipt(True,False)
        self.assertEqual(seen,[NEWS,WEATHER])
        self.assertFalse(self.stage.calls)

    def test_model_can_pair_news_and_weather_before_reading_the_source(self):
        from malecns_backend.native_voice import NativeNarrator
        for kind in (NEWS, WEATHER):
            with self.subTest(kind=kind), provider([tool(kind,gesture="wave"),tool("share",text="中国科学院报道了这项发现。" if kind==NEWS else "深圳气温是二十二度。")]) as (agent,requests):
                self.server.agent=agent
                self.server.voice=voice=NativeNarrator();voice.connected(True)
                agent.world=Mock(wraps=WorldTools({}))
                agent.world.lookup.return_value=dict(kind=kind,available=True,time="2026-12-08T00:00:00+00:00",
                    title="科学发现",source="中国科学院",celsius=22,precip_mm=0,venue="深圳")
                f=self.free;rev=enable(f)["revision"];self.now+=f.FIRST_DISCOVERY
                self.stage.start=Mock(return_value="round-1")
                self.assertEqual(f.turn(rev),.1)
                agent.world.lookup.assert_called_once_with(kind,"zh")
                self.assertIsNone(voice.take_text())
                self.stage.start.assert_called_once_with(f.stamp,"gesture","wave")
                schema={t["function"]["name"]:t["function"]["parameters"] for t in requests[0]["tools"]}
                self.assertNotIn("gesture",schema)  # source selection does not offer an independent motor tool
                self.assertCountEqual(schema[kind]["properties"]["gesture"]["enum"],["none","wave"])
                self.assertNotIn("gesture",schema[kind]["required"])
                share={t["function"]["name"]:t["function"]["parameters"] for t in requests[1]["tools"]}
                self.assertEqual(set(share),{"share","wait"})
                self.assertNotIn("gesture",share["share"]["properties"])
                self.stage.data["playing_gesture"]="round-1"
                f.turn(rev)
                self.assertEqual(f.phase,"share");self.assertEqual(voice.take_text(),f.caption)
                self.assertIn("中国科学院" if kind==NEWS else "深圳",f.caption)
                self.assertEqual(len(f.published),1)
                self.stage.data.pop("playing_gesture");f.close();voice.close()

    def test_comparisons_reach_writer_with_facts_and_only_spoken_same_kind_history(self):
        f=self.free; rev=enable(f)["revision"]
        f.planner=Mock(side_effect=[(COMPARE,dict(first="L2",second="PFL2")),("share","样本里的 L2 更多。"),
                                    (COMPARE,dict(first="L1",second="L2")),("share","这对类型哪一个更常见？")])
        for _ in range(2):
            self.now+=50; f.turn(rev)
        first,second=(f.planner.call_args_list[n].args for n in (1,3))
        for expected,(_,obs,menu) in zip(("L2","L1"),(first,second)):
            self.assertEqual(set(menu),{"share","wait"})
            facts=obs["public_observation"]
            self.assertEqual((facts["first"]["type"],facts["scope"]),(expected,"loaded_atlas_index"))
            self.assertIn("count",facts["second"])
        self.assertEqual(first[1]["recent_same_kind_lines"],[])
        self.assertEqual(second[1]["recent_same_kind_lines"],["样本里的 L2 更多。"])
        self.assertEqual(f.caption,"这对类型哪一个更常见？")
        self.assertFalse(self.stage.calls)

    def test_quiz_history_narrows_normal_and_discovery_menus_before_lookup(self):
        from malecns_lab.exhibit.visitor_interactions import quiz_topics
        cards=quiz_topics("zh"); f=self.free;rev=enable(f)["revision"]
        asked=[];mode=["discovery"]
        world=self.server.agent.world; world.lookup=Mock(wraps=world.lookup)
        def pick(agent,obs,menu):
            if "share" in menu:
                facts=obs["public_observation"]
                self.assertTrue({"options","solution","question"}.isdisjoint(facts))
                self.assertEqual(facts["clue"],cards[asked[-1]])
                return "share",facts["clue"]+"在哪儿？"
            self.assertEqual("discovery" in obs,mode[0]=="discovery")
            self.assertEqual(obs["asked_quiz_topics"],{k:cards[k] for k in asked})
            expected=cards.keys()-set(asked)
            if not expected:
                self.assertNotIn(QUIZ,menu)
                return "wait",3
            spec=next(t["function"] for t in free_planner.schemas(menu) if t["function"]["name"]==QUIZ)
            prop=spec["parameters"]["properties"]["card"]
            self.assertEqual(set(prop["enum"]),expected)
            for k in asked:
                with self.assertRaises(free_planner.InvalidChoice):
                    free_planner.decision({"name":QUIZ,"args":{"card":k,"choice":"ask"}},menu)
            k=next(k for k in cards if k in expected)
            self.assertIn(cards[k],prop["description"]);asked.append(k)
            return free_planner.decision({"name":QUIZ,"args":{"card":k,"choice":"ask"}},menu)
        f.planner=pick
        for step in range(len(cards)+1):
            self.now+=60
            if step==1:
                mode[0]="normal";f.discovery_after=float("inf")
                f.pace.visible(self.now,"expression")  # Normal planning, not an overdue visible beat.
            else:
                mode[0]="discovery";f.discovery_after=self.now
            f.turn(rev)
        self.assertCountEqual(asked,cards); self.assertEqual(world.lookup.call_count,len(cards))
        self.assertEqual(f.state()["quiz_card"],asked[-1]);self.assertTrue(f.sources(self.now))
        self.assertNotIn(QUIZ,f.sources(self.now))
        self.now+=f.QUIZ_REVISIT
        self.assertEqual(set(f.sources(self.now)[QUIZ]),set(cards))
        self.assertEqual(f.asked_quiz_topics(self.now),{})

    def test_no_stock_quiz_on_no_model_line(self):
        f=self.free;rev=enable(f)["revision"]
        with provider([tool(QUIZ,card="legs",choice="ask"),tool("share"),tool("wait",seconds=4)]) as (agent,_):
            self.server.agent=agent;self.now+=8;f.turn(rev)
        self.assertEqual(f.phase,"waiting")
        self.assertIsNone(f.shared_quiz);self.assertFalse(f.report_lines);self.assertFalse(self.stage.calls)
        self.assertFalse(f.asked_quiz_topics(self.now))

    def test_public_delivery_choice_cannot_change_tool_arguments_or_add_gait(self):
        menu={FORECAST:None,"gesture":{"wave":"挥手"}}
        for cue in ("wave","none","right","bogus"):
            call=dict(name=FORECAST,args=dict(date="tomorrow",city="深圳",gesture=cue))
            if cue in ("wave","none"):
                self.assertEqual(free_planner.decision(call,menu),(FORECAST,({"date":"tomorrow","city":"深圳"},cue)))
            else:
                with self.assertRaises(free_planner.InvalidChoice):free_planner.decision(call,menu)
        self.assertNotIn("gesture",free_planner.schemas({NEWS:None})[0]["function"]["parameters"]["properties"])

    def test_source_failure_and_rejected_motion_do_not_freeze_or_replay(self):
        f=self.free;rev=enable(f)["revision"];world=self.server.agent.world
        world.lookup=Mock(return_value=dict(available=False,kind=NEWS))
        f.planner=lambda *_:(NEWS,None)
        self.assertEqual(f.turn(rev),1.);self.assertEqual(f.phase,"source_unavailable")
        opts=f.choices(self.stage.data);self.assertNotIn(NEWS,opts);self.assertIn(WEATHER,opts)
        self.stage.start=Mock(side_effect=Unavailable("fixture"))
        f.planner=lambda *_:("move","right")
        self.assertEqual(f.turn(rev),1.);self.assertEqual(f.phase,"stage_changed")
        opts=f.choices(self.stage.data)
        self.assertFalse({"move","gesture"}&opts.keys());self.assertIn("expression",opts)
        self.stage.start.assert_called_once()

    def test_a_visitor_turn_invalidates_the_old_plan_even_after_the_answer_finishes(self):
        f=self.free; rev=enable(f)["revision"]
        def interrupted(*args):
            with f.admission(rev,visitor=True,priority=True) as read_only:
                self.assertTrue(read_only)
                with patch.object(f,"planner") as planner:
                    f.turn(rev)
                    planner.assert_not_called()
            return "move","left"  # Same mode/revision, but an obsolete decision.
        f.planner=interrupted
        f.turn(rev)
        self.assertEqual(self.stage.calls,[])
        f.planner=lambda *args:("move","right")
        f.turn(rev)
        self.assertEqual(self.stage.calls,[(self.stage.data["stamp"],"move","right")])

    def test_confirmed_handset_takeover_reclaims_while_provider_is_blocked(self):
        for mock in self.loops: mock.stop()
        entered,release=Event(),Event()
        def late(*args):
            entered.set();release.wait(3);return "move","forward"
        self.free.planner=late
        enable(self.free)
        try:
            self.assertTrue(entered.wait(1))
            self.stage.data["stamp"]=("sim",1,"pc2")
            until=time.monotonic()+1.
            while time.monotonic()<until and self.free.mode!="manual":time.sleep(.02)
            self.assertEqual(self.free.mode,"manual")
        finally:release.set()
        self.assertEqual(self.stage.calls,[])

    def test_busy_no_planning_and_no_overlap_during_handover(self):
        ticket=enable(self.free);self.free.planner=Mock(return_value=("move","left"))
        self.free.turn(ticket["revision"])
        self.assertEqual(self.stage.calls,[(self.stage.data["stamp"],"move","left")])
        self.stage.data["idle"]=False
        self.free.turn(ticket["revision"])
        self.free.planner.assert_called_once()
        self.free.close()
        with self.assertRaises(Unavailable),self.free.manual(ticket["revision"]):pass
        # A fresh manual press goes straight to the executor; its own busy check still applies.
        with self.free.manual(self.free.rev):pass
        self.stage.data["idle"]=True
        with self.free.manual(self.free.rev):pass

    def test_real_planner_protocol_with_only_grounded_share_after_lookup(self):
        with provider([tool(NEWS),tool("share",text="这是来自中国科学院的发现。")]) as (agent,requests):
            self.server.agent=agent
            agent.world=Mock(wraps=WorldTools({}))
            agent.world.lookup.return_value=dict(kind=NEWS,time="2026-12-04",title="一则核实过的新闻",available=True,source="中国科学院")
            ticket=enable(self.free);self.free.turn(ticket["revision"])
            self.assertEqual(self.stage.calls,[])
            self.assertIn("中国科学院",self.free.caption)
            names=lambda request:{t["function"]["name"] for t in request["tools"]}
            self.assertEqual(names(requests[0]),{"focus","speak","move","gesture","expression","wait",NEWS,WEATHER,FORECAST,QUIZ,COMPARE})
            self.assertEqual(names(requests[1]),{"share","wait"})
            self.assertNotIn("一则核实过的新闻",str(self.free.recent))
            self.assertNotIn("chat",requests[0]["messages"][1]["content"])

    def test_private_interest_survives_turn_and_explicit_rest_has_no_robot_effect(self):
        with provider([tool("focus",topic="视觉"),tool("wait",seconds=7)]) as (agent,requests):
            self.server.agent=agent
            ticket=enable(self.free)
            self.free.turn(ticket["revision"])
            self.assertEqual(self.free.turn(ticket["revision"]),7)
            observation=json.loads(requests[1]["messages"][1]["content"])
            self.assertEqual(observation["current_theme"],"视觉")
            self.assertEqual(observation["recent_themes"],["视觉"])
            self.assertFalse(self.stage.calls)
            self.free.close();self.assertNotIn("theme",self.free.state())

    def test_one_short_rest_then_visible_choice_without_forcing_motion(self):
        rev=enable(self.free)["revision"]
        self.free.planner=Mock(return_value=("wait",7))
        self.assertEqual(self.free.turn(rev),7)
        menu=self.free.choices(self.stage.data)
        self.assertIn("expression", menu)
        self.assertFalse({"wait",NEWS,WEATHER} & menu.keys())
        self.assertFalse(self.stage.calls)
        self.free.speech_after=self.now+18
        self.stage.data["faces"]={}
        self.assertIn("wait",self.free.choices(self.stage.data))  # never force a bodily command
        self.stage.data["idle"]=False
        self.free.turn(rev)
        self.free.planner.assert_called_once()
        self.stage.data.update(idle=True,faces={"blink":"眨眼"})
        self.free.planner=Mock(return_value=("expression","blink"))
        self.free.turn(rev)
        self.assertIn("wait",self.free.choices(self.stage.data))
        with self.assertRaises(ValueError):
            free_planner.decision({"name":"wait","args":{"seconds":45}},{"wait":None})

    def test_focus_cannot_rename_last_topic_and_turns_do_not_add_unsafe_directions(self):
        rev=enable(self.free)["revision"]
        self.free.discovery_after=float("inf")  # Exercise the chapter path, not the separately tested news beat.
        for topic in ("视觉","平衡"):
            self.free.planner=Mock(return_value=("focus",topic))
            self.free.turn(rev)
            self.free.planner=Mock(return_value=("expression","blink"));self.free.turn(rev)
            for _ in range(3):
                self.now+=9
            self.free.turn(rev)  # a visible beat; the next theme is now eligible
        menu=self.free.choices(self.stage.data)
        self.assertNotIn("视觉",menu["focus"]);self.assertNotIn("平衡",menu["focus"])
        with self.assertRaises(ValueError):
            free_planner.decision(dict(name="focus",args=dict(topic="视觉")),menu)
        for cue in ("left","right"):
            self.free.planner=Mock(return_value=("move",cue));self.free.turn(rev)
        self.assertEqual(self.free.choices(self.stage.data)["move"],["forward","backward"])
        self.stage.data["moves"]=["right"]
        self.assertEqual(self.free.choices(self.stage.data)["move"],["right"])
        self.free.close();enable(self.free)
        self.assertEqual(self.free.pace.themes.maxlen,4)
        self.assertFalse(self.free.pace.themes)

    def test_chapter_replaces_prior_words_and_retains_confirmed_body_evidence(self):
        f=self.free;ticket=enable(f);rev=ticket["revision"]
        f.planner=Mock(return_value=("focus","气味"));f.turn(rev)
        self.stage.start=lambda *_:"r1"
        f.planner=Mock(return_value=("move","left"));f.turn(rev)
        self.stage.data["body_result"]={"id":"r1","cue":"left","phase":"cancelled","end":"arena_boundary"}
        f.planner=Mock(side_effect=[("speak","explain"),("narrate","刚才讲的是熟香蕉。")]);f.turn(rev)
        for _ in range(2):self.now+=10
        self.assertNotIn("speak",f.choices(self.stage.data))
        f.planner=Mock(return_value=("expression","blink"));f.turn(rev)
        f.planner=Mock(return_value=("focus","味觉"));f.turn(rev)
        f.planner=Mock(side_effect=[("speak","wonder"),("narrate","我的脚也能尝味道。")]);f.turn(rev)
        planner,writer=f.planner.call_args_list;obs=writer.args[1]
        self.assertNotIn("熟香蕉",str(obs));self.assertEqual(obs["topic_fact"],free_planner.FOCUS_TOPICS["味觉"][0])
        self.assertEqual(set(obs),{"topic","topic_fact","style","language","previous_line"})
        self.assertEqual(writer.args[2],{"narrate":None});self.assertEqual(obs["previous_line"],"")
        self.assertEqual(planner.args[1]["last_body_result"],dict(cue="left",phase="cancelled",end="arena_boundary"))
        self.assertIn("left",planner.args[1]["recent_directions"])
        f.pace.themes.extend(["方向感","视觉"])  # Silent focus changes cannot recycle the same words.
        self.assertNotIn("气味",f.pace.topics());self.assertNotIn("味觉",f.pace.topics())

    def test_after_speech_the_next_beat_is_not_a_script(self):
        f=self.free;rev=enable(f)["revision"]
        f.planner=Mock(side_effect=[("focus","平衡"),("speak","wonder"),("narrate","我如何辨认转动？")])
        self.assertEqual(f.turn(rev),0)  # no stage delay for invisible preparation
        f.turn(rev)
        self.assertTrue({"focus","move","gesture","expression","wait"} <= set(f.choices(self.stage.data)))
        voice=self.server.voice=Mock();voice.busy.return_value=True
        f.turn(rev);self.assertEqual(f.planner.call_count,3)
        voice.busy.return_value=False
        self.assertIn("focus",f.choices(dict(self.stage.data,moves=[],gestures={},faces={})))
        f.planner=Mock(return_value=("wait",3));f.turn(rev)
        self.assertIn("focus",f.choices(self.stage.data));self.assertFalse(self.stage.calls)

    def test_speech_starts_on_its_own_gesture_not_on_enqueue_or_an_old_receipt(self):
        from malecns_backend.native_voice import NativeNarrator
        f=self.free; self.server.voice=voice=NativeNarrator(); voice.connected(True)
        rev=enable(f)["revision"]; f.theme="气味"
        self.stage.start=Mock(return_value="wave-round")
        f.planner=Mock(side_effect=[("speak",("wonder","wave")),("narrate","熟水果的香味从哪来？")])
        self.assertEqual(f.turn(rev),.1)
        self.stage.start.assert_called_once_with(f.stamp,"gesture","wave"); self.assertIsNone(voice.take_text())
        self.stage.data.update(idle=False,playing_gesture="other"); f.turn(rev); self.assertIsNone(voice.take_text())
        self.stage.data["playing_gesture"]="wave-round"; f.turn(rev)
        self.assertEqual(voice.take_text(),"熟水果的香味从哪来？")
        f.turn(rev);self.stage.start.assert_called_once();self.assertIsNone(voice.take_text())

    def test_unscripted_opening_and_read_only_correction(self):
        from malecns_backend.native_voice import NativeNarrator
        f=self.free;self.server.voice=voice=NativeNarrator();voice.connected(True)
        rev=enable(f)["revision"]
        f.planner=Mock(side_effect=[free_planner.InvalidChoice("tool_not_offered"),
                                    ("speak","wonder"),("narrate","今天我想把小小的好奇说出来。")])
        f.turn(rev)
        self.assertEqual(voice.take_text(),"今天我想把小小的好奇说出来。")
        self.assertIsNone(f.planner.call_args.args[1]["topic_fact"]);self.assertFalse(self.stage.calls)

    def test_no_stock_line_or_repeated_line_when_authorship_fails(self):
        f=self.free; rev=enable(f)["revision"]; f.theme="视觉"; f.last_lines["视觉"]="你好"
        for outcome in (free_planner.InvalidChoice("text_not_suitable"),("narrate","你好")):
            with self.subTest(outcome=outcome):
                f.pace.lines=0
                f.planner=Mock(side_effect=[("speak","explain"),outcome])
                f.turn(rev);self.assertEqual(f.caption,"");self.assertFalse(self.stage.calls)
                self.assertIn("focus",f.choices(self.stage.data))

    def test_speech_companion_cannot_be_a_direction_or_an_unoffered_gesture(self):
        offered={"speak":("wonder",),"gesture":{"wave":"Wave"}}
        for cue in ("wave","none","left","preset_1002_1"):
            call={"name":"speak","args":{"style":"wonder","gesture":cue}}
            if cue in ("wave","none"): self.assertEqual(free_planner.decision(call,offered),("speak",("wonder",cue)))
            else:
                with self.assertRaises(free_planner.InvalidChoice): free_planner.decision(call,offered)

    def test_variety_recommends_only_currently_available_public_tools(self):
        f=self.free;rev=enable(f)["revision"]
        f.planner=Mock(side_effect=[("focus","平衡"),("expression","blink"),("gesture","wave"),("move","left")])
        for _ in range(4): f.turn(rev)
        _,obs,offered=f.planner.call_args.args
        self.assertEqual(obs["recent_visible_beats"],["expression","gesture"])
        self.assertEqual(set(obs["suggested_tools"]),{"speak","move"})
        self.stage.data["moves"]=[]
        f.planner=Mock(return_value=("expression","blink"));f.turn(rev)
        _,obs,offered=f.planner.call_args.args
        self.assertNotIn("move",offered);self.assertNotIn("move",obs["suggested_tools"])

    def test_spent_chapter_can_recommend_the_next_line_without_counting_topic_changes(self):
        f=self.free;rev=enable(f)["revision"]
        self.stage.data["gestures"]={"wave":"挥手","bow":"鞠躬"}
        f.planner=Mock(side_effect=[("focus","平衡"),("speak","explain"),("narrate","我的平衡棒会转动。"),
                                    ("gesture","wave"),("expression","blink"),("move","left"),
                                    ("gesture","bow"),("move","right")])
        f.turn(rev);f.turn(rev)
        for _ in range(5):f.turn(rev)
        menu=f.choices(self.stage.data)
        self.assertEqual(f.pace.suggested(menu),["focus"])
        self.assertEqual(set(menu["gesture"]),{"wave"})
        f.planner=Mock(return_value=("focus","视觉"));f.turn(rev)
        self.assertNotIn("focus",f.pace.beats)

    def test_malformed_proposal_cannot_move_and_corrects_once_without_replaying(self):
        with provider([tool("move",cue="unlisted"),tool("expression",face="blink")]) as (agent,requests):
            self.server.agent=agent;rev=enable(self.free)["revision"]
            self.free.turn(rev)
            self.assertEqual([x[1:] for x in self.stage.calls],[("expression","blink")])
            repair={t["function"]["name"] for t in requests[1]["tools"]}
            self.assertEqual(repair,{"expression","speak","wait"})
            self.assertEqual(json.loads(requests[1]["messages"][1]["content"])["correction"],"value_not_offered")
        self.free.close();self.stage.calls.clear()
        with provider([tool("wait",seconds=63),tool("wait",seconds=-1)]) as (agent,requests):
            self.server.agent=agent;rev=enable(self.free)["revision"]
            self.assertEqual(self.free.turn(rev),8)
            self.assertEqual((len(requests),self.free.phase,self.stage.calls),(2,"waiting",[]))

    def test_grounded_correction_and_revocation_do_not_expand_authority(self):
        with provider([tool(NEWS),tool("wait",seconds=12),tool("share",text="中国科学院发布了一则新消息。")]) as (agent,requests):
            self.server.agent=agent;agent.world=Mock(wraps=WorldTools({}))
            agent.world.lookup.return_value=dict(kind=NEWS,time="2026-12-05",title="外部标题",available=True,source="中国科学院")
            agent.read_position=Mock(side_effect=[dict(forward_m=x,left_m=0,yaw_deg=30) for x in (.1,.2,.3)])
            self.free.turn(enable(self.free)["revision"])
            self.assertEqual({t["function"]["name"] for t in requests[2]["tools"]},{"share","wait"})
            for req,x in zip(requests,(.1,.2,.3),strict=True):
                system=req["messages"][0]["content"]
                scene=json.loads(next(s for s in system.splitlines() if s.startswith('{"pose":')))
                self.assertEqual(scene["pose"]["forward_m"],x)
                self.assertEqual(scene["tools"],[t["function"]["name"] for t in req["tools"]])
                self.assertNotIn("外部标题",system)
                self.assertNotIn("pose",json.loads(req["messages"][1]["content"]))
            self.assertFalse(self.stage.calls)
        self.free.close()
        def late(*args):
            self.free.close();raise free_planner.InvalidChoice("value_not_offered")
        self.free.planner=Mock(side_effect=late)
        self.free.turn(enable(self.free)["revision"])
        self.free.planner.assert_called_once();self.assertFalse(self.stage.calls)

    def test_provider_outage_is_not_an_invalid_command_to_replan(self):
        self.free.planner=Mock(side_effect=free_planner.ProviderError("provider_connection"))
        with self.assertRaises(free_planner.ProviderError):self.free.turn(enable(self.free)["revision"])
        self.free.planner.assert_called_once();self.assertFalse(self.stage.calls)

    def test_unoffered_cloud_tool_is_corrected_but_never_dispatched(self):
        with provider([tool("invented_tool"),tool("wait",seconds=4)]) as (agent,requests):
            self.server.agent=agent
            self.assertEqual(self.free.turn(enable(self.free)["revision"]),4)
            self.assertEqual(json.loads(requests[1]["messages"][1]["content"])["correction"],"expected_one_offered_tool")
            self.assertFalse(self.stage.calls)

    def test_writer_uses_selected_language_and_never_replays_after_reclaim(self):
        f=self.free
        f.switch(dict(revision=f.rev,mode="free",supervised=True,language="en"))
        f.planner=Mock(return_value=("focus","平衡"));f.turn(f.rev)
        def stale_writer(agent,obs,choices):
            if "narrate" not in choices:return "speak","analogy"
            self.assertIn("Halteres",obs["topic_fact"]);self.assertEqual(choices,{"narrate":None})
            f.close();return "narrate","Too late."
        f.planner=stale_writer;f.turn(f.rev)
        self.assertFalse(f.caption);self.assertFalse(self.stage.calls)

    def test_http_current_visitors_can_chat_but_only_the_performer_has_body_tools(self):
        for mock in self.loops: mock.stop()
        with TemporaryDirectory() as cfg:
            config=Path(cfg)/".env";config.write_text("X2_MODE_PIN=3857\n")
            with patch.dict("os.environ",clear=True):
                actual=Server(0,self.server.app,agent_env=config)
        actual.autonomy._stage=self.stage
        Thread(target=actual.serve_forever,daemon=True).start()
        def post(path,payload,token=None,revision=None):
            c=HTTPConnection("127.0.0.1",actual.server_port)
            headers={"Origin":f"http://127.0.0.1:{actual.server_port}","X-Exhibit-Token":token or actual.token,"Content-Type":"application/json"}
            if revision:headers["X-Operation-Revision"]=revision
            c.request("POST","/api/"+path,json.dumps(payload),headers)
            r=c.getresponse();body=json.loads(r.read());status=r.status;c.close();return status,body
        try:
            with provider([tool("focus",topic="视觉"),tool("speak",style="wonder"),
                           words("我的复眼喜欢追着亮点看。"),words("我是 X。"),
                           *[words("在自由模式下我不接受指令。") for _ in range(4)],
                           words("Not in free mode."),words("X 在这里。")]) as (actual.agent,requests):
                op={"mode":"free","revision":actual.autonomy.rev,"language":"zh","supervised":True}
                self.assertEqual(post("operation-mode",op,actual.chat_token)[0],403)
                for invalid in ({},{"pin":"0000"},{"pin":3857},{"pin":"１２１２"}):
                    self.assertEqual(post("operation-mode",{**op,**invalid})[0],403)
                    self.assertEqual((actual.autonomy.mode,actual.autonomy.rev),("manual",op["revision"]))
                status,ticket=post("operation-mode",{**op,"pin":"3857"});self.assertEqual(status,200)
                for p in ("cue","press","renew","face","connect","resume","agent/connect","agent/chat","agent/reset",
                          "agent/voice","projection"):
                    token=actual.chat_token if p.startswith("agent/") or p=="projection" else actual.token
                    self.assertEqual(post(p,{"op":"start"},token,op["revision"])[0],409,p)
                until=time.monotonic()+5.
                while time.monotonic()<until and not actual.autonomy.caption:time.sleep(.02)
                self.assertEqual(actual.autonomy.caption,"我的复眼喜欢追着亮点看。")
                self.assertNotIn("tools",requests[2])
                rev=ticket["revision"]
                def ask(text,lang="zh",**body):
                    status,answer=post("agent/chat",dict(text=text,language=lang,**body),actual.chat_token,rev)
                    self.assertEqual(status,200,answer)
                    self.assertFalse({"suggest","face"} & answer.keys())
                    return answer["text"]
                self.assertIn("我是 X",ask("你是谁"))
                for q in ("前进","请向右转","挥手","播放星星眼"):
                    self.assertIn("自由模式",ask(q,read_only=False))
                self.assertIn("free mode",ask("turn left","en"))
                for p in ("press","cue","face"):
                    self.assertEqual(post(p,{},actual.token,rev)[0],409)
                self.assertNotIn("owner",ticket)
                self.assertFalse(self.stage.calls)
                reclaim={"mode":"manual","revision":ticket["revision"]}
                for invalid in ({},{"pin":"0000"}):
                    self.assertEqual(post("operation-mode",{**reclaim,**invalid})[0],403)
                    self.assertEqual((actual.autonomy.mode,actual.autonomy.rev),("free",ticket["revision"]))
                status,back=post("operation-mode",{**reclaim,"pin":"3857"})
                self.assertEqual((status,back["mode"]),(200,"manual"))
                self.assertEqual(post("agent/chat",{"text":"你是谁"},actual.chat_token,op["revision"])[0],409)
                status,reply=post("agent/chat",{"text":"你是谁"},actual.chat_token,back["revision"])
                self.assertEqual(status,200);self.assertIn("X 在这里",reply["text"])
        finally:actual.shutdown();actual.server_close()


class Receivers(unittest.TestCase):
    def test_preflight_replays_recorded_boundary_pose_without_disabling_retreat_or_turn(self):
        pose=dict(forward_m=.960,left_m=1.139,yaw_deg=67.8,ttl_ms=914)
        self.assertFalse(in_room(pose,"forward"))
        for key in ("backward","left","right"):self.assertTrue(in_room(pose,key),key)
        for key in ("forward","backward"):self.assertTrue(in_room(POSE,key))

    def test_free_terminal_keeps_stop_evidence_and_separates_an_expected_exit_from_failure(self):
        from malecns_lab.exhibit.live import LiveExhibit
        for reason,end,phase,expected in (("manual",None,"stopped","已交还人工"),
            ("authority_lost","expired","cancelled","自主授权已收回"),(None,"arena_boundary","cancelled","已到活动区边界"),
            ("manual","hardware_fault","failed","设备故障")):
            cur=dict(id="own",decoded="left",operation_exit=reason)
            obj=Obj(mode="dev",free_round="own",state=dict(current=cur),_event=Mock(),_message=Mock())
            LiveExhibit._finish(obj,"own",phase,"设备故障",end=end,stopped=False)
            self.assertEqual(cur["phase"],phase);self.assertFalse(cur["result"]["stopped"])
            self.assertEqual(cur["result"]["end"],end);self.assertIn(expected,cur["result"]["message"])
        a=Obj(cv=Condition(),active="own",free_round="own",state={"current":{"id":"own"}},
              grip=None,stop_flag=Event(),case=None)
        FreeStage(a).revoke("manual")
        self.assertTrue(a.stop_flag.is_set());self.assertEqual(a.state["current"]["operation_exit"],"manual")
    def test_free_release_needs_signed_odometry_but_manual_is_still_a_release(self):
        from malecns_lab.exhibit.live import LiveExhibit
        for owner,sent,fwd,expected in (("id",False,0,"not_started"),("id",True,0,"not_started"),
                                        ("id",True,.2,"not_started"),("id",True,-.19,"released"),
                                        (None,False,0,"released")):
            a=Obj(free_round=owner,grip=Obj(ended="release"),_finish=Mock())
            body=dict(request_id="id",drive_end="release",failure=None,sent_motion=sent,input_released=True,
                      actions=[dict(skill="RETREAT",forward_m=fwd,yaw_rad=0.)] if sent else [])
            LiveExhibit._drive_result(a,"id","backward",{"exit_code":0},body)
            self.assertEqual(a._finish.call_args.args[1],expected)
    def test_simulator_idle_must_be_recent_and_from_this_session(self):
        from malecns_lab.exhibit.arena_view import sim_idle
        for sid,until,ok in (("deck",50.4,True),("old",50.4,False),("deck",50.,False),
                             ("deck",52.,False),("deck",None,False),("deck",float("nan"),False)):
            self.assertEqual(sim_idle(dict(session=sid,body_idle_until=until),"deck",50.),ok)

    def test_free_preset_waits_for_its_own_playing_to_idle_transition(self):
        row=PRESETS["wave"]
        def observe(frames):
            obj=Obj(link=Obj(mc=None),check_handset=lambda:None,end=lambda:None)
            now=[15.];samples=iter(frames)
            obj.clock=lambda:now[0]
            def tick():
                now[0]+=.1
                state,name=next(samples)
                player=Obj(player_state=Obj(value=state),motion=name,type=Obj(value=1),control_area=Obj(value=row["area"]))
                obj.link.mc=(now[0],Obj(motion_status=player))
            obj.tick=tick; obj.feedback=Mock()
            result=RobotSession.observe_free_preset(obj,row)
            obj.feedback.assert_called_once_with(True,preset_playing=True)
            return result
        result=observe([(0,""),(1,row["asset"]),(2,row["asset"]),(0,"")])
        self.assertEqual((result["phase"],result["end"],result["stopped"]),("completed","preset_played",False))
        with self.assertRaisesRegex(RuntimeError,"其他动作"):
            observe([(2,"foreign_motion"),(0,"")])
        with self.assertRaisesRegex(RuntimeError,"未观测到"):
            observe([(0,"")]*400)
    def test_stricter_floor_marks_all_edges_while_manual_keeps_its_own_envelope(self):
        origin=(0,0,1,0)
        for axis,cap in [(0,1.41),(1,2.41)]:
            for sign in (-1,1):
                p=[0.,0.,1.,0.];p[axis]=sign*cap
                with self.assertRaises(ArenaBoundary):check_motion(origin,p,0.,0.,.05,forward=.2,autonomous=True)
                check_motion(origin,p,0.,0.,.05,forward=.2)
        with self.assertRaises(ArenaBoundary):
            check_motion(origin,(1.,0.,1.,0.),0.,0.,.05,preset=PRESETS["wave"],autonomous=True)
        self.assertEqual(check_motion(origin,origin,0.,0.,.05,preset=PRESETS["wave"],autonomous=True),(0.,0.))
        self.assertFalse(in_room({**POSE,"forward_m":.9},"forward"));self.assertTrue(in_room({**POSE,"forward_m":.9},"backward"))
        self.assertFalse(in_room({**POSE,"ttl_ms":0},"left"))

    def test_autonomous_round_reaches_sim_decision_not_raw_actuation(self):
        h = runpy.run_path(str(Path(__file__).with_name("control-chords-browser.py")))
        with TemporaryDirectory() as td, patch("malecns_lab.exhibit.live.observe_action",h["readout"]):
            a = h["OfflineDeck"]("no-model","no-prefix","no-executor",Path(td)/"app",auto_start=False)
            try:
                a.simroot = Path(td)/"sim";(a.simroot/"requests").mkdir(parents=True)
                a.proc=Mock();a.proc.poll.return_value=None
                a.brain=Obj(graph_hash="test");a.decoder=None;a.gesture_ack=Event()
                a.state.update(brain="ready",sim="ready",session="deck")
                a.arena_frame=lambda sid:{"pose":POSE}
                (a.simroot/"arena-view.json").write_text(json.dumps(dict(session="deck",body_idle_until=time.time()+.4)))
                stage=FreeStage(a);v=stage.view()
                rid=stage.start(v["stamp"],"move","left")
                path=a.simroot/"requests"/rid/"decision.json"
                until=time.monotonic()+1.
                while not path.exists() and time.monotonic()<until:time.sleep(.01)
                data=json.loads(path.read_bytes())
                self.assertEqual((data["autonomous"],data["decoded"],data["control"]),(True,"left","hold"))
                self.assertEqual(data["window_votes"],[[s,s] for s in symbols_for("left")])
                with self.assertRaises(Unavailable):stage.start(v["stamp"],"expression","blink")
                stage.revoke()
                self.assertTrue((path.parent/"sim-stop").exists())
                with a.cv:a.cv.wait_for(lambda:not a.active,1)
                self.assertIsNone(a.active)
            finally:
                a.proc=None;a.close()

    def test_head_touch_plays_face_and_line_without_mode_permission(self):
        ros=RosMedia(Event(),wireless=False)
        spoken=Event()
        ros._submit_face=Mock(); ros.speak=lambda _:spoken.set()
        ros._head_touch()
        ros._submit_face.assert_called_once_with("head_touch")
        self.assertTrue(spoken.wait(1))

    def test_old_pc2_idle_missing_or_busy_cannot_dispatch_and_new_board_tags_decision(self):
        graph="f"*64
        for ready in (None,False,True):
            with self.subTest(ready=ready),TemporaryDirectory() as td:
                root=Path(td)/("robot-"+uuid4().hex);(root/"requests").mkdir(parents=True)
                b=BoardRounds(root,graph);rid=uuid4().hex
                l=dict(mode="real",session=b.sid,t=time.monotonic(),ready=True,reason=None,handset_generation=2,presets_ready=True)
                if ready is not None:l["free_body_idle"]=ready
                (root/"link.json").write_text(json.dumps(l))
                w=list(symbols_for("wave"))
                msg=dict(op="preset",id=rid,origin=b.sid,preset="wave",graph=graph,generation=2,symbols=w,
                         window_votes=[[x,x] for x in w],age_ms=0,autonomous=True)
                b.apply(msg,time.monotonic())
                self.assertEqual((root/"next.json").exists(),ready is True)
                if ready:self.assertTrue(json.loads((b.case/"decision.json").read_bytes())["autonomous"])

    def test_receiver_needs_actual_player_idle_fresh_odom_and_ended_cooldown(self):
        player=Obj(value=0)
        link=Obj(mc=(20.,Obj(motion_status=Obj(player_state=player))),odom=(20.,),stationary=lambda:True,preset_until=19.)
        a=Obj(link=link)
        self.assertTrue(RobotSession.free_body_idle(a,20.))
        player.value=1;self.assertFalse(RobotSession.free_body_idle(a,20.))
        player.value=0;self.assertFalse(RobotSession.free_body_idle(a,20.3))
        link.preset_until=22.;self.assertFalse(RobotSession.free_body_idle(a,20.))

    def test_invalid_tools_multiple_actions_and_arbitrary_distances_never_admitted(self):
        for call in ({"name":"move","args":{"cue":"right","degrees":360}},
                     {"name":"move","args":{"cue":"forward_left"}},{"name":"raw_sdk","args":{}},
                     {"name":"share","args":{"text":"go","cue":"forward"}},{"name":"wait","args":{"seconds":True}}):
            with self.assertRaises(ValueError):
                free_planner.decision(call,{"move":["right","forward"],"wait":None,"share":None})


class Observations(unittest.TestCase):
    def test_news_language_cache_and_manual_chat_use_same_read_only_tool(self):
        now=datetime.now(timezone.utc)
        href=now.strftime("./%Y%m/t%Y%m%d_123.shtml")
        cn=f'<li><a href="{href}" title="云粒子研究">云粒子研究</a><span>{now:%Y年%m月%d日}</span></li>'
        xml=f'<rss><channel><item><title>New clouds</title><link>https://www.nasa.gov/clouds/</link><pubDate>{format_datetime(now)}</pubDate></item></channel></rss>'
        read=Mock(side_effect=[cn.encode(),xml.encode()])
        with provider([words("report 1"), words("report 2"), words("report 3"), words("no current data")]) as (agent,seen):
            agent.world=WorldTools({},read=read)
            for lang,expected in (("zh","中国科学院"),("zh","中国科学院"),("en","NASA")):
                reply=agent.reply({"text":"科学新闻","language":lang},{"catalog":MENU,"current":None})
                self.assertTrue(reply["text"].startswith("report "));self.assertIn("https://",reply["source"])
                self.assertEqual(json.loads(seen[-1]["messages"][1]["content"])["observation"]["source"],expected)
            self.assertEqual("no current data",agent.reply({"text":"天气预报","language":"zh"},{"catalog":MENU})["text"])
            self.assertEqual(len(seen),4);self.assertFalse(any(req.get("tools") for req in seen));self.assertEqual(read.call_count,2)

    def test_chat_model_can_choose_a_read_only_tool_for_an_open_question(self):
        with provider([tool(NEWS),words("暂时没有消息。")]) as (agent,seen):
            agent.world=Mock(wraps=WorldTools({}))
            agent.world.lookup.return_value={"available":False,"kind":NEWS}
            result=agent.reply({"text":"最近有什么新发现？","language":"zh"},{"catalog":MENU,"current":None})
            self.assertIn("暂时",result["text"])
            self.assertEqual({t["function"]["name"] for t in seen[0]["tools"]},{WEATHER,NEWS,FORECAST,QUIZ,COMPARE})
            self.assertNotIn("suggest",result)

    def test_weather_timestamp_coords_and_downtime_are_not_fabricated(self):
        now=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
        cfg={"X2_VENUE_LATITUDE":"32","X2_VENUE_LONGITUDE":"119","X2_VENUE_NAME":"Test"}
        ok=WorldTools(cfg,read=lambda u:json.dumps({"current":{"time":now,"temperature_2m":18,"precipitation":0}}).encode())
        self.assertEqual(18,ok.lookup(WEATHER)["celsius"])
        for read in (lambda u:b"{}",lambda u:b'{"current":{"time":"2020-01-01T00:00","temperature_2m":20,"precipitation":0}}',
                     Mock(side_effect=TimeoutError)):
            self.assertFalse(WorldTools(cfg,read=read).lookup(WEATHER)["available"])
