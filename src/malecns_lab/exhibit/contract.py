"""Read-only action vocabulary shared by the two screens and the isolated simulator."""
import json
import math
from pathlib import Path
import re
import time

from .dances import DANCES, MIMIC
from .drive import CHORDS, DIRECTIONS
from .codec import IDLE_NORM_LIMIT, symbols_for

CATALOG = json.loads(Path(__file__).with_name("catalog.json").read_text())
BASE = {item["key"]: item for item in CATALOG["base"]}
PRESETS = {item["key"]: item for item in CATALOG["presets"]}
# Composite grips are valid decisions, not extra buttons or agent suggestions.
for cue, (v, w) in CHORDS.items():
    BASE[cue] = dict(key=cue, label=BASE[v]["label"]+"＋"+BASE[w]["label"],
                     intent=["arc", BASE[v]["intent"][1], BASE[w]["intent"][1]],
                     skill="ARC_"+cue.upper(), diagnostic=True)
ACTIONS = {**BASE, **PRESETS}
MENU = [dict(key=k, label=v["label"], group=v.get("group", "基础动作"))
        for k, v in ACTIONS.items() if not v.get("diagnostic")]


def intent_for(key):
    if key in BASE:
        return BASE[key]["intent"]
    if key in DANCES:
        return ["dance", MIMIC, DANCES[key].tag]
    p = PRESETS[key]
    return ["preset", p["motion"], p["area"]]


def qualified(key, evidence):
    if key not in ACTIONS and key not in DANCES:
        return False
    word = list(symbols_for(key))
    if evidence.get("symbols") != word or evidence.get("window_votes") != [[s, s] for s in word]:
        return False
    if key == "idle":
        norms = evidence.get("idle_relative_norms")
        return (isinstance(norms, list) and len(norms) == 1 and isinstance(norms[0], list)
                and len(norms[0]) == 2 and all(type(v) in (float, int) and math.isfinite(v)
                and 0 <= v < IDLE_NORM_LIMIT for v in norms[0]))
    return True


def read_decision(root, rid):
    """Simulation entry point: never accept a hardware session."""
    return _decision(root, rid, "dev")


def read_robot_decision(root, rid):
    """The physical sender accepts only a decision from a separately launched real session."""
    return _decision(root, rid, "real")


def _decision(root, rid, mode):
    root = Path(root).resolve(strict=True)
    reg = json.loads((root / "bridge_registration.json").read_text())
    sim = mode == "dev"
    if (not re.fullmatch(r"[0-9a-f]{32}", rid) or root.name != ("live-" if sim else "robot-") + reg["session_id"]
            or reg.get("simulation_only") is not sim or reg.get("target", "dev") != mode
            or reg.get("mode") != "interactive"):
        raise ValueError("Wrong execution target or session")
    case = root / "requests" / rid
    d = json.loads((case / "decision.json").read_text())
    if "manual_open_action" in d and (
            d["manual_open_action"] is not True or "autonomous" in d or "manual_open_walk" in d
            or d.get("decoded") not in (*PRESETS, *DANCES)
            or not sim and (reg.get("environment") != "production" or reg.get("transport") not in ("pc2-local", "pc2-client"))):
        raise ValueError("未标定动作仅限人工控制页")
    if d.get("decoded") in DANCES and (
            sim or reg.get("environment") != "production" or
            reg.get("transport") not in ("pc2-local", "pc2-client") or
            "autonomous" in d):
        raise ValueError("原厂舞蹈仅限人工控制页")
    if not sim:
        if reg.get("environment") not in ("production","commissioning"):
            raise ValueError("未知实机环境，不发送动作")
        gen=d.get("handset_generation")
        if type(gen) is not int or gen<0: raise ValueError("实机请求缺少按下时的手柄状态")
        if reg.get("environment")=="production" and d.get("decoded") not in (*DIRECTIONS,*PRESETS,*DANCES):
            raise ValueError("不在展台动作目录")
    if (case.resolve().parent != root / "requests" or d.get("schema") != "malecns.live-decision.v2"
            or d.get("session") != reg["session_id"] or d.get("request_id") != rid
            or d.get("graph_sha256") != reg["graph_sha256"] or not qualified(d.get("decoded"), d)
            or d.get("control") != ("hold" if d["decoded"] in DIRECTIONS else None)
            or d.get("intent") != intent_for(d["decoded"])
            or not 0 <= time.monotonic() - d["created_mono"] < 5):
        raise ValueError("Foreign, expired or unqualified brain decision")
    return d, case
