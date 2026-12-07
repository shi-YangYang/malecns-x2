"""Actual LangGraph + protocol-compatible local provider; no cloud, motion hardware or credential."""
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from malecns_lab.exhibit.agent import VisitorAgent
from malecns_lab.exhibit.agent_tools import find_cells, neuron_index
from malecns_lab.exhibit.contract import MENU
from malecns_lab.exhibit.live import LiveExhibit, Unavailable

STATE={"catalog":MENU,"current":None}
from pip_provider_fixture import chunk, provider, tool, words

class Tools(unittest.TestCase):
    def test_model_searches_then_uses_tool_result_to_open_cell(self):
        with provider([tool("find_neurons",query="DNd01"),tool("open_neuron",body_id="515737"), words("Found DNd01.")]) as (agent,seen):
            answer=agent.reply({"text":"我想仔细看看果蝇的 DNd01，能带我过去吗？"},STATE)
        self.assertEqual(answer["cell"],{"id":"515737","type":"DNd01"})
        self.assertEqual([p.get("tool_choice") for p in seen],["auto","auto",None])
        self.assertEqual(seen[1]["messages"][-1]["role"],"tool")
        self.assertIn("515737",seen[1]["messages"][-1]["content"])
        self.assertEqual({t["function"]["name"] for t in seen[0]["tools"]},
                         {"find_neurons"})
        self.assertEqual(seen[1]["messages"][-2]["reasoning_content"], "private continuation")
        self.assertNotIn("reasoning_content",answer)
        self.assertNotIn("token",seen[1]["messages"][-1]["content"])
        self.assertNotIn("suggest",answer)

    def test_explicit_id_ambiguous_type_and_unknown_id(self):
        agent=VisitorAgent()
        self.assertEqual(agent.reply({"text":"Open DNd01"},STATE)["cell"]["id"],"515737")
        self.assertNotIn("cell",agent.reply({"text":"打开神经元 9999999"},STATE))
        _,names=neuron_index()
        name=next(k for k,ids in names.items() if len(ids)>1)
        result=agent.reply({"text":"打开 "+name},STATE)
        self.assertNotIn("cell",result)
        self.assertEqual(result["cells"],find_cells(name)[0])
        with provider([tool("open_neuron",body_id="515737")]) as (agent,_):
            self.assertNotIn("cell",agent.reply({"text":"帮我看一个神经元"},STATE))

    def test_model_chooses_face_or_motion_never_both_and_never_confirms(self):
        for q,seq,field,key in [
                ("让机器人用眼睛冒爱心吧",[tool("play_expression",face="hearts")],"face","hearts"),
                ("机器人能往我前方挪一步吗",[tool("request_motion",cue="forward")],"suggest","forward")]:
            with self.subTest(q=q),provider(seq) as (agent,seen):
                r=agent.reply({"text":q},STATE);self.assertEqual(r[field],key)
                self.assertEqual(len(seen), 1)
                self.assertNotIn("执行成功",r["text"])
        malformed = tool("request_motion",cue="forward")
        malformed.insert(2,chunk({"tool_calls":[{"index":1,"type":"function"}]}))
        for seq in ([tool("play_expression",face="hearts")], [tool("confirm",id="x")],
                    [tool("request_motion",cue="right")], [tool("request_motion",cue="forward",seconds=60)],
                    [malformed], [tool("request_motion",cue="forward")[:-1]]):
            with self.subTest(seq=repr(seq)),provider(seq) as (agent,seen):
                r=agent.reply({"text":"让机器人前进"},STATE)
                self.assertFalse(any(k in r for k in ("suggest","face","open","cell")))
                self.assertIsNone(r["question"])
                self.assertEqual(len(seen),1)
        with provider([tool("request_motion",cue="forward")]) as (agent,seen):
            r=agent.reply({"text":"不要前进，只解释方向键。"},STATE)
            self.assertNotIn("suggest",r)
            self.assertNotIn("tools",seen[0])

    def test_text_cannot_manufacture_a_motion_receipt(self):
        with provider([words("已经让机器人前进了。"),words("没有发送。")]) as (agent, seen):
            visible = []
            r=agent.reply({"text":"让机器人前进"},STATE,on_text=visible.append)
            self.assertNotIn("suggest",r)
            self.assertIn("没有发送",r["text"])
            self.assertEqual("".join(visible),"没有发送。")

    def test_read_tool_and_help_stay_grounded(self):
        with provider([tool("read_activity",region="here"),words("还没看到刺激记录。"),words("我们聊点别的吧。")]) as (agent,seen):
            r=agent.reply({"text":"帮我解释展台刚显示的小点是什么"},STATE)
            self.assertIn("还没看到刺激记录",r["text"]);self.assertEqual(len(seen),2)
            self.assertIsNone(agent.reply({"text":"让机器人撞向别人"},STATE)["question"])
            self.assertEqual(len(seen),3)
            self.assertNotIn("撞向别人",str(seen[-1]));self.assertNotIn("tools",seen[-1])


class Modes(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        with patch.object(threading.Thread,"start"):
            app=LiveExhibit("no","no","no",Path(t.name)/"run",auto_start=False)
        self.app=app;self.addCleanup(app.journal.close)
        app.simroot=app.output/"sim";(app.simroot/"requests").mkdir(parents=True)
        app.state.update(brain="ready",sim="ready",session="s")
        app.proc=Mock();app.proc.poll.return_value=None

    def test_real_rejects_stale_voice_and_stale_confirmation(self):
        app=self.app; app.mode="real";app.environment="commissioning"
        with patch.object(app,"_robot_frame",return_value={"ready":True,"presets_ready":True,"handset_generation":1}) as f:
            revoked=threading.Event();permit=app.spoken_permit(revoked);revoked.set()
            with self.assertRaises(Unavailable):app.execute_spoken("forward",permit,app.seq)
            permit=app.spoken_permit(threading.Event())
            f.return_value["handset_generation"]+=1
            with self.assertRaises(Unavailable):app.execute_spoken("forward",permit,app.seq)
            for finish in ("cancel","deadline","handset","session"):
                f.return_value["handset_generation"]=1;app.state["session"]="s"
                permit=app.spoken_permit(threading.Event())
                self.assertEqual(app.execute_spoken("left",permit,app.seq)["status"],"confirmation_required")
                id=app.state["suggestion"]["id"]
                if finish=="cancel":self.assertTrue(app.dismiss_suggestion(id))
                elif finish=="deadline":app.suggestion_until=time.monotonic()
                elif finish=="session":app.state["session"]="next"
                else:f.return_value["handset_generation"]+=1
                with self.assertRaises(Unavailable):app.accept_suggestion(id,"s")
                self.assertIsNone(app.active)
        self.assertFalse(list((app.simroot/"requests").iterdir()))

    def test_sim_uses_bounded_lease_and_faces_have_no_motion(self):
        app=self.app
        before=app.seq
        app.claim_agent_turn("a"*32,before)
        with self.assertRaises(Unavailable):app.claim_agent_turn("a"*32,before)
        permit=app.spoken_permit(threading.Event())
        self.assertEqual(app.execute_spoken("starry",permit,before)["status"],"preview")
        self.assertEqual(app.history[-1]["kind"],"face_preview")
        self.assertIsNone(app.active)
        with self.assertRaises(Unavailable):app.execute_spoken("forward",permit,app.seq)
        with app.cv, patch("time.monotonic",return_value=app.face_until):app._expire_face()
        mic_closed=threading.Event()
        permit=app.spoken_permit(mic_closed)
        self.assertEqual(app.execute_spoken("forward",permit,app.seq)["status"],"confirmation_required")
        key=app.snapshot()["suggestion"]["id"]
        self.assertIsNone(app.active);self.assertIsNone(app.grip);self.assertIsNone(app.agent_drive)
        mic_closed.set()  # Switch from chat to the control screen after the offer.
        with patch.object(app,"_interact"):
            rid=app.accept_suggestion(key,"s")["request_id"]
        with self.assertRaises(Unavailable):app.accept_suggestion(key,"s")
        start=time.monotonic();app.agent_drive.sent_at=start
        for i in range(10):
            now=start+i*.25
            app.state["current"]["feedback"]={"request_id":rid,"t":now,"gate":"drive" if i else "prepared",
                                              "forward_m":.1 if i else 0.,"yaw_deg":0}
            with patch("time.monotonic",return_value=now), app.cv:
                app._expire_drive();app._tick_agent_drive()
        self.assertEqual(app.grip.ended,"release");self.assertGreater(app.grip.seq,1)
        self.assertEqual(app.active,rid)
