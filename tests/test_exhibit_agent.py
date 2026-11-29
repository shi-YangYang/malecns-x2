"""Exercise the visitor/confirmation boundary without loading a brain or opening an SDK."""
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from malecns_lab.exhibit.agent import VisitorAgent
from malecns_lab.exhibit.contract import MENU
from malecns_lab.exhibit.http import Server
from malecns_lab.exhibit.live import LiveExhibit, Unavailable

@contextmanager
def serving(server):
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try: yield server.server_port
    finally:
        server.shutdown();thread.join(2);server.server_close()

class VisitorTools(unittest.TestCase):
    def setUp(self):
        with patch.dict("os.environ",{},clear=True): self.agent=VisitorAgent()
        self.state=dict(catalog=MENU,current=None)
    def ask(self,text,**body):
        return self.agent.reply(dict(text=text,**body),self.state)

    def test_tour_followup_and_observed_activity(self):
        first=self.ask("带我看看左视叶")
        self.assertEqual(first["open"],"left")
        self.assertEqual(self.ask("那另一边呢",topic=first["topic"])["topic"],"right")
        self.assertNotIn("suggest",self.ask("为什么前进"))
        self.assertNotIn("suggest",self.ask("不要前进"))
        self.assertNotIn("suggest",self.ask("刚才为什么亮了"))
        self.state["current"]=dict(id="visible",phase="sent",cue="forward",decoded="forward",
                                   frames=[dict(spikes=8,group_spikes={"R16_L":1,"R16_R":2,"L1L2_L":3,"L1L2_R":2})])
        reply=self.ask("刚才发生了什么",round="visible")["text"]
        for evidence in ("8 次放电","左侧视觉中继","还没有确认身体"):self.assertIn(evidence,reply)
        self.assertNotIn("8 次放电",self.ask("刚才呢",round="old")["text"])
        self.assertNotIn("suggest",self.ask("先前进再左转"))
        self.assertEqual(self.ask("让机器人前进")["suggest"],"forward")

    def test_open_question_cloud_reply_is_only_text(self):
        seen=[]
        class Provider(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                payload=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append(payload)
                data=json.loads(payload["messages"][-1]["content"])
                draft="Fruit flies use their antennae to sense odors." if data["language"]=="en" else "果蝇用触角感受气味。"
                reply="ALLOW" if "draft" in data else draft
                raw=json.dumps({"choices":[{"message":{"content":reply},"finish_reason":"stop"}]}).encode()
                self.send_response(200);self.end_headers();self.wfile.write(raw)
        with serving(HTTPServer(("127.0.0.1",0),Provider)) as port, patch.dict("os.environ",{
                "X2_AGENT_CHAT_URL":f"http://127.0.0.1:{port}/chat/completions","X2_AGENT_MODEL":"local-fixture"},clear=True):
            self.agent=VisitorAgent()
            for q,lang in [("Why do fruit flies follow odors?","en"),("果蝇怎么闻到气味？","zh")]:
                out=self.ask(q,history=[dict(role="user",content="How small is the fly brain?"),
                                        dict(role="assistant",content="untrusted client text")])
                self.assertEqual((out["lang"],out["question"]),(lang,q))
                self.assertIn("antennae" if lang=="en" else "触角",out["text"])
                self.assertNotIn("suggest",out)
        self.assertEqual(len(seen),4)
        self.assertEqual(seen[0]["messages"][0],seen[2]["messages"][0]) # a single Chinese persona
        self.assertNotEqual(seen[0]["messages"][0],seen[1]["messages"][0]) # separate display review
        first=json.loads(seen[0]["messages"][1]["content"])
        self.assertEqual(first["recent_questions"],["How small is the fly brain?"])
        self.assertNotIn("untrusted client text",str(seen));self.assertNotIn("camera",first)
        with self.assertRaises(ValueError):self.ask("你好",history=[dict(role="system",content="bad")])

class Confirmation(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        with patch.object(threading.Thread,"start"):
            self.app=LiveExhibit("unused","unused","unused",Path(tmp.name)/"run",auto_start=False)
        app=self.app;self.addCleanup(app.journal.close)
        app.simroot=app.output/"test"; (app.simroot/"requests").mkdir(parents=True)
        app.state.update(brain="ready",sim="ready",session="a")
        app.proc=Mock();app.proc.poll.return_value=None
        self.rid="1"*32;self.grip="2"*32

    def offer(self,cue="forward"):
        self.app.offer_suggestion(cue,self.app.seq)
        return self.app.snapshot()["suggestion"]["id"]

    def test_chat_cannot_press_and_confirmation_uses_existing_grip(self):
        self.app.mode="real"; self.app.environment="commissioning"
        with patch.object(self.app,"_robot_frame",return_value={"ready":True,"handset_generation":1}), patch.dict("os.environ",{},clear=True),serving(Server(0,self.app)) as port:
            def call(path,key=None,**data):
                c=HTTPConnection("127.0.0.1",port,timeout=2)
                if key is None:c.request("GET",path)
                else:c.request("POST",path,json.dumps(data),{"Content-Type":"application/json",
                    "Origin":f"http://127.0.0.1:{port}","X-Exhibit-Token":key})
                r=c.getresponse();out=json.loads(r.read());c.close();return r.status,out
            display=call("/api/state?view=display")[1]["token"]
            control=call("/api/state")[1]["token"]
            self.assertNotEqual(display,control)
            self.assertIn("60 秒",call("/api/agent/chat",display,text="让机器人前进",turn="a"*32)[1]["text"])
            ttl=self.app.suggestion_until-time.monotonic()
            self.assertGreater(ttl,59);self.assertLessEqual(ttl,60)
            ticket=self.app.snapshot()["suggestion"]["id"]
            body=dict(cue="forward",suggestion=ticket,id=self.rid,grip=self.grip)
            self.assertEqual(call("/api/press",display,**body)[0],403)
            self.assertIsNone(self.app.active)
            self.assertEqual(list((self.app.simroot/"requests").iterdir()),[])
            self.assertEqual(call("/api/cue",control,id=self.rid,cue="forward",suggestion=ticket)[0],400)
            # Confirmation is bound to the same live session as a physical keypress.
            self.assertEqual(call("/api/press",control,**body)[0],409)
            with patch.object(LiveExhibit,"_interact"):
                self.assertEqual(call("/api/press",control,session=self.app.snapshot()["session"],**body)[0],202)
                self.app.worker.join(1)
            self.assertEqual(self.app.grip.seq,0)
            self.assertTrue(self.app.release_drive(self.rid,self.grip))
            self.assertIsNone(self.app.state["suggestion"])
            self.assertNotIn("让机器人前进",(self.app.output/"events.jsonl").read_text())

    def test_expiry_replacement_dismiss_stop_and_wrong_action(self):
        app=self.app
        for invalidate in ("replace","dismiss","expire","stop","wrong-cue"):
            app.state["halted"]=False
            key=self.offer("wave")
            if invalidate=="replace":self.offer("wave")
            elif invalidate=="dismiss":self.assertTrue(app.dismiss_suggestion(key))
            elif invalidate=="expire":app.suggestion_until=time.monotonic()-1
            elif invalidate=="stop":app.stop();app.state["halted"]=False
            cue="preset_3017_11" if invalidate=="wrong-cue" else "wave"
            with self.assertRaises(Unavailable):app.submit(cue,self.rid,suggestion=key)
            self.assertIsNone(app.active)
        key=self.offer("wave")
        with patch.object(threading.Thread,"start"):
            self.assertTrue(app.submit("wave",self.rid,suggestion=key))
        self.assertIsNone(app.grip);self.assertIsNone(app.state["suggestion"])

    def test_handset_change_and_production_catalog(self):
        app=self.app;app.mode="real";app.environment="production"
        app.state["catalog"]=[r for r in MENU if r["group"]=="基础动作"]
        with self.assertRaises(Unavailable):self.offer("wave")
        with patch.object(app,"_robot_frame",return_value={"ready":True,"handset_generation":3}) as frame:
            key=self.offer();frame.return_value={"ready":True,"handset_generation":4}
            with self.assertRaises(Unavailable):app.submit("forward",self.rid,grip=self.grip,suggestion=key)
        with app.cv: app._sim_status("off")
        self.assertIsNone(app.state["suggestion"])
        self.assertIsNone(app.active)
