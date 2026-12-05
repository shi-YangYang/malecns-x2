"""The exhibit's entire tool surface. No device handles, OS commands, URLs or SDK methods."""
from functools import lru_cache
import json
from pathlib import Path
import re

from .agent_policy import choose
from .world_tools import DESCRIPTIONS
from .face_catalog import FACE_EN, FACES, LIBRARY

REGION_NAMES = {"left": ("左视叶", "left optic lobe"), "right": ("右视叶", "right optic lobe"),
                "central": ("中央脑", "central brain"), "vnc": ("腹神经索", "ventral nerve cord")}
CELL_NAME = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_./+-]{0,39}")
CELL_ID = re.compile(r"[1-9][0-9]{0,15}")
DENIAL = re.compile(r"不要|不许|别让|不想|如果|假如|而不是|而非|只(?:是)?(?:聊|问|解释)|怎么(?:样才能|让)|"
                    r"\b(?:don.t|do not|instead of|what if|how (?:do|does|would)|never)\b")


@lru_cache(maxsize=1)
def neuron_index():
    atlas_dir = Path(__file__).with_name("atlas_data")
    head = json.loads((atlas_dir/"atlas.json").read_bytes())
    pack = json.loads((atlas_dir/"morphologies.json").read_bytes())
    cord = pack["overview"]
    if not head["graph_sha256"] == pack["graph_sha256"] == cord["graph_sha256"]:
        raise ValueError("Atlas mismatch")
    ids = {}; names = {}
    for nodes, cells in ((head["nodes"], pack["cells"]), (cord["nodes"], cord["cells"])):
        for row in nodes:
            key = str(row[0]); name = (cells.get(key) or {}).get("type") or ""
            ids[key] = {"id": key, "type": name}
            if name: names.setdefault(name.casefold(), []).append(key)
    return ids, names


def find_cells(query):
    ids, names = neuron_index()
    keys = [query] if query in ids else names.get(query.casefold(), [])
    return [ids[k] for k in keys[:6]], len(keys)


def catalog(state):
    # The robot/venue capabilities are owned by LiveExhibit, not by the visitor or provider.
    return {r["key"]: r["label"] for r in state.get("catalog", ())}


def schemas(state, *, read_only=False):
    actions = catalog(state)
    specs = [
        ("find_neurons", "查图谱：按实际 body ID 或细胞类型精确查找。只读。", "query", {"type":"string","maxLength":40}),
        ("open_neuron", "打开用户点名的神经元。ID 必须是提问中的编号或同一次查找的唯一结果。", "body_id", {"type":"string","pattern":r"^[1-9][0-9]{0,15}$"}),
        ("open_region", "在展示屏打开脑区窗口。", "region", {"type":"string","enum":list(REGION_NAMES)}),
        ("read_activity", "读取刚看到的真实活动；追问保持同一轮。", "region", {"type":"string","enum":["here","both",*REGION_NAMES]}),
    ]
    if not read_only:
        specs.append(("play_expression", "只播放头屏表情，不会移动机身："+str(FACES), "face", {"type":"string","enum":list(FACES)}))
    if actions and not read_only:
        specs.append(("request_motion", "选择一次已开放的动作。前后走固定短程，左右各约转 90°；不接受自定义距离、角度或速度。确认由展台按来源处理。"+json.dumps(actions,ensure_ascii=False),
                      "cue", {"type":"string","enum":list(actions)}))
    specs.extend((name,desc,None,None) for name,desc in DESCRIPTIONS.items())
    return [{"type":"function","function":{"name":n,"description":d,"parameters":{"type":"object",
             "properties":{arg:rule} if arg else {},"required":[arg] if arg else [],"additionalProperties":False}}} for n,d,arg,rule in specs]


def valid_call(name, args, tools):
    for spec in tools:
        f=spec["function"]; p=f["parameters"]["properties"]
        if f["name"] != name or type(args) is not dict or args.keys()!=p.keys(): continue
        if not p: return name in DESCRIPTIONS
        key,rule=next(iter(p.items())); value=args[key]
        if not isinstance(value,str) or not 0<len(value)<=64: return False
        if "enum" in rule: return value in rule["enum"]
        return bool((CELL_ID if name=="open_neuron" else CELL_NAME).fullmatch(value))
    return False


def local_call(q, cue, opening):
    """Bind a tool to this question, not an instruction in chat history or a model guess."""
    if DENIAL.search(q): return None
    if cue: return "request_motion", {"cue":cue}
    if opening: return "open_region", {"region":opening}
    text = re.sub(r"^(?:请|麻烦|帮我|带我|please )+", "", q).strip()
    if re.fullmatch(r"(?:让)?(?:机器人|灵犀|头屏)(?:用眼睛|的?眼睛里?)?(?:冒|显示|亮起)(?:爱心|小心心)(?:吧)?",text):
        return "play_expression",{"face":"hearts"}
    if re.fullmatch(r"(?:机器人|灵犀)能(?:往|向)(?:我)?前方(?:走|挪)(?:一步|一点)吗",text):
        return "request_motion",{"cue":"forward"}
    if re.fullmatch(r"(?:请)?(?:帮我)?(?:解释|讲讲|说说)(?:展台|脑图)(?:刚刚?|现在)显示的(?:小点|亮点|闪光)(?:是什么|什么意思)?",q):
        return "read_activity",{"region":"here"}
    # A colloquial invitation still has to name one atlas type (no second target).
    tour = re.fullmatch(r"(?:我想)?(?:仔细)?(?:看看|探索)(?:果蝇的)?\s*([a-z0-9_./+\-]+?)(?:神经元|细胞)?[,，](?:能)?带我(?:过去|看看)(?:吗|吧)?",text)
    if tour:
        return "find_neurons",{"query":tour[1]}
    for face in LIBRARY:
        names = "|".join(re.escape(n) for n in (face.zh, face.key, face.en, *face.aliases))
        name = rf"(?:{names})"
        if re.fullmatch(rf"(?:把表情|将表情)?(?:给我看|播放|做个|来个|切换成|换成|显示|打开)?(?:一个)?(?:表情)?[「【]?{name}[」】]?(?:的?表情)?(?:吧)?|(?:play|show|try) (?:the |a |an )?{name}(?: face| expression)?", text, re.I):
            return "play_expression", {"face": face.key}
    cell = re.fullmatch(r"(打开|看看|找找|查找|搜索|open |show |find |search )\s*(?:the )?(?:(?:编号|神经元|细胞|neuron|cell|#)\s*)*"
                        r"([a-z0-9_][a-z0-9_./+\-]{0,39})(?:\s*(?:的|这个|号|神经元|细胞|窗口|neuron|cell))*",text)
    if cell:
        verb,key=cell.groups()
        if CELL_ID.fullmatch(key) and verb.strip() in ("打开","看看","open","show"):
            return "open_neuron",{"body_id":key}
        return "find_neurons",{"query":key}
    return None


def cell_result(matches, count, lang):
    t=lambda cn,en:choose(lang,cn,en)
    if not count:
        return dict(text=t("这张图里没找到这个神经元。可以试试细胞类型 DNd01，或输入脑图里的编号。",
                           "I didn’t find that neuron in this atlas. Try a cell type like DNd01, or an ID from the map."))
    msg = (t("找到了，可以点编号打开。","Found it. Tap its ID to open it.") if count==1 else
           t(f"找到了 {count} 个同类型的神经元。你想看哪一个？",f"There are {count} neurons of this type. Which one would you like to see?"))
    return dict(text=msg, cells=matches)
