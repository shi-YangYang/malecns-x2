"""Recognize one visitor-requested quarter turn. Never infer a destination or an arbitrary angle."""
import re

from .agent_policy import normal

_ASR = str.maketrans("點轉邊請幫讓機靈個體動約謝嗎鐘這來側彎", "点转边请帮让机灵个体动约谢吗钟这来侧弯")
_QUARTER = r"(?:大?约)?(?:90|九十)(?:度|°)"
_ZH = re.compile(
    r"(?:原地)?(?:(?:向|往|朝)?(?P<before>[左右])(?:边|侧)?(?:原地)?(?:旋转|转(?:向|身|动|弯)?|拐(?:弯)?)"
    r"|转(?:身)?(?:向|到|往|朝)(?P<after>[左右])(?:边|侧|方)?)(?:一下)?"
    rf"(?:{_QUARTER})?(?:一下|吧|呀|好吗|可以吗)?"
)
_EN = re.compile(r"(?:turn|rotate|pivot) (?:in place )?(?:(?:90|ninety) (?:degrees? )?)?"
                 r"(?:to (?:the |your )?)?(left|right)(?: in place)?"
                 r"(?: (?:by |about )?(?:90|ninety)\s*(?:degrees?|°))?(?:,? please)?")

def turn_request(text):
    """Return left/right, 'which' for a bare request to turn, or None (not an instruction)."""
    s = normal(text).translate(_ASR).strip(" ，,.!?。！？")
    en = re.sub(r"^(?:(?:hey )?(?:x|pip)[, ]+)?(?:(?:please|could you|can you|would you|ask the robot to) )*", "", s)
    if m := _EN.fullmatch(en):
        # Don't accept two angle specifications even if both happen to be supported.
        return m[1] if len(re.findall(r"90|ninety", en)) <= 1 else None
    if en in ("turn", "turn in place", "rotate in place"): return "which"
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"^(?:(?:你好[,，]?)?(?:点点|艾克斯|x(?![a-z0-9]))[,，:：]?|(?:现在|请|麻烦|帮我|给我|让|叫|控制|这台|机器人|灵犀|x2|它|你))+", "", s)
    if m := _ZH.fullmatch(s):
        return "left" if (m["before"] or m["after"]) == "左" else "right"
    if re.fullmatch(r"(?:原地)?(?:转向|转个向|转身|转个弯)(?:一下|吧)?", s): return "which"
    return None
