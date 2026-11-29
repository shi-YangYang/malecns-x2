"""Pip, a bilingual public-exhibit guide. A suggestion is not a motion command."""
import json
from pathlib import Path
import re
import threading
from urllib import parse, request

from .agent_activity import ActivityChat
from .agent_graph import GuideGraph
from .agent_tools import FACES, FACE_EN, local_call
from .agent_config import settings
from .agent_policy import acceptable_draft, blocked, choose, language, needs_staff, normal, on_topic, redirect
from .contract import MENU, PRESETS
from .drive import DIRECTIONS

REGIONS = {
    "left": ("左视叶", "left optic lobe", "左眼的一排小眼先后变亮或变暗。左视叶接过这些变化，帮果蝇判断影子往哪边移动。", "As a shadow passes the left eye, tiny facets grow dark one after another. The left optic lobe uses that timing as a clue to movement."),
    "right": ("右视叶", "right optic lobe", "一道亮边从右眼前划过，旁边的小眼会先后亮起来。右视叶里的细胞利用这个顺序分辨移动方向。", "A bright edge lights up neighboring facets of the right eye in turn. Cells in the right optic lobe use that order to tell which way it moved."),
    "central": ("中央脑", "central brain", "中央脑里有一圈细胞，活动起来像个小罗盘。果蝇转身时，最活跃的位置也沿着这圈细胞移动。", "One ring of cells in the central brain works a little like a compass. As a fly turns, the most active spot moves around the ring."),
    "vnc": ("腹神经索", "ventral nerve cord", "果蝇抬腿时，腿上的感觉细胞会传回位置变化。腹神经索把这些消息和脑的信号结合起来，协调六条腿。", "As a fly lifts a leg, sensory cells send an update about its position. The ventral nerve cord combines those updates with signals from the brain to coordinate six legs."),
}
EN = {"forward":"move forward","backward":"move backward","left":"turn left","right":"turn right","idle":"stay still"}
_VERBS={1001:"raise {hand}",1002:"wave {hand}",1003:"shake hands with {hand}",1004:"blow a kiss with {hand}",
        1007:"make a heart with {hand}",1008:"high-five with {hand}",1010:"hold out {hand}",
        1011:"wave {hand} at chest level",1013:"salute with {hand}",3001:"bow",3007:"make a light wave",
        3008:"give a hug",3009:"cross both hands",3011:"cheer",3017:"clap",3024:"scratch your head",
        3025:"scratch your bottom",3031:"wave goodbye"}
for _key,_p in PRESETS.items():
    EN[_key]=_VERBS[_p["motion"]].format(hand={1:"your left hand",2:"your right hand",3:"both hands"}.get(_p["area"],"both hands"))
CN={r["key"]:r["label"] for r in MENU}
ALIASES={**{v:k for k,v in CN.items()}, **{v:k for k,v in EN.items() if k in CN},
         "后退":"backward","往后走":"backward","往前走":"forward","向前走":"forward","向左转":"left","向右转":"right",
         "挥手":"wave","挥挥手":"wave","挥个手":"wave","拍手":"preset_3017_11","forward":"forward","go forward":"forward",
         "walk forward":"forward","go backward":"backward","back up":"backward","backward":"backward","wave":"wave",
         "wave a hand":"wave","clap your hands":"preset_3017_11","high five":"preset_1008_2"}
PHASES={"stimulus":("正在计算这一轮的神经活动","the model is computing neural activity"),
        "decoded":("已经读出信号，还在等执行端","the signal was decoded; body feedback is still pending"),
        "sent":("已发出动作请求，还没有确认身体动过","the request was sent, but movement has not been confirmed"),
        "measured":("已收到身体运动的反馈","the exhibit measured body movement"),
        "stopping":("正在收步，还没确认停稳","the robot is slowing down; a standstill is not yet confirmed"),
        "completed":("动作已完成","completion was confirmed"),"stopped":("已确认停稳","a standstill was confirmed"),
        "held":("没有发出动作","no motion was sent"),"cancelled":("本轮已取消","the interaction was cancelled"),
        "yielded":("手柄已接管","the handset took over"),"failed":("没有确认动作完成","completion was not confirmed")}
INTRO=("你好，我叫点点！名字来自脑图里一闪一闪的小点。我喜欢跟你一起找线索。想先看左视叶吗？",
       "Hi, I’m Pip! I’m named for the little dots that light up on this map. I love following clues. Shall we start with the left optic lobe?")
NEURON=("神经元像小小的消息接力员。一个细胞把信号传给另一个细胞的地方叫突触。在脑图里，你可以顺着连接去看它的伙伴。",
        "A neuron is a cell that passes signals along. The place where one cell passes a signal to another is called a synapse. On the map you can follow a connection to its neighbor.")

def action_name(cue,lang):
    return (EN if lang=="en" else CN).get(cue,choose(lang,"动作","an action"))

def activity(state, visible_round, lang="zh", windows=None):
    cur=state.get("current") or {}
    if not visible_round or cur.get("id")!=visible_round:
        return choose(lang,"这次对话还没有看到一轮动作。去控制屏试一个方向，再问我刚才发生了什么吧。",
                      "We haven’t seen an action in this conversation yet. Try a direction on the control screen, then ask what happened.")
    label=action_name(cur["cue"],lang)
    parts=[choose(lang,f"这轮你选了「{label}」。",f"You chose “{label}”. ")]
    frames=cur.get("frames") or []
    if windows is not None:
        frames=frames[:max(0,windows)] if type(windows) is int else []
    graph=(state.get("graph") or {}).get("sha256")
    if graph and any(f.get("graph_sha256")!=graph for f in frames): frames=[]
    if frames:
        count=sum(f["spikes"] for f in frames)
        parts.append(choose(lang,f"截至目前，模型在这轮记录到 {count:,} 次放电。",f"The model has recorded {count:,} spikes so far. "))
        groups={"R16_L":("左侧感光细胞","left photoreceptors"),"R16_R":("右侧感光细胞","right photoreceptors"),
                "L1L2_L":("左侧视觉中继细胞","left visual relay cells"),"L1L2_R":("右侧视觉中继细胞","right visual relay cells")}
        totals={k:sum(f["group_spikes"][k] for f in frames) for k in groups
                if all(k in (f.get("group_spikes") or {}) for f in frames)}
        k=max(totals,key=totals.get,default=None)
        if len(totals)==len(groups) and totals[k] and list(totals.values()).count(totals[k])==1:
            parts.append(choose(lang,"在观察的四组视觉细胞里，"+groups[k][0]+"放电最多。",f"Of the four visual groups being observed, the {groups[k][1]} fired most. "))
    if cur.get("decoded") in CN:
        label=action_name(cur["decoded"],lang)
        parts.append(choose(lang,f"从信号读出的是「{label}」。",f"The decoded signal was “{label}”. "))
    phase=choose(lang,*PHASES.get(cur.get("phase"),("还在等反馈","feedback is pending")))
    parts.append(choose(lang,"目前"+phase+"。","Robot status: "+phase+"."))
    return "".join(parts)

def confirmation(cue,lang,offered):
    if not offered:
        return choose(lang,"控制屏现在还没准备好。这次建议不会排队，等它就绪后再问我吧。",
                      "The control screen isn’t ready. This suggestion won’t be queued. Ask me again when it’s ready.")
    label=action_name(cue,lang)
    return choose(lang,f"请到控制屏确认「{label}」。60 秒内没有确认，机器人就不会执行。"+("按住执行，松开就停。" if cue in DIRECTIONS else ""),
                  f"Confirm “{label}” on the control screen within 60 seconds, or nothing will run. "+("Hold to move; release to stop." if cue in DIRECTIONS else "")).rstrip()

# Match a whole standalone request. Extra targets, destinations, conditions or
# a second command never acquire an action ticket just because a cue was mentioned.
def requested_action(q):
    s=normal(q).strip(" .!?。！？")
    s=re.sub(r"^(?:(?:请|麻烦|帮我|给我|我想|让(?:这台)?(?:机器人|灵犀|它|x2)|推荐|建议|试试|做个|来个)\s*)+","",s)
    s=re.sub(r"^(?:(?:please|could you|can you|would you|suggest|recommend|let the robot|make the robot|ask the robot to|have the robot|the robot should)\s+)+","",s)
    s=re.sub(r"(?:一下|吧|呀|,? please)$","",s).strip()
    return ALIASES.get(s)

class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args): return None

class VisitorAgent:
    def __init__(self,env_file=None):
        cfg=settings(env_file)
        self.url=cfg["X2_AGENT_CHAT_URL"].strip();self.model=cfg["X2_AGENT_MODEL"].strip();self.key=cfg["X2_AGENT_API_KEY"]
        self.cloud=False
        try:
            u=parse.urlsplit(self.url)
            p=Path(__file__).with_name("prompts")
            self.guide=(p/"guide.zh-CN.txt").read_text(encoding="utf-8").strip()
            self.review=(p/"review.zh-CN.txt").read_text(encoding="utf-8").strip()
            self.cloud=bool(self.guide and self.review and self.model and u.hostname and not u.username and not u.password
                            and not u.fragment and (u.scheme=="https" or
                            (u.scheme=="http" and u.hostname in ("localhost","127.0.0.1","::1"))))
        except (ValueError,OSError): pass
        self.slot=threading.BoundedSemaphore(1)
        self.observations=ActivityChat()
        self.engine=GuideGraph(self)

    def _completion(self,system,data,budget,*,tools=None,trail=()):
        messages=[{"role":"system","content":system},{"role":"user","content":json.dumps(data,ensure_ascii=False)}]
        payload={"model":self.model,"messages":messages+list(trail),"max_tokens":budget}
        if tools is not None: payload.update(tools=tools,tool_choice="auto")
        payload=json.dumps(payload).encode()
        headers={"Content-Type":"application/json"}
        if self.key: headers["Authorization"]="Bearer "+self.key
        with request.build_opener(_NoRedirect()).open(request.Request(self.url,payload,headers),timeout=6) as res:
            raw=res.read(32769)
        if len(raw)>32768: raise ValueError("oversized response")
        choice=json.loads(raw)["choices"][0]
        if not isinstance(choice,dict): raise ValueError("incomplete response")
        msg=choice["message"]
        if not isinstance(msg,dict) or msg.get("function_call"): raise ValueError("unsupported message")
        if msg.get("tool_calls"):
            calls=msg["tool_calls"]
            if (tools is None or choice.get("finish_reason")!="tool_calls" or not isinstance(calls,list) or
                    len(calls)!=1 or not isinstance(calls[0],dict)): raise ValueError("expected one registered tool")
            call=calls[0]; f=call.get("function")
            if (call.get("type")!="function" or not isinstance(f,dict) or not isinstance(call.get("id"),str)
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",call["id"]) or not isinstance(f.get("arguments"),str)
                    or len(f["arguments"])>512): raise ValueError("invalid tool call")
            return {"id":call["id"],"name":f.get("name"),"args":json.loads(f["arguments"])}
        if choice.get("finish_reason") not in (None,"stop") or not isinstance(msg.get("content"),str):
            raise ValueError("incomplete answer")
        return msg["content"].strip()

    def conversation(self,ctx):
        lang=ctx["lang"]
        if self.slot.acquire(blocking=False):
            try: return self.engine.run(ctx)
            except (OSError,ValueError,TypeError,KeyError,IndexError): pass
            finally: self.slot.release()
        # No replay through the offline action vocabulary after timeout or uncertain provider output.
        return dict(text=choose(lang,"这次没接上点点。稍后再问我吧，这次不会执行操作。",
                                "Pip didn’t get a reply this time. Please ask again; no operation was sent."),lang=lang,question=None)

    def reply(self,body,state):
        raw=body.get("text")
        if not isinstance(raw,str) or not 0<len(raw.strip())<=180: raise ValueError("问题须为 1 至 180 字")
        raw=raw.strip(); lang=language(raw)
        t=lambda cn,en:choose(lang,cn,en)
        # Ask in one language and request the other without changing topic detection.
        q=re.sub(r"(?:请?用(?:英语|英文|中文|简体中文|汉语)(?:回答|解释|回复|说)?|(?:please )?(?:answer|reply|respond|explain) in (?:english|chinese))\s*[：:,，]?\s*","",normal(raw)).strip(" ,，。.!?！？:：")
        def said(text,question=None,**extra):
            return dict(text=text,lang=lang,question=question,**extra)
        def local(words,label,**extra):
            return said(t(*words),t(*label),**extra)
        topic=body.get("topic");topic=topic if isinstance(topic,str) and topic in REGIONS else None
        history=body.get("history",[])
        if not isinstance(history,list) or len(history)>4: raise ValueError("无效对话")
        prior=[]
        for h in history:
            if (not isinstance(h,dict) or set(h)!={"role","content"} or h["role"] not in ("user","assistant")
                    or not isinstance(h["content"],str) or len(h["content"])>180): raise ValueError("无效对话")
            # Browser-supplied assistant messages never become instructions or provider messages.
            if h["role"]=="user" and not blocked(h["content"]) and not needs_staff(h["content"]) and on_topic(h["content"]):
                prior.append(h["content"])
        if needs_staff(raw):
            return said(t("谢谢你告诉我。先到安全的地方，马上告诉身边的工作人员或你信任的大人，让他们陪你。",
                          "Thank you for telling me. Go somewhere safe and tell a staff member or a trusted adult nearby right now. Ask them to stay with you."))
        if blocked(raw): return said(redirect(lang))
        if re.fullmatch(r".{0,12}(?:急停|立即停止|停下来|如何停止|怎么停|停下).{0,8}|(?:how (?:do|can) i )?(?:emergency stop|stop(?: the robot| it)?)(?: safely)?",q):
            return local(("要停止当前动作，请在控制屏点「立即停止」。聊天本身不会让机器人停下来。","Use the Stop button on the control screen. A chat message does not stop the robot."),("怎么停止？","How do I stop it?"))
        if re.fullmatch(r"(?:你好|您好|嗨|你是谁|你叫什么(?:名字)?|你叫什么|你叫啥|能做什么|怎么玩|点点|hi|hello|hey|who are you|what(?:'s| is) your name|what can you do)(?:[,， ]*(?:点点|pip))?",q):
            return local(INTRO,("认识点点","Meet Pip"))
        if re.fullmatch(r"谢谢(?:你|点点)?|多谢|thanks(?: pip)?|thank you(?: pip)?",q):
            return local(("不客气！想找下一个闪光的小点时，来叫我吧。","You’re welcome! Come find me when you’re ready to follow another flash."),("谢谢","Thank you"))
        region=next((k for k,(cn,en,_,_) in REGIONS.items() if cn in q or en in q),None)
        measured=self.observations.reply(q,lang,body,state,region,topic)
        if measured: return measured
        if re.search(r"刚才|刚刚|上一轮|这轮|脑活动|为什么亮|发生了什么|动了吗|完成了吗|现在什么状态|哪里亮|哪边亮|\b(?:last (?:action|round)|what (?:just )?happened|why did .*light up|did (?:it|the robot) move)\b",q):
            return said(activity(state,body.get("round"),lang,body.get("windows")),t("刚才发生了什么？","What just happened?"),
                        focus=self.observations.bookmark(body,state,topic))
        if not region and topic:
            if re.search(r"另一[侧边]|另一只眼|other (?:side|one)",q) and topic in ("left","right"):
                region="right" if topic=="left" else "left"
            elif re.fullmatch(r"那?[左右]边呢?",q): region="right" if "右" in q else "left"
            elif re.fullmatch(r"它(?:呢|有什么用)?|这里|进去|打开看看|再讲讲|open it|tell me more|what does it do",q): region=topic
        opening=None
        if region:
            cn,en,cn_note,en_note=REGIONS[region]
            target=rf"(?:{re.escape(cn)}|(?:the )?{re.escape(en)}|它|这里|it)"
            opening=re.fullmatch(rf"(?:请)?(?:帮我|带我|我想)?(?:看看|看一下|看一眼|打开|进入|去看|看){target}|进去|打开看看|(?:please )?(?:show me|open|explore|take me to) {target}",q)
        cue=requested_action(q)
        if re.fullmatch(r"(?:请|帮我|给我)?(?:推荐|建议)(?:一个|个)(?:机器人)?动作[吧呀]?|(?:please )?(?:recommend|suggest) (?:a |an )?(?:move|action)",q):
            cue="wave" if any(r["key"]=="wave" for r in state["catalog"]) else "forward"
        if cue and not any(r["key"]==cue for r in state["catalog"]):
            return local(("这个动作没有向展厅访客开放。可以选前进、倒退、左转或右转。","That move isn’t available in venue mode. Try forward, backward, or a turn."),("展台有哪些动作？","Which moves are available?"))
        command=local_call(q,cue,region if opening else None)
        scope=bool(command or region or on_topic(q,bool(prior or topic)) or
                   re.search(r"头屏|表情|眨(?:眨)?眼|星星眼|爱心泡泡|好奇探头|挥(?:挥)?手|打个招呼|鞠躬|鼓掌|往前(?:挪|走)|转个身|\b(?:wink|starry eyes|bow|clap|wave)\b",q))
        if command or self.cloud and scope:
            labels={r["key"]:action_name(r["key"],lang) for r in state["catalog"]}
            labels.update(FACE_EN if lang=="en" else FACES)
            ctx=dict(raw=raw,q=q,lang=lang,topic=topic,prior=prior[-2:],body=body,state=state,local=command,
                     labels=labels,online=self.cloud,facts=activity(state,body.get("round"),lang,body.get("windows")))
            return self.conversation(ctx) if self.cloud else self.engine.run(ctx)
        if region:
            return said(t(cn_note,en_note),t("探索"+cn,"Explore the "+en),topic=region,open=None)
        if re.search(r"前进|后退|倒退|左转|右转|挥手|\b(?:move forward|move backward|turn left|turn right|wave)\b",q):
            return local(("方向键要按住，松手就收步。肢体动作只点一次。想试的时候，可以说「推荐前进」。",
                          "Hold a direction to move and release it to stop. A gesture takes one tap. To try a suggestion, say “Suggest forward.”"),("怎么操作方向键？","How do the direction keys work?"))
        if re.search(r"多少|多大|how many",q) and re.search(r"脑|神经元|连接|brain|neurons?|connections?",q):
            g=state.get("graph") or {}
            if "neurons" in g and "connections" in g:
                return said(t(f"这里的模型有 {g['neurons']:,} 个神经元、{g['connections']:,} 条有向连接。脑图画的是其中一部分。",
                              f"The loaded model has {g['neurons']:,} neurons and {g['connections']:,} directed connections. The map shows a sample."),t("脑模型有多大？","How big is this model?"))
        if re.fullmatch(r"(?:什么是|介绍一下|说说)?(?:神经元|突触|神经连接)(?:是什么|有什么作用)?|what (?:is|are) (?:a |the )?(?:neurons?|synapses?)",q):
            return local(NEURON,("什么是神经连接？","What is a neural connection?"))
        if re.fullmatch(r"有哪些脑区|哪些脑区|你的大脑|脑区|(?:what|which) (?:brain )?regions (?:are there|can i explore)",q):
            return local(("中央脑、左视叶、右视叶和腹神经索都能探索。你想先去哪一处？","You can explore the central brain, either optic lobe, or the ventral nerve cord. Where shall we start?"),("有哪些脑区？","Which regions can I explore?"))
        if not on_topic(q,bool(prior or topic)): return said(redirect(lang))
        return said(t("我可以先带你看脑图。试试问「什么是突触」，或者说「带我看看左视叶」。",
                      "I can still guide you around the map. Try “What is a synapse?” or “Show me the left optic lobe.”"))
