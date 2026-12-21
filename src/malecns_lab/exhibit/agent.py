"""X, the exhibit’s bilingual character. Only this turn can request a robot tool."""
from pathlib import Path
import re
import threading
from urllib import parse

from .world_tools import WorldTools, FORECAST, WEATHER, intent as world_intent
from .weather_question import bind as bind_weather
from .visitor_interactions import interaction_call
from .agent_activity import ActivityChat
from .agent_scene import decision_prompt
from .persona_energy import PersonaEnergy
from .agent_style import PERSONA, SpokenStream, visitor_style
from .agent_receipts import asks_position, describe_event, related_event, receipt_note, system_rules
from .agent_graph import GuideGraph
from .agent_turn import turn_request
from .agent_tools import FACES, FACE_EN, local_call
from .agent_config import settings
from .agent_provider import ProviderError, complete
from .agent_policy import blocked, choose, language, needs_staff, normal, on_topic
from .contract import MENU, PRESETS
from .agent_drive import WALK_SECONDS, TURN_DEGREES

REGIONS = {
    "left": ("左视叶", "left optic lobe", "影子从果蝇左眼前扫过，相邻的小眼先后变暗。左视叶利用这个顺序判断影子移动的方向。", "As a shadow sweeps across a fly’s left eye, neighboring facets go dark one after another. The left optic lobe uses this timing to tell which way the shadow moves."),
    "right": ("右视叶", "right optic lobe", "亮边从果蝇右眼前划过，相邻的小眼先后亮起来。右视叶里的细胞利用这个顺序分辨方向。", "When a bright edge moves across a fly’s right eye, neighboring facets light up in turn. Cells in the right optic lobe use that order to tell which way it moved."),
    "central": ("中央脑", "central brain", "果蝇中央脑里有一圈细胞，像个小罗盘。果蝇转身时，最活跃的位置也沿着这圈细胞移动。", "A ring of cells in a fly’s central brain works a little like a compass. When the fly turns, the most active spot moves around the ring."),
    "vnc": ("腹神经索", "ventral nerve cord", "果蝇抬腿时，腿上的感觉细胞会把位置变化传回来。腹神经索把这些消息和脑里的信号合在一起，协调六条腿。", "When a fly lifts a leg, sensory cells relay changes in its position. The ventral nerve cord combines those updates with signals from the brain to coordinate all six legs."),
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
        "accepted":("播放器已接单，未确认播放完成","the player accepted the gesture; playback completion is unconfirmed"),
        "released":("这轮方向输入已结束","direction input ended for this round"),
        "completed":("动作已完成","completion was confirmed"),"stopped":("已确认停稳","a standstill was confirmed"),
        "held":("没有发出动作","no motion was sent"),"cancelled":("本轮已取消","the interaction was cancelled"),
        "yielded":("手柄已接管","the handset took over"),"failed":("没有确认动作完成","completion was not confirmed")}
def action_name(cue,lang):
    return (EN if lang=="en" else CN).get(cue,choose(lang,"动作","an action"))

def activity(state, visible_round, lang="zh", windows=None, *, neural_only=False):
    cur=state.get("current") or {}
    if not visible_round or cur.get("id")!=visible_round:
        if neural_only: return None
        return choose(lang,"这次对话还没有看到一轮动作。去控制屏试一个方向，再问我刚才发生了什么吧。",
                      "We haven’t seen an action in this conversation yet. Try a direction on the control screen, then ask what happened.")
    label=action_name(cur["cue"],lang)
    parts=[] if neural_only else [choose(lang,f"这轮你选了「{label}」。",f"You chose “{label}”. ")]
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
    if neural_only: return "".join(parts) or None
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

# Match a whole standalone request. Extra targets, destinations, conditions or
# a second command never trigger movement just because a cue was mentioned.
def requested_action(q):
    direction = turn_request(q)
    if direction in ("left", "right"): return direction
    s=normal(q).strip(" .!?。！？")
    s=re.sub(r"^(?:(?:请|麻烦|帮我|给我|我想|让(?:这台)?(?:机器人|灵犀|它|x2)|试试|做个|来个)\s*)+","",s)
    s=re.sub(r"^(?:(?:please|could you|can you|would you|let the robot|make the robot|ask the robot to|have the robot|the robot should)\s+)+","",s)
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
    def __init__(self,env_file=None, *, local_model=None, read_position=None, energy=None):
        self.energy = energy if energy is not None else PersonaEnergy()
        self.read_position=read_position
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

    def decision_prompt(self, guide, tools=()):
        pose = self.read_position() if self.read_position is not None else None
        # Chat, voice, tool selection and free-mode speech all cross this boundary.
        return decision_prompt(PERSONA + "\n\n" + guide, pose, tools, self.energy.mood())

    def _completion(self, context, *, robot_event=None, **options):
        # Per request: keep the exhibit persona and shared memory, never mutate the guide.
        language_rule = ("Reply only in clear, concise English, even to Chinese questions."
                         if context["language"] == "en" else "本轮仅用简洁自然的简体中文回答，即使访客使用英文。")
        guide = "\n".join((self.guide, language_rule, system_rules()))
        if context.get("observation") is not None:
            guide += "\n根据 observation 中的事实或处理结果，用自己的话回答，不照读状态码。未发出、已提交、已接收和已完成是不同状态；不能把一种说成另一种。"
        if context.get("free_chat"):
            guide += ("\n当前是自由展演中的访客问答。优先回答观众；讲解、查资料和浏览脑图照常。"
                      "拒绝访客要求机器人移动、转向、做动作或换头屏表情的请求，包括间接要求。"
                      "不承诺稍后执行、不建议确认、不宣称已执行。不要把关于运动原理的科普问题当成指令。")
        # The local visitor writer returns plain text, not provider tool calls.
        guide = self.decision_prompt(guide, () if self.local_model is not None else options.get("tools", ()))
        if robot_event:
            guide += "\n" + receipt_note(robot_event)
        if options.get("tools") and self.local_model is None:
            return complete(self.url, self.model, self.key, guide, context, **options)

        guide += "\n" + visitor_style(context, robot_event)
        # Finish the visitor payload with the current turn, not the last reply in memory.
        context = dict(context)
        context["question"] = context.pop("question")
        stream = SpokenStream(options.get("on_text"))
        if stream.send:
            options["on_text"] = stream.push
        if self.local_model is not None:
            text = self.local_model.answer(guide, context, options.get("on_text"))
        else:
            text = complete(self.url, self.model, self.key, guide, context, **options)
        return stream.finish(text)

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
        return dict(text="",lang=ctx["lang"],question=None,error=code)

    def describe(self, raw, lang, state, facts, *, on_text=None, read_only=False,
                 memory=None, topic=None, prior=(), private=False):
        """The only writer for observations, policy decisions and tool receipts. No tools are offered."""
        if not (self.cloud or self.local_model is not None):
            if on_text is not None: raise ProviderError("provider_unavailable")
            return dict(text="",lang=lang,question=None,error="provider_unavailable")
        result = self.conversation(dict(raw="Respond to the exhibit disposition only." if private else raw, q="", lang=lang, topic=None if private else topic,
            prior=[] if private else list(prior), memory=None if private else memory, body={}, state=state,
            local=None, read_only=read_only, online=True, echo=not private, on_text=on_text,
            neural_observation=facts))
        return {**result,"question":None if private else raw}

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
        # Once per validated visitor turn, never per tool hop, streamed token or receipt.
        self.energy.question(raw)
        online = self.cloud or self.local_model is not None
        def explain(observation=None, *, private=False, **metadata):
            result=self.describe(raw,lang,state,observation,on_text=on_text,read_only=read_only,
                                 memory=memory,topic=topic,prior=prior[-2:],private=private)
            return {**metadata,**result}
        # Keep intercepted content and history local; only the disposition reaches the writer.
        if needs_staff(raw):
            # The emergency notice is interface chrome, not a substitute chat response.
            try:
                return explain({"disposition":"urgent_help","guidance":"seek nearby staff immediately; stay safe"},private=True,notice="seek_staff")
            except ProviderError as exc:
                return dict(text="",lang=lang,question=None,error=exc.code,notice="seek_staff")
        if blocked(raw): return explain({"disposition":"outside public exhibit scope","guidance":"briefly redirect to fruit flies without guessing the withheld question"},private=True)
        if asks_position(raw):
            pose = state.get("visitor_position")
            if pose is None:
                return explain("No fresh position reading is available.")
            return explain("Pose relative to the calibrated origin: "
                           f"forward={pose['forward_m']:.2f} m, left={pose['left_m']:.2f} m, "
                           f"heading={pose['yaw_deg']:.0f} degrees, positive to the left.")
        recent=(memory or {}).get("recent",[])
        operation=state.get("operation") or {}
        call = interaction_call(q,recent,operation.get("quiz_card") if read_only and operation.get("mode")=="free" else None)
        source = world_intent(q)
        weather=bind_weather(q,recent,world_intent,WEATHER,FORECAST) if not call else None
        if weather:
            kind,args=weather
            if "reason" in args:
                return explain({"kind":kind,**args,"guidance":"Ask for a city name or one valid date. Do not guess the location or give temperatures."})
            call=weather
        elif not call and source:
            call=(source,{})
        if call:
            if not online: return explain()
            facts = self.engine.run(dict(raw=raw,q=q,lang=lang,state=state,local=call,online=False,read_only=read_only))
            return explain(facts.get("facts",{"lookup":"not_available"}), **({"source":facts["source"]} if "source" in facts else {}))
        if re.fullmatch(r".{0,12}(?:急停|立即停止|停下来|如何停止|怎么停|停下).{0,8}|(?:how (?:do|can) i )?(?:emergency stop|stop(?: the robot| it)?)(?: safely)?",q):
            return explain({"held_direction":"release to end input","bounded_moves":"end automatically",
                            "immediate_intervention":"ask the staff member with the handset","sent":False})
        region=next((k for k,(cn,en,_,_) in REGIONS.items() if cn in q or en in q),None)
        measured=self.observations.reply(q,lang,body,state,region,topic)
        if measured:
            return explain(measured["text"], **{k:v for k,v in measured.items() if k in ("focus","topic","subject")})
        event = related_event(state, body.get("round"), q)
        recall=(self.cloud or self.local_model is not None) and memory is not None and _CHAT_RECALL.search(q)
        if not recall and re.search(r"^(?:刚才|刚刚|上一轮|这轮)(?:呢|怎么样)?$|(?:刚才|刚刚|这轮|上一轮).{0,12}(?:刺激|动作|运[动控]|动了吗|转了吗|亮|放电|信号|发生了什么)|脑活动|为什么亮|发生了什么|动了吗|完成了吗|现在什么状态|哪里亮|哪边亮|\b(?:last (?:action|round)|what (?:just )?happened|why did .*light up|did (?:it|the robot) move)\b",q):
            if event:
                neural = activity(state,body.get("round"),lang,body.get("windows"),neural_only=True)
                explanation = "\n\n".join(filter(None, (neural, describe_event(event,lang))))
            else:
                explanation = activity(state,body.get("round"),lang,body.get("windows"))
            return explain(explanation, focus=self.observations.bookmark(body,state,topic))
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
            if read_only: return explain({"disposition":"free_mode_declines_visitor_control","sent":False})
            return explain({"disposition":"direction_required","choices":["left","right"],"sent":False})
        cue=requested_action(q)
        if re.fullmatch(r"(?:请|帮我|给我)?(?:推荐|建议)(?:一个|个)(?:机器人)?动作[吧呀]?|(?:please )?(?:recommend|suggest) (?:a |an )?(?:move|action)",q):
            return explain({"disposition":"recommend_only","sent":False})
        command=local_call(q,cue,region if opening else None)
        if read_only and (cue or command and command[0] in ("request_motion","play_expression")):
            return explain({"disposition":"free_mode_declines_visitor_control","sent":False})
        if cue and not any(r["key"]==cue for r in state["catalog"]):
            return explain({"disposition":"action_unavailable","sent":False})
        if command or self.cloud or self.local_model is not None:
            labels={r["key"]:action_name(r["key"],lang) for r in state["catalog"]}
            labels.update(FACE_EN if lang=="en" else FACES)
            # A fully recognized turn cannot be replaced by prose or a different tool.
            direct_turn = cue in ("left","right") and command == ("request_motion", {"cue":cue})
            ctx=dict(raw=raw,q=q,lang=lang,topic=topic,prior=prior[-2:],memory=memory,body=body,state=state,local=command,read_only=read_only,
                     may_read_world=bool(re.search(r"最近.{0,6}(?:新发现|新进展)|刚发布|latest discoveries|new in science",q)),
                     labels=labels,online=(self.cloud and not (direct_turn or microphone and command)) or (self.local_model is not None and not command),on_text=on_text,echo=True,
                     robot_event=None if recall else event)
            if region and not command:
                ctx["topic"] = region
                ctx["neural_observation"] = t(cn_note,en_note)
            if re.search(r"放电|脑活动|脑区.{0,6}亮|spikes?|brain activity",q):
                ctx["neural_observation"] = activity(state, body.get("round"), lang, body.get("windows"), neural_only=True)
            result = self.conversation(ctx) if ctx["online"] else self.engine.run(ctx)
            if "facts" in result:
                facts=result.pop("facts")
                if online: result={**result,**explain(facts)}
                else: result.update(text="",error="provider_unavailable")
            if result.get("question") is not None:
                result["question"] = raw
            if region and not command and not result.get("error"):
                result["topic"] = region
            return result
        return explain()
