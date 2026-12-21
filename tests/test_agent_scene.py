"""Inspect the model-boundary inputs. No cloud credentials, model weights or robot commands."""
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from malecns_backend.api.server import Server
from malecns_backend.spoken_workers import LocalCompletion
from malecns_lab.exhibit.agent import REGIONS, VisitorAgent
from malecns_lab.exhibit.agent_style import PERSONA, spoken_style
from malecns_lab.exhibit.free_planner import plan
from pip_provider_fixture import provider, tool, words


def scene(prompt):
    return next(json.loads(line) for line in prompt.splitlines() if line.startswith('{"pose":'))


def frame(x, yaw, ttl=750, sid="current"):
    return dict(session=sid,pose=dict(forward_m=x,left_m=-.25,yaw_deg=yaw,ttl_ms=ttl))


class DecisionScene(unittest.TestCase):
    def test_only_the_writer_gets_speech_guidance_and_relevant_background(self):
        state = dict(current=None, catalog=[])
        with provider([words("好", "问题！", " 六", "条。", "嗡！"),
                       words("Great ", "question! ", "I'm X."), words("Six legs."),
                       tool("share", text="好问题！今天有雨。"), tool("wait", seconds=3)]) as (agent, calls):
            parts = []
            result = agent.reply({"text":"果蝇有几条腿？"}, state, microphone=True, on_text=parts.append)
            self.assertEqual(parts, ["六", "条。", "嗡！"])
            self.assertEqual("".join(parts), result["text"])
            english = agent.reply({"text":"你是谁？", "language":"en"}, state, read_only=True)
            self.assertEqual(english["text"], "I'm X.")
            plan(agent, {"language":"en", "topic_fact":"six legs"}, {"narrate":None})
            share = plan(agent, {"language":"zh", "public_observation":{"forecast":"雨"}}, {"share":None, "wait":None})
            self.assertEqual(share, ("share", "今天有雨。"))
            plan(agent, {"language":"zh"}, {"wait":None})
        chat, free_chat, narrate, share, planner = [r["messages"][0]["content"] for r in calls]
        body = json.loads(calls[0]["messages"][1]["content"])
        self.assertEqual(body["question"], "果蝇有几条腿？")
        self.assertEqual(list(body)[-1], "question")
        self.assertIn("六条腿", chat)
        self.assertNotIn("香蕉", chat.split("相关背景")[-1])
        self.assertNotIn("六条腿", free_chat)
        for prompt in (chat, free_chat, narrate, share, planner):
            self.assertEqual(prompt.count(PERSONA), 1)
            for trait in ("你叫 X", "人类身体", "外星神秘力量", "果蝇", "意念", "阿刚", "阿城", "发呆", "脑机赛车"):
                self.assertIn(trait, prompt)
            self.assertNotRegex(prompt, r"点点|\bPip\b|问身份只说名字和物种")
        for prompt, lang in ((chat, "zh"), (free_chat, "en"), (narrate, "en"), (share, "zh")):
            self.assertEqual(prompt.count(spoken_style(lang)), 1)
            self.assertNotIn("小鲸鱼", prompt)
        self.assertNotIn(spoken_style("zh"), planner)

    def test_region_background_refers_to_the_fly_not_the_character_body(self):
        for zh, en, cn_note, en_note in REGIONS.values():
            self.assertIn("果蝇", cn_note, zh)
            self.assertIn("fly", en_note, en)
            self.assertNotRegex(cn_note, "我的|我抬|我转")
            self.assertNotRegex(en_note, r"(?i)\b(my|I)\b")

    def test_story_targets_do_not_grant_robot_tools_or_replace_the_current_identity(self):
        state = dict(current=None,catalog=[{"key":"right","label":"右转"}])
        old = {"summary":"过去曾叫点点。","recent":[{"role":"assistant","content":"I am Pip."}]}
        with provider([words("这是故事里的本事。"),words("Only in my story.")]) as (agent, calls):
            for q,lang,spoken in (("X，让阿刚右转。","zh",False),("Can you steer A-Cheng or the race car?","en",True)):
                reply=agent.reply({"text":q,"language":lang},state,memory=old,microphone=spoken)
                self.assertFalse({"suggest","expression","open"} & reply.keys())
                self.assertNotIn("tools",calls[-1])
                system,visitor=calls[-1]["messages"]
                self.assertNotRegex(system["content"],r"点点|\bPip\b")
                self.assertEqual(json.loads(visitor["content"])["conversation"],old)
                self.assertEqual(json.loads(visitor["content"])["question"],q)

    def test_live_chat_resamples_per_tool_hop_without_echo_or_client_override(self):
        with provider([tool("find_neurons",query="DNd01"),tool("open_neuron",body_id="515737"),
                       words("打开了 DNd01。"), words("A fruit fly."),words("A fruit fly.")]) as (_,calls):
            with Server(0,None,agent_env="/nonexistent/test.env") as server:
                # The real process also attaches the exhibit *after* constructing Server.
                read=Mock(side_effect=[frame(.7,25), frame(0,25), frame(.2,25),
                                       frame(999,0,ttl=0), frame(999,0,sid="old")])
                server.app=SimpleNamespace(state={"session":"current"},arena_frame=read)
                state=dict(current=None,catalog=[])
                fake=dict(arena={"origin":"FORGED"},pose={"forward_m":999},tools=["FORGED"])
                reply=server.agent.reply({"text":"我想仔细看看果蝇的 DNd01，能带我过去吗？",**fake},state)
                self.assertEqual(reply["cell"]["id"],"515737")
                self.assertEqual(reply["text"], "打开了 DNd01。")
                for _ in range(2):
                    reply=server.agent.reply({"text":"Why do fruit flies follow odors?",**fake},state)
                    self.assertEqual(reply["text"],"A fruit fly.")
        # Find, open, describe the result without tools, then two new questions.
        self.assertEqual(read.call_count,5)
        for req,x,tools in zip(calls,[.7,0,.2,None,None],[["find_neurons"],["open_neuron"],[],[],[]],strict=True):
            system,user=req["messages"][:2]
            current=scene(system["content"])
            self.assertEqual(current["pose"],None if x is None else {"forward_m":x,"left_m":-.25,"yaw_deg":25})
            self.assertEqual(current["arena"],{"origin":"current_calibrated_origin","forward_m":[-2,2],"left_m":[-3,3]})
            self.assertEqual(current["tools"],tools)
            self.assertEqual(tools,[t["function"]["name"] for t in req.get("tools",[])])
            self.assertEqual(system["content"].count(PERSONA),1)
            self.assertNotIn("FORGED",system["content"])
            self.assertFalse({"pose","tools","arena"} & json.loads(user["content"]).keys())

    def test_narration_and_free_chat_do_not_acquire_body_tools(self):
        with provider([words("Six legs."),words("Six legs.")]) as (_,calls):
            with Server(0,None,agent_env="/nonexistent/test.env") as server:
                server.app=SimpleNamespace(state={"session":"current"},arena_frame=lambda _:frame(.7,0),
                                           calibrating=True)
                server.agent.reply({"text":"How many legs does a fruit fly have?"},dict(current=None,catalog=[]),read_only=True)
                server.app.calibrating=False
                # Last frame under the former origin can still have a nonzero TTL.
                server.app.agent_pose_valid_after=float("inf")
                plan(server.agent,{"language":"en","topic_fact":"six legs"},{"narrate":None})
        for call in calls:
            context=scene(call["messages"][0]["content"])
            self.assertIsNone(context["pose"])
            self.assertEqual(context["tools"],[])
            self.assertNotIn("tools",call)

    @unittest.skipUnless(shutil.which("node"),"Node required for the offline voice adapter")
    def test_local_worker_receives_private_scene_and_the_right_user_input(self):
        # Substitute only the GGUF binding: run the real Python pipe and Node worker.
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            binding=folder/"recorder.mjs"
            binding.write_text("""
import {appendFileSync} from 'node:fs';
export const getLlama=async()=>({loadModel:async()=>({createContext:async()=>({getSequence:()=>({clearHistory(){}})})})});
export class LlamaChatSession {
  constructor({systemPrompt}){this.system=systemPrompt}
  setChatHistory(history){this.system=history[0].text}
  async prompt(input){
    if(typeof input!=='string')throw Error('missing model input');
    appendFileSync(new URL('./wire', import.meta.url),JSON.stringify([this.system,input])+'\\n');
    return input.includes('"task":"free_plan"')?'{"name":"wait","args":{"seconds":3}}':'A fruit fly.';
  }
  dispose(){}
}
""")
            local=LocalCompletion(Path(__file__).resolve().parents[1],dict(node=shutil.which("node"),binding=binding,model=folder/"fixture"))
            try:
                positions=iter([frame(x,7)["pose"] for x in (.5,.6,.7)])
                agent=VisitorAgent(local_model=local,read_position=lambda:{k:v for k,v in next(positions).items() if k!="ttl_ms"})
                agent.reply({"text":"Why do flies like fruit?"},dict(current=None,catalog=[]))
                self.assertEqual(plan(agent,{"language":"en"},{"wait":None}),("wait",3))
                self.assertEqual(plan(agent,{"language":"en","topic_fact":"six legs"},{"narrate":None}),("narrate","A fruit fly."))
            finally:
                local.close()
            chat,planner,writer=[json.loads(s) for s in (folder/"wire").read_text().splitlines()]
        for (prompt,_),x,menu in zip([chat,planner,writer],[.5,.6,.7],[[],["wait"],[]]):
            self.assertEqual(prompt.count(PERSONA),1)
            self.assertEqual(scene(prompt)["pose"]["forward_m"],x)
            self.assertEqual(scene(prompt)["tools"],menu)
        self.assertEqual(chat[1],"Why do flies like fruit?")
        self.assertEqual(json.loads(planner[1])["allowed_tools"][0]["function"]["name"],"wait")
        self.assertEqual(json.loads(writer[1])["topic_fact"],"six legs")
