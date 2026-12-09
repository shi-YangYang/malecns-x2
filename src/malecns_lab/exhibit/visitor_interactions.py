"""Small bilingual, read-only activities grounded in the displayed atlas."""
import re

QUIZ = "brain_region_quiz"
COMPARE = "compare_cell_types"
# A visitor can name the answer in either language, independent of display language.
_REGIONS = {"optic":("视叶","optic lobe"), "central":("中央脑","central brain"), "vnc":("腹神经索","ventral nerve cord")}
_CARDS = {
    "vision": ("optic","复眼送来的视觉信号，最先会在哪个脑区处理？","Which region first processes visual input from my compound eyes?"),
    "heading": ("central","哪一处有帮助我追踪朝向的环状活动？","Which region contains ring activity that tracks my heading?"),
    "legs": ("vnc","哪个部位参与协调我的六条腿？","Which region helps coordinate my six legs?"),
}
CELL = r"[a-zA-Z0-9_][a-zA-Z0-9_./+\-]{0,39}"
PARAMS = {
    QUIZ: {"card":{"type":"string","enum":list(_CARDS)}, "choice":{"type":"string","enum":["ask",*_REGIONS]}},
    COMPARE: {k:{"type":"string","pattern":f"^{CELL}$","description":"图谱中的细胞类型，如 L2 或 PFL2"} for k in ("first","second")},
}


def activity(name, args, lang):
    en = lang=="en"
    if name==QUIZ:
        card, choice = args["card"], args["choice"]
        key, zh, english = _CARDS[card]
        question = english if en else zh
        options = [_REGIONS[k][en] for k in _REGIONS]
        item = dict(kind=name,available=True,key=card,card=card,question=question,options=options,source="展台脑图")
        if choice=="ask":
            return {**item,"guidance":"Ask the clue and offer the three choices. Wait for the visitor; do not give the answer."}
        return {**item,"correct":choice==key,"solution":_REGIONS[key][en]}
    from .agent_tools import find_cells
    def sample(name):
        cells, count = find_cells(name)
        return {"type":name,"count":count,"example_ids":[c["id"] for c in cells[:2]]}
    return dict(kind=COMPARE,available=True,key=":".join(args[k].casefold() for k in ("first","second")),
                first=sample(args["first"]),second=sample(args["second"]),source="展台图谱样本",
                scope="Loaded exhibit sample only, not whole-brain totals; zero means not in this sample.")


def describe(item, en):
    if item["kind"]==QUIZ:
        return item["question"]+" "+(" / ".join(item["options"]))+("?" if en else "？")
    a,b=item["first"],item["second"]
    return (f"In the exhibit sample I found {a['count']} {a['type']} and {b['count']} {b['type']} cells." if en else
            f"我在展台图谱样本里找到 {a['count']} 个 {a['type']}、{b['count']} 个 {b['type']} 细胞。")


def _question_card(q):
    if not re.search(r'猜.{0,4}脑区|脑区.{0,4}(?:谜|猜|问答)|brain.?region quiz|guess.{0,8}(?:region|brain)',q,re.I):
        return None
    return "heading" if re.search("朝向|方向|heading",q,re.I) else "vision" if re.search("视觉|眼|vision",q,re.I) else "legs"


_NEXT = re.compile(r"(?:再来(?:一|个|一道)*题|下一题|再猜一个|one more|next (?:question|round)|another (?:one|quiz))",re.I)


def _next(card):
    cards=list(_CARDS)
    return cards[(cards.index(card)+1)%len(cards)]


def interaction_call(q, recent=(), shared_card=None):
    card=_question_card(q)
    if card:
        return QUIZ,dict(card=card,choice="ask")
    previous=shared_card if shared_card in _CARDS else None
    awaiting=previous is not None
    # Replay the bounded user-side transcript only. No global participant or model-written answer key.
    for turn in recent:
        if turn["role"]!="user": continue
        text=turn["content"].strip(" ?？。!！")
        picked=_question_card(text)
        if picked:
            previous,awaiting=picked,True
        elif previous and _NEXT.fullmatch(text):
            previous,awaiting=_next(previous),True
        elif previous and any(label.casefold() in text.casefold() for labels in _REGIONS.values() for label in labels):
            awaiting=False
        else:
            previous,awaiting=None,False
    if previous and _NEXT.fullmatch(q):
        return QUIZ,dict(card=_next(previous),choice="ask")
    if not awaiting:
        previous=shared_card
    if previous in _CARDS:
        for key,labels in _REGIONS.items():
            if re.fullmatch(r'(?:我猜|我选|是|应该是|i guess |i choose |the )?\s*(?:'+
                            '|'.join(map(re.escape,labels))+r')\s*(?:吧|吗|[！!.。?？])?',q,re.I):
                return QUIZ,dict(card=previous,choice=key)
    pair = re.search(r'(?:对比|比较|compare)\s*('+CELL+r')\s*(?:与|和|跟|、|\band\b|\bvs\.?\s*)\s*('+CELL+r')',q,re.I)
    if pair:
        return COMPARE,{"first":pair[1],"second":pair[2]}
    return None
