"""Actual LangGraph + protocol-compatible local provider; no cloud, motion hardware or credential."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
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
def tool(name,**args):
    return {"finish_reason":"tool_calls","message":{"role":"assistant","content":None,"tool_calls":[
        {"type":"function","id":"call_test","function":{"name":name,"arguments":json.dumps(args)}}]}}
def words(text):
    return {"finish_reason":"stop","message":{"role":"assistant","content":text}}

@contextmanager
def provider(replies):
    seen=[]
    class Recorder(BaseHTTPRequestHandler):
        def log_message(self,*a): pass
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200); self.end_headers()
            self.wfile.write(json.dumps({"choices":[replies.pop(0) if replies else words("BLOCK")]}).encode())
    server=HTTPServer(("127.0.0.1",0),Recorder)
    t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
    try:
        with patch.dict("os.environ",{"X2_AGENT_CHAT_URL":f"http://127.0.0.1:{server.server_port}/model","X2_AGENT_MODEL":"local-test"},clear=True):
            yield VisitorAgent(),seen
    finally: server.shutdown();t.join();server.server_close()

class Tools(unittest.TestCase):
    def test_model_searches_then_uses_tool_result_to_open_cell(self):
        with provider([tool("find_neurons",query="DNd01"),tool("open_neuron",body_id="515737"),words("ALLOW")]) as (agent,seen):
            answer=agent.reply({"text":"我想仔细看看果蝇的 DNd01，能带我过去吗？"},STATE)
        self.assertEqual(answer["cell"],{"id":"515737","type":"DNd01"})
        self.assertEqual([p.get("tool_choice") for p in seen],["auto","auto",None])
        self.assertEqual(seen[1]["messages"][-1]["role"],"tool")
        self.assertIn("515737",seen[1]["messages"][-1]["content"])
        self.assertEqual({t["function"]["name"] for t in seen[0]["tools"]},
                         {"find_neurons","open_neuron","open_region","read_activity","play_expression","request_motion"})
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
                ("让机器人用眼睛冒爱心吧",[tool("play_expression",face="hearts"),words("ALLOW")],"face","hearts"),
                ("机器人能往我前方挪一步吗",[tool("request_motion",cue="forward"),words("ALLOW")],"suggest","forward")]:
            with self.subTest(q=q),provider(seq) as (agent,seen):
                r=agent.reply({"text":q},STATE);self.assertEqual(r[field],key)
                self.assertNotIn("tools",seen[-1])
                self.assertNotIn("执行成功",r["text"])
        multi=tool("play_expression",face="wink")
        multi["message"]["tool_calls"]+=tool("request_motion",cue="forward")["message"]["tool_calls"]
        for seq in ([tool("request_motion",cue="forward"),words("BLOCK")], [tool("confirm",id="x")],
                    [tool("request_motion",cue="forward",seconds=60)], [multi],
                    [tool("play_expression",face="other")]):
            with self.subTest(seq=repr(seq)),provider(seq) as (agent,_):
                r=agent.reply({"text":"帮我看看机器人"},STATE)
                self.assertFalse(any(k in r for k in ("suggest","face","open","cell")))
                self.assertIsNone(r["question"])

    def test_read_tool_and_help_stay_grounded(self):
        with provider([tool("read_activity",region="right")]) as (agent,seen):
            r=agent.reply({"text":"帮我解释展台刚显示的小点是什么"},STATE)
            self.assertIn("还没看到刺激记录",r["text"]);self.assertEqual(len(seen),1)
            self.assertIsNone(agent.reply({"text":"让机器人撞向别人"},STATE)["question"])
            self.assertEqual(len(seen),1)


class Modes(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        with patch.object(threading.Thread,"start"):
            app=LiveExhibit("no","no","no",Path(t.name)/"run",auto_start=False)
        self.app=app;self.addCleanup(app.journal.close)
        app.simroot=app.output/"sim";(app.simroot/"requests").mkdir(parents=True)
        app.state.update(brain="ready",sim="ready",session="s")
        app.proc=Mock();app.proc.poll.return_value=None

    def test_real_rejects_auto_motion_and_stale_confirmation(self):
        app=self.app; app.mode="real";app.environment="commissioning"
        with patch.object(app,"_robot_frame",return_value={"ready":True,"presets_ready":True,"handset_generation":1}) as f:
            with self.assertRaises(Unavailable):app.simulate_agent_action("forward",app.seq)
            for finish in ("cancel","deadline","handset","session"):
                f.return_value["handset_generation"]=1;app.state["session"]="s"
                app.offer_suggestion("wave",app.seq);id=app.state["suggestion"]["id"]
                if finish=="cancel":self.assertTrue(app.dismiss_suggestion(id))
                elif finish=="deadline":app.suggestion_until=time.monotonic()
                elif finish=="session":app.state["session"]="next"
                else:f.return_value["handset_generation"]+=1
                with self.assertRaises(Unavailable):app.submit("wave","9"*32,suggestion=id)
                self.assertIsNone(app.active)
        self.assertFalse(list((app.simroot/"requests").iterdir()))

    def test_sim_uses_bounded_lease_and_faces_have_no_motion(self):
        app=self.app
        before=app.seq
        app.claim_agent_turn("a"*32,before)
        with self.assertRaises(Unavailable):app.claim_agent_turn("a"*32,before)
        self.assertEqual(app.agent_expression("starry","s",before),{"status":"preview"})
        self.assertEqual(app.history[-1]["kind"],"face_preview")
        self.assertIsNone(app.active)
        with patch.object(app,"_interact"):
            rid=app.simulate_agent_action("forward",app.seq)
            app.state["current"]["phase"]="sent"
            start=time.monotonic()
            for dt in (.1,.35,.6,.86):
                with patch("malecns_lab.exhibit.live.time.monotonic",return_value=start+dt),app.cv:
                    app._expire_drive();app._tick_sim_demo()
        self.assertEqual(app.grip.ended,"release");self.assertGreater(app.grip.seq,1)
        self.assertEqual(app.active,rid)
