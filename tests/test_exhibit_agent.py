"""Exercise the visitor/confirmation boundary without loading a brain or opening an SDK."""
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from pip_provider_fixture import provider, words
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
        with provider([words("右眼。")]) as (self.agent,seen):
            self.assertEqual(self.ask("那另一边呢",topic=first["topic"])["topic"],"right")
        self.agent.cloud=False
        self.assertNotIn("suggest",self.ask("为什么前进"))
        self.assertNotIn("suggest",self.ask("不要前进"))
        self.assertNotIn("suggest",self.ask("刚才为什么亮了"))
        self.state["current"]=dict(id="visible",phase="sent",cue="forward",decoded="forward",
                                   frames=[dict(spikes=8,group_spikes={"R16_L":1,"R16_R":2,"L1L2_L":3,"L1L2_R":2})])
        self.agent.cloud=True
        self.agent._completion=lambda ctx, **_: ctx["observation"]
        reply=self.ask("刚才发生了什么",round="visible")["text"]
        for evidence in ("8 次放电","左侧视觉中继","还没有确认身体"):self.assertIn(evidence,reply)
        self.assertNotIn("8 次放电",self.ask("刚才呢",round="old")["text"])
        self.agent.cloud=False
        self.assertNotIn("suggest",self.ask("先前进再左转"))
        self.assertEqual(self.ask("让机器人前进")["suggest"],"forward")

    def test_screen_language_overrides_question_and_preserves_tools(self):
        for lang in ("en", "zh"):
            with provider([words("reply-1"),words("reply-2")]) as (agent,seen):
                for i,voice in enumerate((False,True),1):
                    reply=agent.reply(dict(text="你是谁",language=lang),self.state,microphone=voice)
                    self.assertEqual((reply["lang"],reply["question"],reply["text"]),(lang,"你是谁",f"reply-{i}"))
                    self.assertEqual(json.loads(seen[-1]["messages"][1]["content"])["question"],"你是谁")
                self.assertEqual(len(seen),2)
            self.assertEqual(self.ask("你是谁",language=lang)["error"],"provider_unavailable")
            reply=self.ask("请用英文回答，带我看看左视叶", language=lang)
            self.assertEqual((reply["lang"],reply["open"]),(lang,"left"))
        with self.assertRaises(ValueError):
            self.ask("hello",language="other")
        self.assertEqual(self.ask("hello")["lang"],"en")  # legacy client

    def test_open_question_cloud_reply_is_only_text(self):
        replies = [words("Fruit flies use their ", "antennae to sense odors."), words("果蝇用", "触角感受气味。")]
        with provider(replies) as (self.agent,seen):
            for q,lang in [("果蝇怎么闻到气味？","en"),("Why do fruit flies follow odors?","zh")]:
                out=self.ask(q,language=lang,history=[dict(role="user",content="How small is the fly brain?"),
                                        dict(role="assistant",content="untrusted client text")])
                self.assertEqual((out["lang"],out["question"]),(lang,q))
                self.assertIn("antennae" if lang=="en" else "触角",out["text"])
                self.assertNotIn("suggest",out)
        self.assertEqual(len(seen),2)
        for payload, lang in zip(seen, ("en","zh")):
            prompt=payload["messages"][0]["content"]
            self.assertTrue(prompt.startswith(self.agent.guide + "\n"))  # one persona, per-turn language
            self.assertIn("only in clear, concise English" if lang=="en" else "仅用简洁自然的简体中文",prompt)
            self.assertEqual(json.loads(payload["messages"][1]["content"])["language"],lang)
        for payload in seen:
            self.assertTrue(payload["stream"])
            self.assertEqual(payload["reasoning_effort"], "low")
            self.assertNotIn("tools",payload)
            self.assertNotIn("max_tokens",payload)
            self.assertNotIn("max_completion_tokens",payload)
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

    def test_touch_display_can_only_prepare_the_production_link(self):
        from types import SimpleNamespace
        from malecns_backend.api.routes import COMMANDS, guide
        app=self.app
        app.environment="production";app.mode="real";app.proc=None
        app.state.update(mode="real",environment="production",session=None,sim="off")
        server=SimpleNamespace(app=app,agent=VisitorAgent("/nonexistent/fixture.env"))
        server.agent.cloud=False
        command=COMMANDS["/api/agent/connect"]
        self.assertTrue(command.display_token)
        with patch.object(app,"ensure_target",return_value={"status":"starting","retry_after_ms":5000,"session":"not-for-display"}) as ensure:
            with self.assertRaises(ValueError):command.handle(server,{"cue":"right"})
            self.assertEqual(command.handle(server,{}),(202,{"status":"starting","retry_after_ms":5000}))
            app.environment="development";app.mode="dev"
            with self.assertRaises(ValueError):command.handle(server,{})
            ensure.assert_called_once_with()
        _, result=guide.chat(server,{"text":"请让机器人右转","turn":"1"*32,"language":"zh"})
        self.assertEqual(("right","not_confirmed"),(result["receipt"]["action"],result["receipt"]["status"]))
        self.assertEqual(result["text"],"")
        self.assertFalse(app.state.get("suggestion"));self.assertIsNone(app.active)

    def test_only_touch_display_can_confirm_an_existing_ticket(self):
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
            self.assertEqual(60,call("/api/agent/chat",display,text="让机器人前进",spoken=True,channel="voice",turn="a"*32)[1]["receipt"]["expires_in_seconds"])
            ttl=self.app.suggestion_until-time.monotonic()
            self.assertGreater(ttl,59);self.assertLessEqual(ttl,60)
            ticket=self.app.snapshot()["suggestion"]["id"]
            body=dict(cue="forward",suggestion=ticket,id=self.rid,grip=self.grip)
            self.assertEqual(call("/api/press",display,**body)[0],403)
            self.assertIsNone(self.app.active)
            self.assertEqual(list((self.app.simroot/"requests").iterdir()),[])
            self.assertEqual(call("/api/cue",control,id=self.rid,cue="forward",suggestion=ticket)[0],400)
            self.assertEqual(call("/api/press",control,session="a",**body)[0],400)
            self.assertNotIn("token",call("/api/state?view=wall")[1])
            self.assertEqual(call("/api/agent/accept",control,id=ticket,session="a")[0],403)
            self.assertEqual(call("/api/agent/accept","",id=ticket,session="a")[0],403)
            self.assertEqual(call("/api/agent/accept",display,id=ticket,session="old")[0],409)
            self.assertEqual(call("/api/agent/accept",display,id=ticket,session="a",cue="right")[0],400)
            with patch.object(LiveExhibit,"_interact"):
                code,out=call("/api/agent/accept",display,session="a",id=ticket)
                self.assertEqual(code,200)
                self.app.worker.join(1)
            self.assertGreater(self.app.grip.seq,0)
            self.assertEqual(self.app.agent_drive.rid,out["request_id"])
            self.assertEqual(call("/api/agent/accept",display,id=ticket,session="a")[0],409)
            self.assertIsNone(self.app.state["suggestion"])
            self.assertNotIn("让机器人前进",(self.app.output/"events.jsonl").read_text())

    def test_expiry_replacement_dismiss_stop_and_wrong_action(self):
        app=self.app
        for invalidate in ("replace","dismiss","expire","stop"):
            app.state["halted"]=False
            key=self.offer("wave")
            if invalidate=="replace":self.offer("wave")
            elif invalidate=="dismiss":self.assertTrue(app.dismiss_suggestion(key))
            elif invalidate=="expire":app.suggestion_until=time.monotonic()-1
            elif invalidate=="stop":app.stop();app.state["halted"]=False
            with self.assertRaises(Unavailable):app.accept_suggestion(key,"a")
            self.assertIsNone(app.active)
        key=self.offer("wave")
        with patch.object(threading.Thread,"start"):
            self.assertTrue(app.accept_suggestion(key,"a"))
        self.assertIsNone(app.grip);self.assertIsNone(app.state["suggestion"])

    def test_handset_change_and_production_catalog(self):
        app=self.app;app.mode="real";app.environment="production"
        app.state["catalog"]=[r for r in MENU if r["group"]=="基础动作"]
        with self.assertRaises(Unavailable):self.offer("wave")
        with patch.object(app,"_robot_frame",return_value={"ready":True,"handset_generation":3}) as frame:
            key=self.offer();frame.return_value={"ready":True,"handset_generation":4}
            with self.assertRaises(Unavailable):app.accept_suggestion(key,"a")
        with app.cv: app._sim_status("off")
        self.assertIsNone(app.state["suggestion"])
        self.assertIsNone(app.active)
