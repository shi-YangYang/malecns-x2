"""Single-choice tool planner for autonomous Pip. All tools are narrowed to the live observation."""
import json
from pathlib import Path
from random import SystemRandom
from .agent_provider import complete, ProviderError
from .agent_policy import blocked, needs_staff
from .world_tools import DESCRIPTIONS, read_schema, valid_args

PROMPT = Path(__file__).with_name("prompts") / "free.zh-CN.txt"
_rng = SystemRandom()

def shuffled(values):
    items=list(values)
    _rng.shuffle(items)
    return items


def speech_gestures(offered):
    # Familiar one-arm waves, lifted hands and small hearts; never gait or a full-body performance.
    from .contract import PRESETS
    return [key for key in offered if (p:=PRESETS.get(key)) and p["area"] in (1,2) and p["motion"] in (1001,1002,1007,1010,1011)]

WAIT_SECONDS = (3, 8)
SPEAK_STYLES = ("explain", "wonder", "analogy")
NARRATOR = """你是住在展台里的果蝇点点。用 language 指定的语言和第一人称说一句适合现场观众的话。
本轮只负责写台词，没有身体、感官或控制工具。topic_fact 是本段的事实依据；只从这个事实取材，不增加没给出的机理、硬件、测量或刚才发生的事。
如果 topic_fact 为空，你还没有选科普题。可以从我自己的一个小愿望、一个想象或疑问开口，不断言现场发生了什么。
explain：用自己的话说清一个发现；wonder：从事实提出一个新问题，不自行断言答案；analogy：用一个明确是比喻的画面讲清它。
previous_line 是上次讲到同一事实时已经说过的话，只用来避免复述，不要把它当作新事实。讲果蝇时用“我”；展台借用的是双足 X2，不要把 X2 的身体和果蝇器官混为一谈。不要讲定位装置、推测现场状况或以“刚才我……”开头。
不要固定用问句收尾或反复用相同的起手式。观众站在台前听，不是在读文章。只留一个发现、问题或比喻，不要先复述事实再发问；中文通常12–22个字，英文通常5–12个词。一口气就能说完。不写 Markdown、角色标签或舞台指示。"""
# An observation is not a script. The model chooses the subject, words and performance.
# Atlas geometry/regions: atlas_data/atlas.json and agent.REGIONS. Taste: PMID 24849350;
# flight equilibrium: PMID 12477899. These describe fruit flies, not sensors on the X2.
FOCUS_TOPICS = {
    "视觉": ("影子经过相邻小眼有时间先后；这是视觉线索，不是本站摄像头的读数。", "A shadow reaches neighboring facets at different times. This is a visual cue, not a camera reading."),
    "气味": ("果蝇用触角上的嗅觉感受器辨别气味；展台没有测量现场气味。", "Fruit flies distinguish odors with olfactory receptors on their antennae. This exhibit does not measure odors."),
    "味觉": ("果蝇足端也有味觉感器，接触食物和从远处闻到气味是两件事。", "Fruit flies have taste sensilla on their feet. Contact tasting is different from smelling at a distance."),
    "平衡": ("飞行时平衡棒提供旋转的机械反馈；平衡棒不是触角。", "Halteres provide mechanical feedback about rotation in flight. They are not antennae."),
    "方向感": ("中央脑里有与朝向有关的环状活动；机器人里程计和果蝇的脑活动不是同一种测量。", "A ring of activity in the central brain tracks heading. Robot odometry is not a recording of fly brain activity."),
    "神经连接": ("脑图中的边表示选取的结构连接，不是某个信号此刻沿直线流过的证据。", "Edges in the atlas represent selected structural connections, not a signal seen traveling in real time."),
    "身体动作": ("腹神经索参与协调果蝇六条腿；X2 的两条腿只是展台借来表达的身体。", "The ventral nerve cord helps coordinate a fly's six legs. The X2 uses two legs to perform."),
    "展馆见闻": ("展台头屏的表情是画出来的。不用身体动作也能用一双眼睛传达情绪。", "The head display plays illustrated expressions. A pair of eyes can convey a feeling without a body movement."),
}


class InvalidChoice(ValueError):
    """A non-executed tool proposal. Error codes, never model output, may be logged."""
SPECS = {
    "focus": ("topic", "从当前枚举选一个真正要探索的新主题。下一轮会提供该主题的事实线索；你自己想问题、措辞和表演，不另写主题或台词。"),
    "move": ("cue", "一次短程前进/后退（最多约两秒）或原地左/右转（约90度）。使用新鲜里程计；不可跨界，不可与任何表演叠加。"),
    "gesture": ("cue", "在已证实停稳且手臂扫过范围足够时，执行一个原厂动作。等待回执和身体空闲，不中断当前动作。"),
    "expression": ("face", "停稳时只播放一个已登记头屏表情；等待播放结束再作下一次选择。"),
    "speak": ("style", "用本段事实线索说一句原创台词：explain 讲一个发现，wonder 提一个问题，analogy 打一个比方。没有主题也可即兴发问。有可用手势时可指定 gesture，none 表示只说话；台词由写作步骤生成。"),
    "narrate": ("text", "说一句以所给事实为依据的台词（最多160字符）。没有运动或读取传感器的能力。"),
    **{name:(None, desc+"查完再决定是否播报。") for name,desc in DESCRIPTIONS.items()},
    "share": ("text", "把刚查到的事实组织成一句给现场观众听的话。text 就是最终播报，不是标题、计划或手势指令。"),
    "wait": ("seconds", "给刚发生的事留一个短暂停顿。不是等待设备回执，也不移动或开麦。"),
}


def companion_field(cues):
    return {"type":"string","enum":[*shuffled(cues),"none"],
            "description":"若本轮实际开口，想配哪个手势？只说话可省略或选 none。选和内容相称的一种，不必每次比划。"}

def schemas(choices, delivery_gestures=None):
    companions=speech_gestures(choices.get("gesture",()) if delivery_gestures is None else delivery_gestures)
    result = []
    for name in shuffled(choices):
        values=choices[name]
        if name in DESCRIPTIONS:
            spec=read_schema(name,autonomous=True,quiz_cards=values)
            if companions:
                spec["function"]["parameters"]["properties"]["gesture"]=companion_field(companions)
                spec["function"]["description"]+=" 查到并决定播报时，可按此时选择的手势伴讲。"
            result.append(spec)
            continue
        arg, desc = SPECS[name]
        if name == "wait":
            props = {arg:{"type":"integer","minimum":WAIT_SECONDS[0],"maximum":WAIT_SECONDS[1],"description":"整数秒，3 至 8"}}
        elif name in ("narrate","share"):
            props = {arg:{"type":"string","minLength":1,"maxLength":160}}
        else:
            props = {arg:{"type":"string","enum":shuffled(values),"description":"原样使用枚举中的值，不翻译或自造编号。"}} if arg else {}
        required=list(props)
        if name=="speak" and companions:
            props["gesture"]=companion_field(companions)
        result.append({"type":"function","function":{"name":name,"description":desc,
                       "parameters":{"type":"object","properties":props,"required":required,"additionalProperties":False}}})
    return result


def decision(call, choices, delivery_gestures=None):
    if not isinstance(call, dict) or not isinstance(call.get("name"), str) or call["name"] not in choices:
        raise InvalidChoice("tool_not_offered")
    name, args = call["name"], call.get("args")
    if name in DESCRIPTIONS:
        if isinstance(args,dict) and "gesture" in args:
            args=dict(args)
            cue=args.pop("gesture")
            allowed=speech_gestures(choices.get("gesture",()) if delivery_gestures is None else delivery_gestures)
            if not allowed or cue not in [*allowed,"none"]: raise InvalidChoice("value_not_offered")
            if not valid_args(name,args,autonomous=True,quiz_cards=choices[name]): raise InvalidChoice("argument_fields")
            return name,(args or None,cue)
        if not valid_args(name,args,autonomous=True,quiz_cards=choices[name]): raise InvalidChoice("argument_fields")
        return name,args or None
    if name=="speak" and type(args) is dict and set(args)=={"style","gesture"}:
        companions=speech_gestures(choices.get("gesture",()))
        if not companions or args["style"] not in choices[name] or args["gesture"] not in [*companions,"none"]:
            raise InvalidChoice("value_not_offered")
        return name,(args["style"],args["gesture"])
    key = SPECS[name][0]
    expected = {key} if key else set()
    if type(args) is not dict or set(args) != expected:
        raise InvalidChoice("argument_fields")
    value = args.get(key)
    if name == "wait":
        if type(value) is not int or not WAIT_SECONDS[0] <= value <= WAIT_SECONDS[1]: raise InvalidChoice("wait_range")
    elif name in ("narrate","share"):
        if not isinstance(value,str) or not 1 <= len(value.strip()) <= 160: raise InvalidChoice("text_length")
        if blocked(value) or needs_staff(value): raise InvalidChoice("text_not_suitable")
        value = value.strip()
    elif key and (not isinstance(value, str) or value not in choices[name]):
        raise InvalidChoice("value_not_offered")
    return name, value


def plan(agent, observation, choices):
    slot = agent.slot if agent.local_model else agent.autonomy_slot
    if not (agent.cloud or agent.local_model) or not slot.acquire(blocking=False):
        raise ProviderError("planner_unavailable")
    try:
        if set(choices)=={"narrate"}:
            guide = agent.decision_prompt(NARRATOR)  # Plain-text writer: no callable tools.
            raw = (agent.local_model.answer(guide,{**observation,"task":"free_narration"}) if agent.local_model else
                   complete(agent.url,agent.model,agent.key,guide,observation))
            return decision({"name":"narrate","args":{"text":raw}},choices)
        # Discovery-only menus can choose delivery in advance, never from a fetched title.
        delivery = observation.get("gesture_labels",{}) if "discovery" in observation else choices.get("gesture",())
        tools = schemas(choices,delivery)
        guide = agent.decision_prompt(PROMPT.read_text(encoding="utf8"), tools)
        if agent.local_model:
            raw = agent.local_model.answer(guide+'\n只返回一个 JSON 对象 {"name":"工具名","args":{...}}，不要 Markdown。',
                                          {**observation,"task":"free_plan","allowed_tools":tools})
            try: call = json.loads(raw)
            except (TypeError, json.JSONDecodeError): raise InvalidChoice("expected_tool_object") from None
        else:
            try: call = complete(agent.url, agent.model, agent.key, guide, observation, tools=tools)
            except ProviderError as exc:
                # A wrong/extra tool or an empty *finished* answer was not dispatched.
                # Never retry interrupted streams, refusals, HTTP or transport errors here.
                if exc.status is None and exc.code in ("unexpected_tool_call","unexpected_tool_type","incomplete_completion"):
                    raise InvalidChoice("expected_one_offered_tool") from None
                raise
        return decision(call, choices, delivery)
    finally:
        slot.release()
