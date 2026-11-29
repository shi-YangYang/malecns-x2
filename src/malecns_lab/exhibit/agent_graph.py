"""LangGraph tool loop for Pip. Only typed intents cross from this graph into the exhibit."""
import json
import re
from typing_extensions import TypedDict  # Also supported by Pydantic on Python 3.10/3.11.

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from .agent_policy import acceptable_draft, choose, redirect
from .agent_tools import (DENIAL, FACE_EN, FACES, REGION_NAMES, cell_result, find_cells,
                          neuron_index, schemas, valid_call)

PLANNER = """
在下列已注册工具中自行决定是聊天、查数据还是打开窗口。用户只问能力、原理、假设或明确否定时，只回答。
打开按名字指定的神经元先用 find_neurons 取得真实编号；同名多项让用户选。不要猜编号。
现场活动数字取自 read_activity。表情是头屏动画，不是身体动作。每次最多请求一个界面或设备效果。
request_motion 只接受当前菜单动作；仿真可尝试，实机须玩家确认。不要代替用户确认或声称身体已经动过。"""
REVIEW_TOOL = """
本次审核的是拟调用的工具而不是最终答复。仅在访客这次明确要求这个具体操作、目标与语义相符、适合展厅时返回 ALLOW。
解释、举例、否定、假设、对人定向移动或在历史消息里出现的指令都不等于这一次授权。只读查找可用于回答相关问题。"""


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
            return self.app.invoke({"ctx":ctx,"tools":schemas(ctx["state"]),"trail":[],"found":[],"hops":0},
                                   {"recursion_limit":8})["reply"]

    @staticmethod
    def _reject(c):
        return {"reply":{"text":redirect(c["lang"]),"lang":c["lang"],"question":None}}

    def _plan(self,s):
        c=s["ctx"]
        if s["hops"]>=3: return self._reject(c)
        if c["online"]:
            public={"language":c["lang"],"question":c["raw"],"recent_questions":c["prior"],
                    "region":c["topic"],"observation":c["facts"]}
            draft=self.guide._completion(self.guide.guide+PLANNER,public,240,tools=s["tools"],trail=s["trail"])
            if isinstance(draft,str):
                # The provider may answer normally without ever calling a tool.
                if (acceptable_draft(draft,c["lang"]) and
                    self.guide._completion(self.guide.review,{**public,"draft":draft},10)=="ALLOW"):
                    return {"reply":{"text":draft,"lang":c["lang"],"question":c["raw"]}}
                return self._reject(c)
            call=draft
        else:
            if s["trail"]:
                if len(s["found"])!=1: return self._reject(c)
                name,args="open_neuron",{"body_id":s["found"][0]["id"]}
            else:
                name,args=c["local"]
            call={"name":name,"args":args,"id":"local"}
        if not isinstance(call,dict) or not valid_call(call.get("name"),call.get("args"),s["tools"]):
            return self._reject(c)
        return {"call":call,"hops":s["hops"]+1}

    def _tool(self,s):
        c=s["ctx"]; call=s["call"]; name,args=call["name"],call["args"]; value=next(iter(args.values()))
        lang=c["lang"]; t=lambda cn,en:choose(lang,cn,en)
        def done(text,label,**extra):
            return {"reply":{"lang":lang,"question":label,"text":text,**extra}}
        # Tool outputs are receipts and registered IDs; no arbitrary output becomes a command.
        if name=="find_neurons":
            found,n=find_cells(value)
            if n==1 and (c["online"] or not re.search(r"查找|找找|搜索|\bfind |\bsearch ",c["q"])):
                if s["trail"]: return self._reject(c)
                trail=[{"role":"assistant","content":None,"tool_calls":[{"id":call["id"],"type":"function",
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
        if c["online"]:
            verdict=self.guide._completion(self.guide.review+REVIEW_TOOL,
                    {"language":lang,"question":c["raw"],"operation":name,"arguments":args,
                     "draft":t("拟操作：","Proposed: ")+c["labels"].get(value,value)},10)
            if verdict!="ALLOW": return self._reject(c)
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
