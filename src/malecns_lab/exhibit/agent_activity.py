"""Read-only, screen-scoped evidence for Pip's questions about the brain map."""
from collections import OrderedDict
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import secrets
from threading import Lock
import time

from .agent_policy import choose


@lru_cache(maxsize=1)
def _atlas():
    # Use the same specimen and body IDs as atlas.js, never a guess from the cue or a screen coordinate.
    atlas_dir = Path(__file__).with_name("atlas_data")
    head = json.loads((atlas_dir / "atlas.json").read_bytes())
    cord = json.loads((atlas_dir / "morphologies.json").read_bytes())["overview"]
    if head["graph_sha256"] != cord["graph_sha256"]:
        raise ValueError("Graph mismatch")
    def cells(group):
        index = head["groups"].index(group)
        return {row[0] for row in head["nodes"] if row[4] == index}
    return (head["graph_sha256"], head["group_sizes"],
            {"central": cells("central"), "projection": cells("projection"), "vnc": set(cord["vnc_spike_ids"])})


def _finite(v):
    return type(v) in (int, float) and math.isfinite(v)


def _observe(state, visible, limit):
    """Freeze only the prefix the screen had received. Missing and measured zero are different."""
    cur = state.get("current") or {}
    if not isinstance(visible, str) or not visible or cur.get("id") != visible:
        return None, None
    frames = cur.get("frames") or []
    if limit is not None:
        frames = frames[:max(0, limit)] if type(limit) is int else []
    if not frames:
        return visible, None
    try:
        graph, sizes, regions = _atlas()
    except (OSError, ValueError, KeyError):
        return visible, None
    if ((state.get("graph") or {}).get("sha256", graph) != graph or
            not all(f.get("graph_sha256") == graph and _finite(f.get("end_ms")) for f in frames)):
        return visible, None

    def column(field, key, aggregate, valid):
        values = [(f.get(field) or {}).get(key) for f in frames]
        return aggregate(values) if all(valid(v) for v in values) else None

    data = {}
    for side, suffix in (("left", "L"), ("right", "R")):
        photo, relay = "R16_" + suffix, "L1L2_" + suffix
        def count(key):
            return column("group_spikes", key, sum, lambda v: type(v) is int and v >= 0)
        # For the amber envelope the renderer uses the magnitude of the window mean,
        # not the sum of signed currents or a count of spikes.
        peak = column("group_current", relay, lambda vs: max(map(abs, vs)), _finite)
        data[side] = dict(photo=count(photo), relay=count(relay), size=sizes[photo],
                          glow=None if peak is None else peak / (4 + peak) >= .002)
    spans = [f.get("span_ms") for f in frames]
    data["ms"] = sum(spans) if all(_finite(ms) and ms > 0 for ms in spans) else None
    data.update(dict.fromkeys(regions))
    if all(isinstance(f.get("sample_time_ms_body_id"), list) for f in frames):
        ids = [pair[1] for f in frames for pair in f["sample_time_ms_body_id"]
               if isinstance(pair, (list, tuple)) and len(pair) == 2 and _finite(pair[0])
               and pair[0] <= f["end_ms"] and type(pair[1]) is int]
        data.update({k: sum(i in members for i in ids) for k, members in regions.items()})
    return visible, data


_SIDES = {"left": r"左(?:边|侧|眼|视叶)|(?:果蝇|图上|屏幕)左方|\bleft\b",
          "right": r"右(?:边|侧|眼|视叶)|(?:果蝇|图上|屏幕)右方|\bright\b"}
_OTHER = re.compile(r"另一(?:只眼|边|侧|个)|对侧|\bother (?:side|eye|one|lobe)\b")
_COMPARE = re.compile(r"哪(?:一)?[边侧]|哪里|哪儿|两(?:只眼|边|侧)|左右|对比|比较|谁更|哪个更|\b(?:which (?:side|eye)|both (?:sides|eyes)|compare|where)\b")
_COMPARE_FOLLOW = re.compile(r"(?:那|那么|所以)?(?:这)?(?:两边|两侧|两只眼|它们)?(?:比起来|相比|有什么(?:区别|不同)|一样吗|比一比)(?:呢|怎么样)?|(?:哪(?:一)?边|谁)(?:的放电)?更?(?:多|强|活跃)(?:呢|一些)?|(?:how (?:do|did) (?:they|the two sides) compare|what.s the difference|which (?:one|side) (?:fired more|was stronger))")
_HERE = re.compile(r"这里|这儿|这个(?:区域|脑区)|这(?:块|一侧|边)|\b(?:here|this (?:region|side|part))\b")
_NEW = re.compile(r"(?:新|这|当前|现在)(?:的)?(?:一轮|轮|一次|次)|现在|\b(?:now|(?:new|current|this|latest) (?:round|turn|action))\b")
_LIGHT = re.compile(r"亮|闪(?:光|烁|了)|光晕|放电|活跃|脑活动|脉冲|信号|反应|\b(?:lit|light(?:s|ing)? up|light up|glow\w*|flash\w*|brighter|signals?|respond\w*|spik\w*|fir(?:e[ds]?|ing)|activ(?:e|ity))\b")
_RECENT = re.compile(r"刚才|刚刚|上一轮|前一轮|这轮|脑图|图上|\b(?:just|last round|brain map)\b")
_FOLLOW = re.compile(r"(?:那|那么|还有|再看|再看看|换成)?(?:另(?:一)?(?:只眼|边|侧|个)|对侧|这边|这里|这儿|它|两边|两侧|左(?:边|侧|视叶|眼)|右(?:边|侧|视叶|眼)|中央脑|腹神经索|视觉通路)(?:又|也)?(?:呢|怎么样|如何|有吗|亮了吗|一样吗)?|"
                     r"(?:为什么|然后呢|有什么区别|有什么不同|哪边更多|哪个更多|再说说|这说明什么)|"
                     r"(?:(?:and |then )?(?:what about |how about )?|(?:and|then) )(?:the |its )?(?:other (?:side|eye|one|lobe)|left|right|left (?:side|eye|optic lobe)|right (?:side|eye|optic lobe)|both sides|central brain|ventral nerve cord|here)|why|how so|tell me more|what does that mean")
_ROUND_ONLY = re.compile(r"(?:那|那么)?(?:这(?:一)?轮|新(?:的|一)?(?:轮|一次)|现在|刚才那轮)(?:呢|怎么样)?|(?:(?:and|what about) )?(?:this|the new|the current) round|what about now")
_RELAY = re.compile(r"没(?:有)?放电.*(?:亮|光晕)|光晕(?:是怎么来|哪来|从哪来|是什么|呢)|为什么(?:还)?有光晕|why .*glow|glow without (?:firing|spikes)")
_FIRST = re.compile(r"先亮|先闪|先放电|先后|谁先|哪边先|\bfirst\b")
_SCREEN = re.compile(r"屏幕(?:的|上(?:的)?)?[左右]|画面(?:的|上(?:的)?)?[左右]|(?:left|right) (?:side )?of (?:the |my )?screen|screen[- ](?:left|right)")
_NAMES = {"left": ("左视叶", "left optic lobe"), "right": ("右视叶", "right optic lobe"),
          "central": ("中央脑", "central brain"), "vnc": ("腹神经索", "ventral nerve cord"),
          "projection": ("视觉通路", "visual pathway"), "both": ("两边的视叶", "both optic lobes")}


def _describe(data, target, lang, follow, previous, contrast=False, explain_glow=False):
    t = lambda cn, en: choose(lang, cn, en)
    duration = data["ms"]
    span = t(f"{duration:g} 毫秒", f"{duration:g} ms") if duration is not None else t("段记录", "recording")
    if duration is not None and lang == "zh": span = " " + span
    if previous:
        intro = t(f"看的还是上一轮的那{span}。", f"In the previous round’s {span}, ")
    elif follow:
        intro = t(f"还是刚才那{span}。", f"In the same {span} as before, ")
    else:
        intro = t(f"刚才这{span}里，", f"In that {span}, ")
    if target in ("central", "vnc", "projection"):
        name, en = _NAMES[target]
        n = data[target]
        if n is None:
            return intro + t(f"没有能定位到{name}的采样记录，还不知道这里有没有闪过。", f"there are no usable samples for the {en}, so I can’t tell if it flashed.")
        if n:
            return intro + t(f"采样捕捉到 {n:,} 次来自{name}的放电。那是我们找到的闪光，不是整个脑区的放电总数。",
                             f"the samples caught {n:,} spikes from the {en}. Those are the flashes we can trace, not a count of the whole region.")
        return intro + t(f"采样里没找到来自{name}的放电。我们只记下了一部分，所以这不等于它一直安静。",
                         f"none of the sampled spikes could be traced to the {en}. Only some spikes are sampled, so that doesn’t mean the whole region was quiet.")
    left, right = data["left"]["photo"], data["right"]["photo"]
    if target == "both":
        if left is None or right is None:
            return intro + t("两边的感光细胞没有记全，暂时比不出哪边放电更多。", "the two photoreceptor counts are incomplete, so I can’t compare them.")
        return intro + t(f"左眼感光细胞放电 {left:,} 次，右眼 {right:,} 次。两组细胞数量不同，平均每个细胞分别是 {left/data['left']['size']:.1f} 次和 {right/data['right']['size']:.1f} 次。光晕还取决于接力细胞收到的信号。",
                         f"the left photoreceptors fired {left:,} times and the right ones {right:,}. The groups have different sizes: that’s {left/data['left']['size']:.1f} and {right/data['right']['size']:.1f} spikes per cell. The glow also depends on input to the relay cells.")
    s = data[target]
    name, en = ("左", "left") if target == "left" else ("右", "right")
    if explain_glow and s["glow"] is not None:
        if s["glow"]:
            return intro + t(f"{name}视叶的接力细胞收到了输入。闪光表示细胞自己放电，光晕表示它收到了信号；收到信号不一定就会放电。",
                             f"the relay cells in the {en} optic lobe received input. A flash means a cell fired; a glow shows incoming signals. Receiving a signal doesn’t always make a cell fire.")
        return intro + t(f"{name}视叶这组接力细胞的输入没有强到点亮活动光晕。脑图本身的底光不代表放电。",
                         f"the relay input in the {en} optic lobe wasn’t strong enough to light the activity glow. The map’s background glow isn’t a spike.")
    opposite = right if target == "left" else left
    if contrast and s["photo"] is not None and opposite is not None:
        other, other_en = ("右", "right") if target == "left" else ("左", "left")
        line = t(f"{name}眼的感光细胞放电 {s['photo']:,} 次；刚说的{other}眼是 {opposite:,} 次。",
                 f"the {en} photoreceptors fired {s['photo']:,} times, compared with {opposite:,} on the {other_en}. ")
    elif s["photo"] is None:
        line = t(f"{name}眼感光细胞的放电次数没有记全。", f"the {en}-eye photoreceptor count is incomplete. ")
    elif s["photo"]:
        line = t(f"{name}眼的感光细胞一共放电 {s['photo']:,} 次，脑图用闪光表示这些活动。",
                 f"the {en} eye’s photoreceptors fired {s['photo']:,} times. Flashes on the map represent that activity. ")
    else:
        line = t(f"{name}眼这组感光细胞的放电次数是 0。", f"the {en}-eye photoreceptors recorded zero spikes. ")
    if s["glow"]:
        line += t(f"{name}视叶里接力的细胞"+("自己没放电，但" if s["relay"] == 0 else "")+"收到了输入，所以那一带还会泛起光晕。",
                  f"The relay cells in the {en} optic lobe received input"+(" without firing themselves" if s["relay"] == 0 else "")+", which adds a glow there.")
    elif s["relay"]:
        line += t(f"{name}视叶里接力的细胞也放电了 {s['relay']:,} 次。", f"The relay cells in the {en} optic lobe also fired {s['relay']:,} times.")
    elif s["photo"] == 0 and s["relay"] == 0:
        line += (t("负责接力的细胞也没放电；这两组数据没有显示出活动闪光。", "The relay cells didn’t fire either; these groups show no activity flash.")
                 if s["glow"] is False else t("负责接力的细胞也没放电，但缺少输入记录，还判断不了光晕。", "The relay cells didn’t fire either, but their input wasn’t recorded, so I can’t tell about the glow."))
    return intro + line.rstrip()


class ActivityChat:
    """An opaque browser bookmark references local measurements, never visitor-provided counts or prose."""
    def __init__(self):
        self.entries = OrderedDict()
        self.lock = Lock()

    def _get(self, key, instance):
        with self.lock:
            item = self.entries.get(key) if isinstance(key, str) else None
            if item and item[0] > time.monotonic() and item[1] == instance:
                return item[2:]

    def _save(self, instance, rid, data, target):
        key = secrets.token_urlsafe(18)
        now = time.monotonic()
        with self.lock:
            while self.entries and (len(self.entries) >= 48 or next(iter(self.entries.values()))[0] <= now):
                self.entries.popitem(last=False)
            self.entries[key] = (now + 180, instance, rid, data, target)
        return key

    def bookmark(self, body, state, target):
        rid, data = _observe(state, body.get("round"), body.get("windows"))
        return self._save(state.get("instance"), rid, data, target or "both")

    def reply(self, q, lang, body, state, named, topic):
        t = lambda cn, en: choose(lang, cn, en)
        instance, visible = state.get("instance"), body.get("round")
        key = body.get("focus")
        saved = self._get(key, instance)
        sides = [s for s, pattern in _SIDES.items() if re.search(pattern, q)]
        elliptical = bool(_FOLLOW.fullmatch(q))
        viewing = body.get("view")
        view = viewing if isinstance(viewing, str) and viewing in _NAMES else None
        if not named and not sides and ("视觉通路" in q or "visual pathway" in q):
            named = "projection"
        visual = _LIGHT.search(q) and (sides or named or _COMPARE.search(q) or _HERE.search(q) or
                                      _RECENT.search(q) or _NEW.search(q) or
                                      re.fullmatch(r"(?:为什么|怎么)(?:会)?(?:亮|闪)(?:了|起来)?|why did it light up", q))
        comparing = bool(_COMPARE_FOLLOW.fullmatch(q))
        round_only = bool(_ROUND_ONLY.fullmatch(q))
        relay_question = bool(_RELAY.search(q))
        if not (visual or (key and (elliptical or comparing or round_only or relay_question or _SCREEN.search(q) or _FIRST.search(q) and _COMPARE.search(q)))):
            return None
        def answer(text, label, **extra):
            return dict(text=text, lang=lang, question=label, **extra)
        if _SCREEN.search(q) and not named:
            return answer(t("脑图能转动，屏幕左边不一定是果蝇的左边。你指的是标着「左视叶」还是「右视叶」的那一块？",
                            "The map rotates, so screen left isn’t always the fly’s left. Do you mean the region labeled left or right optic lobe?"),
                          t("我看到的是哪一边？", "Which side am I seeing?"),
                          focus=key if saved else self.bookmark(body, state, view or topic))
        # An explicit new/current round starts a new snapshot; an ordinary follow-up keeps the old one,
        # even when more windows or a different control-screen action arrived while the visitor typed.
        fresh = bool(_NEW.search(q))
        back_ref = re.search(r"^(?:那|还有|and |what about |how about )|上一轮|前一轮|previous round", q)
        follow = bool(saved and not fresh and (elliptical or back_ref or not _RECENT.search(q)))
        if key and not saved and not fresh and (elliptical or comparing or relay_question):
            return answer(t("刚才那段记录已经过期了。问我「这一轮哪里亮了」，我们再看当前这一轮。",
                            "That recording has expired. Ask where this round lit up to look at the current one."), t("接着看刚才那轮", "Continue the previous round"))
        previous = False
        base = (saved[2] if saved and (follow or round_only) else None) or view or topic
        if comparing or _COMPARE.search(q) or len(sides) > 1:
            target = "both"
        elif named or sides:
            target = named or sides[0]
        elif _OTHER.search(q):
            target = {"left": "right", "right": "left"}.get(base, "both")
        else:
            target = ((view or topic) if _HERE.search(q) else None) or base or "both"
        label = t(("那" + _NAMES[target][0] + "呢？") if follow else _NAMES[target][0] + "刚才为什么亮？",
                  ("What about " if follow else "What happened in ") + _NAMES[target][1] + "?")
        if round_only:
            label = t("这一轮呢？", "What about this round?")
        elif relay_question:
            label = t("为什么会出现光晕？", "What causes the glow?")
        elif target == "both":
            label = t("两边的感光细胞有什么不同？", "How do the two eyes compare?")
        if follow:
            rid, data, _ = saved
            current = (state.get("current") or {}).get("id")
            if not visible or visible not in (rid, current):
                rid = data = None
            elif data is None and rid is not None and visible == rid:
                rid, data = _observe(state, visible, body.get("windows"))
            previous = bool(rid and current and rid != current)
        else:
            rid, data = _observe(state, visible, body.get("windows"))
        focus = self._save(instance, rid, data, target)
        if data is None:
            if rid:
                text = t("这轮已经开始，但还没有能和脑图对上的活动记录。等闪光出现，再问我这一边吧。",
                         "This round has started, but there’s no matching activity recording yet. Ask me again after the flashes appear.")
            else:
                text = t("这次对话还没看到刺激记录。脑图安静时也会轻轻发光，那不是刚刚测到的放电。",
                         "We haven’t seen a stimulus in this conversation. The map glows gently at rest too; that isn’t a measured spike.")
        else:
            contrast = bool(follow and (base, target) in (("left","right"), ("right","left")))
            text = _describe(data, target, lang, follow, previous, contrast, relay_question)
            if _FIRST.search(q):
                text = t("记录按一小段一小段来计数，只凭这些总数分不出哪边先闪。", "These counts cover time windows; the totals don’t tell us which side flashed first. ") + text
            scope = named if named in ("central", "vnc") else view
            if scope in ("central", "vnc") and sides and named in ("central", "vnc"):
                cn, en = _NAMES[scope]
                text = t(f"这份记录没有把{cn}分成左右两半。", f"The {en} is not counted in left and right halves. ") + text
            elif scope in ("central", "vnc") and sides and not named:
                cn, en = _NAMES[scope]
                text = t(f"你刚看的是{cn}，记录没有把它分成左右两半。要是你指的是果蝇的眼睛：", f"You explored the {en}; it isn’t counted in left and right halves. For the fly’s eyes: ") + text
        return answer(text, label, focus=focus, subject=target if target != "both" else None)
