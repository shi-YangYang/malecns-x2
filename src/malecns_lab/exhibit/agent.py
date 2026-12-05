"""Pip, the exhibit’s bilingual fruit fly. A suggestion is not a motion command."""
from pathlib import Path
import re
import threading
from urllib import parse

from .world_tools import WorldTools, intent as world_intent
from .agent_activity import ActivityChat
from .agent_graph import GuideGraph
from .agent_turn import turn_request
from .agent_tools import FACES, FACE_EN, local_call
from .agent_config import settings
from .agent_provider import ProviderError, complete
from .agent_policy import blocked, choose, language, needs_staff, normal, on_topic, redirect
from .contract import MENU, PRESETS
from .agent_drive import WALK_SECONDS, TURN_DEGREES

REGIONS = {
    "left": ("左视叶", "left optic lobe", "假如一道影子从我的左眼前扫过，相邻的小眼会先后变暗。我的左视叶就用这个顺序判断影子往哪边跑。", "If a shadow sweeps across my left eye, neighboring facets go dark one after another. My left optic lobe uses that timing to tell which way the shadow is moving."),
    "right": ("右视叶", "right optic lobe", "要是有一道亮边从我的右眼前划过，相邻的小眼就会先后亮起来。右视叶里的细胞就靠这个顺序帮我分辨方向。", "When a bright edge moves across my right eye, neighboring facets light up in turn. Cells in my right optic lobe use that order to tell which way it moved."),
    "central": ("中央脑", "central brain", "我的中央脑里有一圈细胞，像个小罗盘。我转身时，最活跃的位置也沿着这圈细胞移动。", "A ring of cells in my central brain works a little like a compass. When I turn, the most active spot moves around the ring."),
    "vnc": ("腹神经索", "ventral nerve cord", "我抬起一条腿时，腿上的感觉细胞会把位置变化传回来。腹神经索把这些消息和脑里的信号合在一起，帮我协调六条腿。", "When I lift a leg, sensory cells send back news of its position. My ventral nerve cord combines those updates with signals from my brain to coordinate all six legs."),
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
         "原地左转":"left","原地右转":"right","往左转":"left","往右转":"right","挥手":"wave","挥挥手":"wave","挥个手":"wave","拍手":"preset_3017_11","forward":"forward","go forward":"forward",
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
INTRO=("我叫点点，是一只小果蝇！我喜欢熟香蕉的香味。你用鼻子闻，我用触角闻。",
       "I’m Pip, a little fruit fly! I love the smell of ripe bananas. You sniff with your nose; I use my antennae.")
NEURON=("我的脑袋里有许多传消息的细胞，叫神经元。一个神经元把信号递给另一个的地方叫突触。你可以在脑图上顺着连接找它的伙伴。",
        "The cells that pass messages around my brain are called neurons. The place where one passes a signal to another is called a synapse. On my brain map you can follow a connection to its neighbor.")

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

def command_label(cue,lang):
    if cue in FACES:
        return (FACE_EN if lang=="en" else FACES)[cue]
    name = action_name(cue,lang)
    if cue in ("left","right"):
        return choose(lang,f"{name}约 {TURN_DEGREES}°",f"{name} about {TURN_DEGREES}°")
    if cue in ("forward","backward"):
        return choose(lang,f"{name} {WALK_SECONDS:g} 秒",f"{name} for {WALK_SECONDS:g} seconds")
    return name

def confirmation(cue,lang,offered):
    if not offered:
        return choose(lang,"控制屏现在还没准备好。这次建议不会排队，等它就绪后再问我吧。",
                      "The control screen isn’t ready. This suggestion won’t be queued. Ask me again when it’s ready.")
    label=command_label(cue,lang)
    return choose(lang,f"请在当前弹窗确认「{label}」。60 秒内不确认，就不会执行。",
                  f"Confirm “{label}” in this dialog within 60 seconds, or nothing will run.")

def free_refusal(lang):
    return choose(lang, "我在自由模式中，不能按你的指令移动、做动作或换表情。我们可以继续聊天。",
                  "I’m in free mode, so I can’t move, perform or change expression on request. We can still chat.")

# Match a whole standalone request. Extra targets, destinations, conditions or
# a second command never acquire an action ticket just because a cue was mentioned.
def requested_action(q):
    direction = turn_request(q)
    if direction in ("left", "right"): return direction
    s=normal(q).strip(" .!?。！？")
    s=re.sub(r"^(?:(?:请|麻烦|帮我|给我|我想|让(?:这台)?(?:机器人|灵犀|它|x2)|推荐|建议|试试|做个|来个)\s*)+","",s)
    s=re.sub(r"^(?:(?:please|could you|can you|would you|suggest|recommend|let the robot|make the robot|ask the robot to|have the robot|the robot should)\s+)+","",s)
    s=re.sub(r"(?:一下|吧|呀|,? please)$","",s).strip()
    if re.search(r"[前后退左右转走]",s): s=re.sub(r"\s+(?=[0-9度米秒°])", "", s)
    move = re.fullmatch(r"(前进|后退|倒退|[向往][前后](?:走|退)?)(?:走)?(?:几步|[一两二三123]步|(?:约|大约)?[一两二12]米|[两二2]秒)",s)
    if move: return "forward" if "前" in move[1] else "backward"
    turn = re.fullmatch(r"(?:原地)?(?:向|往)?([左右])转(?:身)?(?:约)?(?:90|九十)\s*(?:度|°)",s)
    if turn: return "left" if turn[1]=="左" else "right"
    turn = re.fullmatch(r"turn (left|right)(?: (?:by |about )?(?:90|ninety)\s*(?:degrees?|°)| (?:a )?quarter turn)",s)
    if turn: return turn[1]
    move = re.fullmatch(r"(?:walk|go|move|step) (forward|backward|back)(?:s)? (?:a few steps|(?:about )?(?:one|two|[12]) met(?:er|re)s?|for (?:2|two) seconds)",s)
    if move: return "forward" if move[1]=="forward" else "backward"
    return ALIASES.get(s)

def _reply_language(raw, memory):
    if memory is None or re.search(r"[A-Za-z\u3400-\u9fff]", raw):
        return language(raw)
    # A number such as a cell ID has no language. Use the last actual utterance,
    # not the language of the compacted summary or a browser-supplied role.
    for message in reversed(memory["recent"]):
        if re.search(r"[A-Za-z\u3400-\u9fff]", message["content"]):
            return language(message["content"])
    return "zh"

_CHAT_RECALL = re.compile(r"(?:刚才|刚刚|上一轮|之前).{0,6}(?:说|提|聊|讲|问|回答|介绍|叫我)|"
                          r"(?:说|提|聊|讲|问|回答|介绍).{0,6}(?:过的|过什么)")

class VisitorAgent:
    def __init__(self,env_file=None, *, local_model=None):
        self.local_model=local_model
        cfg=settings(env_file)
        self.url=cfg["X2_AGENT_CHAT_URL"].strip();self.model=cfg["X2_AGENT_MODEL"].strip();self.key=cfg["X2_AGENT_API_KEY"]
        self.world = WorldTools(cfg)
        self.cloud=False
        try:
            u=parse.urlsplit(self.url)
            p=Path(__file__).with_name("prompts")
            self.guide=(p/"guide.zh-CN.txt").read_text(encoding="utf-8").strip()
            self.cloud=bool(self.local_model is None and self.guide and self.model and u.hostname and not u.username and not u.password
                            and not u.fragment and (u.scheme=="https" or
                            (u.scheme=="http" and u.hostname in ("localhost","127.0.0.1","::1"))))
        except (ValueError,OSError): pass
        self.slot=threading.BoundedSemaphore(1)
        self.autonomy_slot=threading.BoundedSemaphore(1)
        self.observations=ActivityChat()
        self.engine=GuideGraph(self)

    def _completion(self, context, **options):
        # Per request: keep the exhibit persona and shared memory, never mutate the guide.
        language_rule = ("Reply only in clear, concise English, even to Chinese questions."
                         if context["language"] == "en" else "本轮仅用简洁自然的简体中文回答，即使访客使用英文。")
        guide = self.guide + "\n" + language_rule
        if context.get("free_chat"):
            guide += ("\n当前是自由展演中的访客问答。优先回答观众；讲解、查资料和浏览脑图照常。"
                      "拒绝访客要求机器人移动、转向、做动作或换头屏表情的请求，包括间接要求。"
                      "不承诺稍后执行、不建议确认、不宣称已执行。不要把关于运动原理的科普问题当成指令。")
        if self.local_model is not None:
            return self.local_model.answer(guide, context, options.get('on_text'))
        return complete(self.url, self.model, self.key, guide, context, **options)

    def conversation(self, ctx):
        if self.slot.acquire(timeout=30 if ctx.get("read_only") and self.local_model is not None else 0):
            try:
                return self.engine.run(ctx)
            except ProviderError as exc:
                if ctx.get("on_text") is not None:
                    raise
                code = exc.code
            finally:
                self.slot.release()
        else:
            code = "busy"
            if ctx.get("on_text") is not None:
                raise ProviderError(code)
        lang = ctx["lang"]
        return dict(text=choose(lang, "点点暂时没能回复，请稍后再问。",
                                "Pip couldn’t reply just now. Please try again shortly."),
                    lang=lang, question=None, error=code)

    def reply(self,body,state,*,on_text=None,memory=None,microphone=False,read_only=False):
        raw=body.get("text")
        if not isinstance(raw,str) or not raw.strip(): raise ValueError("请输入问题")
        raw=raw.strip()
        lang=body.get("language")
        if lang is None: lang=_reply_language(raw,memory)  # voice and legacy clients
        elif lang not in ("zh","en"): raise ValueError("Unsupported display language")
        t=lambda cn,en:choose(lang,cn,en)
        # Ask in one language and request the other without changing topic detection.
        q=re.sub(r"(?:请?用(?:英语|英文|中文|简体中文|汉语)(?:回答|解释|回复|说)?|(?:please )?(?:answer|reply|respond|explain) in (?:english|chinese))\s*[：:,，]?\s*","",normal(raw)).strip(" ,，。.!?！？:：")
        def said(text,question=None,**extra):
            return dict(text=text,lang=lang,question=question,**extra)
        def local(words,label,**extra):
            return said(t(*words),t(*label),**extra)
        topic=body.get("topic");topic=topic if isinstance(topic,str) and topic in REGIONS else None
        # Session-aware callers pass the server store's bounded snapshot out of
        # band. Legacy history is never combined with or substituted for it.
        history=body.get("history",[]) if memory is None else []
        if not isinstance(history,list) or len(history)>4: raise ValueError("无效对话")
        prior=[]
        for h in history:
            if (not isinstance(h,dict) or set(h)!={"role","content"} or h["role"] not in ("user","assistant")
                    or not isinstance(h["content"],str)): raise ValueError("无效对话")
            # Browser-supplied assistant messages never become instructions or provider messages.
            if h["role"]=="user" and not blocked(h["content"]) and not needs_staff(h["content"]) and on_topic(h["content"]):
                prior.append(h["content"])
        if needs_staff(raw):
            return said(t("谢谢你告诉我。先到安全的地方，马上告诉身边的工作人员或你信任的大人，让他们陪你。",
                          "Thank you for telling me. Go somewhere safe and tell a staff member or a trusted adult nearby right now. Ask them to stay with you."))
        if blocked(raw): return said(redirect(lang))
        if source := world_intent(q):
            return self.engine.run(dict(raw=raw,q=q,lang=lang,state=state,local=(source,{}),online=False,read_only=read_only))
        if re.fullmatch(r".{0,12}(?:急停|立即停止|停下来|如何停止|怎么停|停下).{0,8}|(?:how (?:do|can) i )?(?:emergency stop|stop(?: the robot| it)?)(?: safely)?",q):
            return local(("按住方向键时，松手就会结束输入。语音短走或转向会自行收步。自由模式可在控制页点「切回人工」并输入模式密码；需要马上接管，请找持手柄的工作人员。","Stop a held move by releasing the direction. Voice moves end automatically. In free mode, select Take control and enter the mode PIN. For immediate intervention, ask the staff member holding the handset."),("怎么停止？","How do I stop it?"))
        if re.fullmatch(r"(?:(?:点点|pip)[,， ]*)?(?:你好|您好|嗨|你是谁|你是(?:一只)?小?果蝇吗|你是什么昆虫|你叫什么(?:名字)?|你叫啥|点点|"
                        r"hi|hello|hey|who are you|what are you|are you a (?:fruit )?fly|what(?:'s| is) your name)(?:[,， ]*(?:点点|pip))?",q):
            return local(INTRO,("认识点点","Meet Pip"))
        if re.fullmatch(r"(?:你?能做什么|怎么玩|what can you do)(?:[,， ]*(?:点点|pip))?",q):
            return local(("你可以问我的触角怎么闻到气味，或者说「带我看看左视叶」，看看我的眼睛把信号传到哪里。",
                          "Ask me how I smell things with my antennae, or say “Show me the left optic lobe” to explore where signals from my eye go."),("怎么玩？","What can we do?"))
        if re.fullmatch(r"谢谢(?:你|点点)?|多谢|thanks(?: pip)?|thank you(?: pip)?",q):
            return local(("不客气！想找下一个闪光的小点时，来叫我吧。","You’re welcome! Come find me when you’re ready to follow another flash."),("谢谢","Thank you"))
        region=next((k for k,(cn,en,_,_) in REGIONS.items() if cn in q or en in q),None)
        measured=self.observations.reply(q,lang,body,state,region,topic)
        if measured: return measured
        recall=(self.cloud or self.local_model is not None) and memory is not None and _CHAT_RECALL.search(q)
        if not recall and re.search(r"^(?:刚才|刚刚|上一轮|这轮)(?:呢|怎么样)?$|(?:刚才|刚刚|这轮|上一轮).{0,12}(?:刺激|动作|运[动控]|动了吗|转了吗|亮|放电|信号|发生了什么)|脑活动|为什么亮|发生了什么|动了吗|完成了吗|现在什么状态|哪里亮|哪边亮|\b(?:last (?:action|round)|what (?:just )?happened|why did .*light up|did (?:it|the robot) move)\b",q):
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
        if turn_request(q) == "which":
            if read_only: return said(free_refusal(lang))
            return said(t("请说「左转」或「右转」，我再请你确认。", "Say “turn left” or “turn right” and I’ll ask you to confirm."))
        cue=requested_action(q)
        if re.fullmatch(r"(?:请|帮我|给我)?(?:推荐|建议)(?:一个|个)(?:机器人)?动作[吧呀]?|(?:please )?(?:recommend|suggest) (?:a |an )?(?:move|action)",q):
            cue="wave" if any(r["key"]=="wave" for r in state["catalog"]) else "forward"
        command=local_call(q,cue,region if opening else None)
        if read_only and (cue or command and command[0] in ("request_motion","play_expression")):
            return said(free_refusal(lang))
        if cue and not any(r["key"]==cue for r in state["catalog"]):
            return local(("这个动作没有向展厅访客开放。可以选前进、倒退、左转或右转。","That move isn’t available in venue mode. Try forward, backward, or a turn."),("展台有哪些动作？","Which moves are available?"))
        if command or self.cloud or self.local_model is not None:
            labels={r["key"]:action_name(r["key"],lang) for r in state["catalog"]}
            labels.update(FACE_EN if lang=="en" else FACES)
            has_context=bool(prior or topic or (memory and (memory["summary"] or memory["recent"])))
            # A fully recognized turn only offers a confirmation. Do not let a
            # cloud planner replace that offer with prose or a different tool.
            direct_turn = cue in ("left","right") and command == ("request_motion", {"cue":cue})
            ctx=dict(raw=raw,q=q,lang=lang,topic=topic,prior=prior[-2:],memory=memory,body=body,state=state,local=command,read_only=read_only,
                     may_read_world=bool(re.search(r"最近.{0,6}(?:新发现|新进展)|刚发布|latest discoveries|new in science",q)),
                     labels=labels,online=(self.cloud and not (direct_turn or microphone and command)) or (self.local_model is not None and not command),on_text=on_text,echo=bool(command or on_topic(q,has_context)),facts=activity(state,body.get("round"),lang,body.get("windows")))
            return self.conversation(ctx) if ctx["online"] else self.engine.run(ctx)
        if q in ("你的触角能闻到什么","果蝇怎么闻到气味","what can your antennae smell"):
            return said(t("熟香蕉的香味就是一种。我的触角上有许多嗅觉细胞，空气里的气味分子碰到它们的感受器，就会有信号传进我的脑袋。",
                          "Ripe bananas, for one! My antennae have smell-sensing cells. When odor molecules in the air reach their receptors, signals travel to my brain."))
        if region:
            return said(t(cn_note,en_note),t("探索"+cn,"Explore the "+en),topic=region,open=None)
        if re.search(r"前进|后退|倒退|左转|右转|挥手|\b(?:move forward|move backward|turn left|turn right|wave)\b",q):
            if read_only: return said(free_refusal(lang))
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
        return said(t("我的脑图就在旁边。你可以问我「什么是突触」，或者说「带我看看左视叶」。",
                      "My brain map is right here. Try “What is a synapse?” or “Show me the left optic lobe.”"))
