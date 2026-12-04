"""Visitor-selectable Pip faces. Ambient, voice-session and factory status films stay private."""
from typing import NamedTuple


class Face(NamedTuple):
    key: str
    zh: str
    en: str
    group: str
    cue: str
    aliases: tuple = ()


LIBRARY = (
    Face("wink", "眨眨眼", "wink", "招牌", "眨眨眼，我们对上暗号啦。", ("眨眼",)),
    Face("curious", "好奇探头", "curious peek", "招牌", "咦，你发现什么啦？", ("好奇",)),
    Face("starry", "星星眼", "starry eyes", "招牌", "哇，我的眼睛亮起来啦！"),
    Face("hearts", "爱心泡泡", "heart bubbles", "招牌", "送你一颗爱心泡泡。", ("爱心眼",)),
    Face("joy", "笑弯弯", "happy eyes", "好心情", "你看，我笑得眼睛都弯啦。", ("开心", "微笑")),
    Face("giggle", "偷偷笑", "giggle", "好心情", "嘻嘻，被你发现啦。", ("偷笑",)),
    Face("cheer", "欢呼雀跃", "cheer", "好心情", "好耶，触角都要飞起来啦！", ("欢呼", "狂喜")),
    Face("proud", "小得意", "proud", "好心情", "嘿，这次被我猜中了。", ("得意",)),
    Face("blush", "害羞脸", "blush", "好心情", "别盯着我看嘛。", ("害羞", "脸红")),
    Face("cuddle", "撒个娇", "puppy eyes", "好心情", "再陪我待一小会儿嘛。", ("撒娇",)),
    Face("fond", "满眼崇拜", "admiration", "好心情", "哇，你是怎么想到的？", ("崇拜",)),
    Face("touched", "被感动了", "moved", "好心情", "谢谢你，我把这句话收好啦。", ("感动",)),
    Face("sad", "垂眼难过", "sad eyes", "小情绪", "我的触角也垂下来了。", ("难过", "伤心")),
    Face("teary", "泪汪汪", "teary eyes", "小情绪", "哎呀，眼角挂了一滴小水珠。", ("想哭", "流泪")),
    Face("sympathy", "心疼你", "sympathy", "小情绪", "来，我在这儿陪着你。", ("同情", "心疼")),
    Face("grumpy", "气鼓鼓", "grumpy", "小情绪", "哼，我要鼓一会儿气。", ("生气",)),
    Face("furious", "气到冒烟", "fuming", "小情绪", "呼，让我吹散这团气。", ("很生气", "大怒")),
    Face("serious", "一本正经", "serious", "小情绪", "好，这次我认认真真地听。", ("严肃",)),
    Face("puzzled", "满头问号", "puzzled", "小情绪", "咦，这两个线索怎么对不上？", ("疑惑", "困惑", "问号脸")),
    Face("startled", "吓一跳", "startled", "小情绪", "哇，差点把我吓飞了！", ("震惊", "惊讶", "惊吓")),
    Face("sleepy", "犯困了", "sleepy", "小剧场", "我的眼皮，有一点点重。", ("困倦", "犯困")),
    Face("nap", "打个盹", "catnap", "小剧场", "借我一片叶子，眯一小会儿。", ("打盹", "睡觉")),
    Face("bored", "百无聊赖", "bored", "小剧场", "我已经数完三遍触角啦。", ("无聊",)),
    Face("dizzy", "晕乎乎", "dizzy", "小剧场", "等等，刚才是哪边在转？", ("眩晕", "转圈眼")),
    Face("peek", "躲猫猫", "peekaboo", "小剧场", "你看不见我，看得见吗？", ("捉迷藏",)),
    Face("focus", "目不转睛", "focused", "小剧场", "嘘，我正盯着那个小亮点。", ("专注",)),
    Face("mischief", "鬼点子", "mischief", "小剧场", "嘿，我有个小小的鬼点子。", ("调皮", "坏笑")),
    Face("pixel", "像素玩家", "pixel eyes", "小剧场", "左右左右，下一关！", ("游戏眼", "像素眼")),
)
FACES = {f.key: f.zh for f in LIBRARY}
FACE_EN = {f.key: f.en for f in LIBRARY}
