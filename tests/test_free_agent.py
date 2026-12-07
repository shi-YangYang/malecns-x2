"""Autonomous ownership, shared web observations and receiver constraints. No cloud, ROS or hardware."""
from contextlib import ExitStack
from datetime import datetime, timezone
from email.utils import format_datetime
from http.client import HTTPConnection
import json
import runpy
import socket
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
from malecns_lab.exhibit.live import Unavailable
from malecns_lab.exhibit.media import VERSION, serve_media
from malecns_lab.exhibit.media_ros import RosMedia
from malecns_lab.exhibit.pc2_board import BoardRounds
from malecns_lab.exhibit.pc2_wire import send, receive
from malecns_lab.exhibit.robot_session import RobotSession
from malecns_lab.exhibit.world_tools import WorldTools, WEATHER, NEWS
from pip_provider_fixture import provider, tool, words

POSE = dict(forward_m=0.,left_m=0.,yaw_deg=0.,ttl_ms=500)


class Stage:
    def __init__(self):
        self.data=dict(stamp=("sim",0,"pc2"),live=True,idle=True,pose=POSE,phase=None,
                       moves=["forward","backward","left","right"],gestures={"wave":"挥手"},faces={"blink":"眨眼"})
        self.calls=[]
    def view(self): return self.data.copy()
    def start(self,*args): self.calls.append(args)
    def revoke(self,reason=None): pass
    def touch_gate(self,*args): return True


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
        with self.assertRaises(Unavailable):self.free.lease({"revision":ticket["revision"],"owner":"wrong"})
        self.free.lease({"revision":ticket["revision"],"owner":ticket["owner"]})
        self.free.switch(dict(revision=ticket["revision"],mode="manual"))
        for stale in (old,ticket["revision"],None):
            with self.assertRaises(Unavailable),self.free.manual(stale):pass
        with self.free.manual(self.free.rev): pass

    def test_profile_handoff_keeps_open_walk_if_pose_changes_while_claiming(self):
        app = self.server.app
        app.state.update(session="sim", walking_mode="open", walking_revision=3)
        app.walk_ticket = "existing"
        request = dict(profile="autonomous", language="zh", revision=self.free.rev, session="sim",
                       walking_revision=3, confirmed=True)
        gates = []
        def gate(stamp, rev, block):
            gates.append(block)
            self.stage.data["pose"] = {**POSE, "forward_m":3.}
            return True
        self.stage.touch_gate = gate
        with self.assertRaisesRegex(Unavailable, "请先将机器人移回标定区"):
            self.free.select_profile(request)
        self.assertEqual(gates, [True, False])
        self.assertEqual((self.free.rev, self.free.mode, app.state["walking_mode"], app.walk_ticket),
                         (request["revision"], "manual", "open", "existing"))
        self.assertFalse(self.stage.calls)

    def test_stale_profile_and_stale_pose_are_not_an_outside_arena_error(self):
        app = self.server.app
        app.state.update(session="sim", walking_mode="open", walking_revision=3)
        request = dict(profile="autonomous", language="en", revision=self.free.rev, session="sim",
                       walking_revision=2, confirmed=True)
        self.stage.touch_gate = Mock()
        with self.assertRaisesRegex(Unavailable, "重新进入设置"):
            self.free.select_profile(request)
        self.stage.data["pose"] = {**POSE, "ttl_ms":0}
        with self.assertRaisesRegex(Unavailable, "定位"):
            self.free.select_profile({**request,"walking_revision":3})
        self.stage.touch_gate.assert_not_called()

    def test_completion_after_reclaim_is_never_applied(self):
        ticket=enable(self.free)
        def delayed(*args):
            self.free.close()
            enable(self.free)
            return "move","forward"
        self.free.planner=delayed
        self.free.turn(ticket["revision"])
        self.assertEqual(self.stage.calls,[])

    def test_old_stamp_stale_pose_and_lease_each_revoke_without_resume(self):
        for change in ("stamp","pose","live","lease"):
            self.stage.data.update(stamp=("sim",0,"pc2"),live=True,pose=POSE)
            ticket=enable(self.free)
            if change=="lease":self.now+=19.
            else:self.stage.data[change]={"stamp":("sim",1,"pc2"),"pose":None,"live":False}[change]
            self.assertIsNone(self.free.valid(ticket["revision"]))
            self.assertEqual(self.free.mode,"manual")
            self.assertEqual(self.stage.calls,[])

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

    def test_lease_watchdog_reclaims_while_provider_is_blocked(self):
        for mock in self.loops: mock.stop()
        entered,release=Event(),Event()
        def late(*args):
            entered.set();release.wait(3);return "move","forward"
        self.free.planner=late
        enable(self.free)
        try:
            self.assertTrue(entered.wait(1))
            self.now+=20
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
        with self.assertRaises(Unavailable),self.free.manual(self.free.rev):pass
        with self.free.manual(self.free.rev,body_effect=False):pass  # read/connect can recover
        self.stage.data["idle"]=True
        with self.free.manual(self.free.rev):pass

    def test_real_planner_protocol_with_only_grounded_share_after_lookup(self):
        with provider([tool(NEWS),tool("share")]) as (agent,requests):
            self.server.agent=agent
            agent.world=Mock(wraps=WorldTools({}))
            agent.world.lookup.return_value=dict(kind=NEWS,time="2026-12-04",title="一则核实过的新闻",available=True,source="中国科学院")
            ticket=enable(self.free);self.free.turn(ticket["revision"])
            self.assertEqual(self.stage.calls,[])
            self.assertIn("中国科学院",self.free.caption)
            names=lambda request:{t["function"]["name"] for t in request["tools"]}
            self.assertEqual(names(requests[0]),{"focus","move","gesture","expression","wait",NEWS,WEATHER})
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
        for topic in ("视觉","平衡"):
            self.free.planner=Mock(return_value=("focus",topic))
            self.free.turn(rev)
            self.free.planner=Mock(return_value=("expression","blink"));self.free.turn(rev)
            for _ in range(3):
                self.now+=9;self.free.lease({"revision":rev,"owner":self.free.owner})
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
        for _ in range(2):self.now+=10;f.lease({"revision":rev,"owner":ticket["owner"]})
        self.assertNotIn("speak",f.choices(self.stage.data))
        f.planner=Mock(return_value=("expression","blink"));f.turn(rev)
        f.planner=Mock(return_value=("focus","味觉"));f.turn(rev)
        f.planner=Mock(side_effect=[("speak","wonder"),("narrate","我的脚也能尝味道。")]);f.turn(rev)
        planner,writer=f.planner.call_args_list;obs=writer.args[1]
        self.assertNotIn("熟香蕉",str(obs));self.assertIn("足端",obs["topic_fact"])
        self.assertEqual(set(obs),{"topic","topic_fact","style","language","previous_line"})
        self.assertEqual(writer.args[2],{"narrate":None});self.assertEqual(obs["previous_line"],"")
        self.assertEqual(planner.args[1]["last_body_result"],dict(cue="left",phase="cancelled",end="arena_boundary"))
        self.assertIn("left",planner.args[1]["recent_directions"])
        f.pace.themes.extend(["方向感","视觉"])  # Silent focus changes cannot recycle the same words.
        self.assertNotIn("气味",f.pace.topics());self.assertNotIn("味觉",f.pace.topics())

    def test_short_line_invites_a_visible_reply_but_can_be_declined(self):
        f=self.free;rev=enable(f)["revision"]
        f.planner=Mock(side_effect=[("focus","平衡"),("speak","wonder"),("narrate","我如何辨认转动？")])
        self.assertEqual(f.turn(rev),0)  # no stage delay for invisible preparation
        f.turn(rev)
        self.assertEqual(set(f.choices(self.stage.data)),{"move","gesture","expression","wait"})
        voice=self.server.voice=Mock();voice.busy.return_value=True
        f.turn(rev);self.assertEqual(f.planner.call_count,3)
        voice.busy.return_value=False
        self.assertIn("focus",f.choices(dict(self.stage.data,moves=[],gestures={},faces={})))
        f.planner=Mock(return_value=("wait",3));f.turn(rev)
        self.assertIn("focus",f.choices(self.stage.data));self.assertFalse(self.stage.calls)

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
            self.assertEqual(repair,{"expression","wait"})
            self.assertEqual(json.loads(requests[1]["messages"][1]["content"])["correction"],"value_not_offered")
        self.free.close();self.stage.calls.clear()
        with provider([tool("wait",seconds=63),tool("wait",seconds=-1)]) as (agent,requests):
            self.server.agent=agent;rev=enable(self.free)["revision"]
            self.assertEqual(self.free.turn(rev),8)
            self.assertEqual((len(requests),self.free.phase,self.stage.calls),(2,"waiting",[]))

    def test_grounded_correction_and_revocation_do_not_expand_authority(self):
        with provider([tool(NEWS),tool("wait",seconds=12),tool("share")]) as (agent,requests):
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
                           words("我的复眼喜欢追着亮点看。"),words("我是点点。"),
                           *[words("在自由模式下我不接受指令。") for _ in range(4)],
                           words("Not in free mode."),words("点点在这里。")]) as (actual.agent,requests):
                op={"mode":"free","revision":actual.autonomy.rev,"language":"zh","supervised":True}
                self.assertEqual(post("operation-mode",op,actual.chat_token)[0],403)
                for invalid in ({},{"pin":"0000"},{"pin":3857},{"pin":"１２１２"}):
                    self.assertEqual(post("operation-mode",{**op,**invalid})[0],403)
                    self.assertEqual((actual.autonomy.mode,actual.autonomy.rev),("manual",op["revision"]))
                status,ticket=post("operation-mode",{**op,"pin":"3857"});self.assertEqual(status,200)
                for p in ("cue","press","renew","face","connect","resume","agent/connect","agent/chat","agent/reset",
                          "agent/voice","agent/accept","agent/dismiss","projection"):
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
                self.assertIn("点点",ask("你是谁"))
                for q in ("前进","请向右转","挥手","播放星星眼"):
                    self.assertIn("自由模式",ask(q,read_only=False))
                self.assertIn("free mode",ask("turn left","en"))
                for p in ("press","cue","face","agent/accept"):
                    self.assertEqual(post(p,{},actual.chat_token if p.startswith("agent/") else actual.token,rev)[0],409)
                self.assertEqual(post("agent/operation-lease",dict(revision=rev,owner="invalid"),actual.chat_token,rev)[0],409)
                self.assertEqual(post("agent/operation-lease",dict(revision=rev,owner=ticket["owner"]),actual.chat_token,rev)[0],200)
                self.assertFalse(self.stage.calls)
                reclaim={"mode":"manual","revision":ticket["revision"]}
                for invalid in ({},{"pin":"0000"}):
                    self.assertEqual(post("operation-mode",{**reclaim,**invalid})[0],403)
                    self.assertEqual((actual.autonomy.mode,actual.autonomy.rev),("free",ticket["revision"]))
                status,back=post("operation-mode",{**reclaim,"pin":"3857"})
                self.assertEqual((status,back["mode"]),(200,"manual"))
                self.assertEqual(post("agent/chat",{"text":"你是谁"},actual.chat_token,op["revision"])[0],409)
                status,reply=post("agent/chat",{"text":"你是谁"},actual.chat_token,back["revision"])
                self.assertEqual(status,200);self.assertIn("点点",reply["text"])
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
            ("reclaimed","expired","cancelled","自主授权已收回"),(None,"arena_boundary","cancelled","已到活动区边界"),
            ("manual","hardware_fault","failed","设备故障")):
            cur=dict(id="own",decoded="left",operation_exit=reason)
            obj=Obj(mode="dev",free_round="own",state=dict(current=cur),_event=Mock(),_message=Mock())
            LiveExhibit._finish(obj,"own",phase,"设备故障",end=end,stopped=False)
            self.assertEqual(cur["phase"],phase);self.assertFalse(cur["result"]["stopped"])
            self.assertEqual(cur["result"]["end"],end);self.assertIn(expected,cur["result"]["message"])
        a=Obj(cv=Condition(),active="own",free_round="own",state={"current":{"id":"own"}},
              grip=None,stop_flag=Event(),case=None,_forget_suggestion=Mock())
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
            obj.tick=tick
            return RobotSession.observe_free_preset(obj,row)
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

    def test_touch_gate_over_original_media_wire_and_automatic_expiry(self):
        ros=RosMedia(Event(),wireless=False)
        ros._submit_face=Mock()
        ros.speak=Mock()
        owner=uuid4().hex
        def exchange(block,who=owner):
            with ExitStack() as stack:
                x,y=socket.socketpair();stack.enter_context(x);stack.enter_context(y)
                deadline=time.monotonic()+1
                send(x,{"protocol":VERSION,"op":"touch_gate","owner":who,"block":block},deadline)
                serve_media(y,ros)
                return receive(x,deadline)["accepted"]
        self.assertTrue(exchange(True))
        self.assertFalse(exchange(False,uuid4().hex))
        ros._head_touch();ros._submit_face.assert_not_called()
        self.assertTrue(exchange(False))
        self.assertTrue(exchange(True))
        ros.touch_blocked_until=time.monotonic()-.1
        ros._head_touch();ros._submit_face.assert_called_once_with("head_touch")
        self.assertFalse(exchange(True))  # do not take over a touch response already playing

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
                     {"name":"share","args":{"text":"go"}},{"name":"wait","args":{"seconds":True}}):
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
            self.assertEqual({t["function"]["name"] for t in seen[0]["tools"]},{WEATHER,NEWS})
            self.assertNotIn("suggest",result)

    def test_weather_timestamp_coords_and_downtime_are_not_fabricated(self):
        now=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
        cfg={"X2_VENUE_LATITUDE":"32","X2_VENUE_LONGITUDE":"119","X2_VENUE_NAME":"Test"}
        ok=WorldTools(cfg,read=lambda u:json.dumps({"current":{"time":now,"temperature_2m":18,"precipitation":0}}).encode())
        self.assertIn("18",ok.describe(ok.lookup(WEATHER),"en"))
        for read in (lambda u:b"{}",lambda u:b'{"current":{"time":"2020-01-01T00:00","temperature_2m":20,"precipitation":0}}',
                     Mock(side_effect=TimeoutError)):
            self.assertFalse(WorldTools(cfg,read=read).lookup(WEATHER)["available"])
