"""LangGraph tool loop for Pip. Only typed intents cross from this graph into the exhibit."""
import json
import re
from typing_extensions import TypedDict  # Also supported by Pydantic on Python 3.10/3.11.

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from .world_tools import DESCRIPTIONS as WORLD_READS
from .agent_policy import choose, redirect
from .agent_tools import (DENIAL, FACE_EN, FACES, REGION_NAMES, cell_result, find_cells,
                          neuron_index, schemas, valid_call)

def _intent(s):
    if s["trail"] and len(s["found"]) == 1:
        return "open_neuron", {"body_id": s["found"][0]["id"]}
    return s["ctx"].get("local")


def _matches(call, intent):
    if not intent or call["name"] != intent[0]:
        return False
    if call["name"] == "find_neurons":
        return call["args"]["query"].casefold() == intent[1]["query"].casefold()
    return call["args"] == intent[1]


class Turn(TypedDict, total=False):
    ctx: dict
    tools: list
    trail: list
    found: list
    hops: int
    call: dict
    reply: dict


class GuideGraph:
    def __init__(self, guide):
        self.guide=guide
        graph=StateGraph(Turn)
        graph.add_node("plan",self._plan); graph.add_node("tool",self._tool)
        graph.add_edge(START,"plan")
        graph.add_conditional_edges("plan",lambda s: END if s.get("reply") is not None else "tool",[END,"tool"])
        graph.add_conditional_edges("tool",lambda s: END if s.get("reply") is not None else "plan",[END,"plan"])
        self.app=graph.compile()

    def run(self, ctx):
        # Public kiosk conversations are ephemeral: no hosted tracer, threads or checkpointer.
        with tracing_context(enabled=False):
            return self.app.invoke({"ctx":ctx,"tools":schemas(ctx["state"], read_only=ctx.get("read_only",False)),"trail":[],"found":[],"hops":0},
                                   {"recursion_limit":8})["reply"]

    @staticmethod
    def _reject(c):
        return {"reply":{"text":redirect(c["lang"]),"lang":c["lang"],"question":None}}

    def _plan(self,s):
        c=s["ctx"]
        if s["hops"]>=3: return self._reject(c)
        intent = _intent(s)
        if c["online"]:
            public = {"language": c["lang"], "question": c["raw"],
                      "region": c["topic"]}
            if c.get("neural_observation"): public["observation"] = c["neural_observation"]
            if c.get("read_only"): public["free_chat"] = True
            if c["memory"] is None:
                public["recent_questions"] = c["prior"]  # Legacy clients, filtered questions only.
            else:
                # Serialize inside the visitor payload, never as a system, tool or assistant turn.
                public["conversation"] = c["memory"]
            offered = [t for t in s["tools"] if intent and t["function"]["name"] == intent[0]]
            if not intent and c.get("may_read_world"):
                offered = [t for t in s["tools"] if t["function"]["name"] in WORLD_READS]
            result = self.guide._completion(public, robot_event=c.get("robot_event"), tools=offered, trail=s["trail"], on_text=c.get("on_text"))
            if isinstance(result, str):
                if offered and not intent and c.get("may_read_world"):
                    result = choose(c["lang"],"这次没有查到经核实的进展。","I didn’t verify a recent update this time.")
                if intent and intent[0] in ("request_motion", "play_expression", "open_neuron", "open_region"):
                    # No completed tool call means no effect: only a local receipt can describe execution.
                    result = choose(c["lang"], "这次没有发送操作。", "No operation was sent this time.")
                return {"reply": {"text": result, "lang": c["lang"], "question": c["raw"] if c["echo"] else None}}
            call = result
        else:
            if not intent:
                return self._reject(c)
            call = {"name": intent[0], "args": intent[1], "id": "local"}
        if (not valid_call(call.get("name"), call.get("args"), s["tools"]) or not (_matches(call, intent) or
                not intent and c.get("may_read_world") and call["name"] in WORLD_READS)):
            return self._reject(c)
        return {"call":call,"hops":s["hops"]+1}

    def _tool(self,s):
        c=s["ctx"]; call=s["call"]; name,args=call["name"],call["args"]; value=next(iter(args.values()),None)
        lang=c["lang"]; t=lambda cn,en:choose(lang,cn,en)
        def done(text,label,**extra):
            return {"reply":{"lang":lang,"question":label,"text":text,**extra}}
        # Tool outputs are receipts and registered IDs; no arbitrary output becomes a command.
        if name in WORLD_READS:
            if DENIAL.search(c["q"]): return self._reject(c)
            item = self.guide.world.lookup(name,lang)
            return done(self.guide.world.describe(item,lang),c["raw"],**({"source":item["url"]} if item["available"] else {}))
        if name=="find_neurons":
            found,n=find_cells(value)
            if n==1 and not re.search(r"查找|找找|搜索|\bfind |\bsearch ",c["q"]):
                if s["trail"]: return self._reject(c)
                trail=[{"role":"assistant","content":call.get("content"),
                       **({"reasoning_content":call["reasoning_content"]} if call.get("reasoning_content") else {}),
                       "tool_calls":[{"id":call["id"],"type":"function",
                       "function":{"name":name,"arguments":json.dumps(args)}}]},
                       {"role":"tool","tool_call_id":call["id"],"content":json.dumps(found)}]
                return {"trail":trail,"found":found,"call":None}
            return {"reply":{"lang":lang,"question":t("查找神经元","Find a neuron"),**cell_result(found,n,lang)}}
        if name=="read_activity":
            q=("那两边呢" if value=="both" else "那"+REGION_NAMES[value][0]+"呢" if value in REGION_NAMES else "这里呢") if c["body"].get("focus") else (
                "刚才哪边亮了" if value=="both" else "刚才这里为什么亮了" if value=="here" else "刚才"+REGION_NAMES[value][0]+"为什么亮了")
            return {"reply":self.guide.observations.reply(q,lang,c["body"],c["state"],value if value in REGION_NAMES else None,c["topic"])}
        if DENIAL.search(c["q"]): return self._reject(c)
        if name=="open_neuron":
            ids,_=neuron_index()
            if (value not in ids or not (re.search(r"(?<!\d)"+value+r"(?!\d)",c["raw"]) or
                                        any(cell["id"]==value for cell in s["found"]))):
                return {"reply":{"lang":lang,"question":t("查找神经元","Find a neuron"),**cell_result([],0,lang)}}
        if name=="open_region":
            label=t(*REGION_NAMES[value])
            return done(t("一起看看"+label+"。","Let’s explore the "+label+"."),t("探索"+label,"Explore the "+label),topic=value,open=value)
        if name=="open_neuron":
            cell=ids[value]; tag=(cell["type"]+" · " if cell["type"] else "")+value
            return done(t("找到这个神经元了："+tag+"。","I found this neuron: "+tag+"."),t("打开神经元 "+value,"Open neuron "+value),cell=cell)
        if name=="play_expression":
            label=t(FACES[value],FACE_EN[value])
            return done("",t("播放表情："+label,"Play expression: "+label),face=value)
        if name=="request_motion":
            label=c["labels"][value]
            return done("",t("请求动作："+label,"Request: "+label),suggest=value)
        return self._reject(c)
