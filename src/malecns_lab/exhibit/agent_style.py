"""Pip's spoken subset of remove-ai-feel@56e1c0c (DeepSeek contract and anti-patterns).

See licenses/remove-ai-feel-MIT.txt. No second generation or rewriting of facts.
"""

from pathlib import Path

from .pip_facts import relevant_facts


# Adapted from dafeiyu-astrbot v2.1 (see licenses/dafeiyu-astrbot-MIT.txt).
_PERSONA = (Path(__file__).with_name("prompts") / "pip.persona.txt").read_text(encoding="utf-8").strip()


def spoken_style(language):
    delivery = ("In English, call yourself Pip. Keep your playful fly perspective. Use everyday words, "
                "not a formal introduction, a recap or a routine offer to help."
                if language == "en" else
                "用自然的口语，不复述提问，不用排比、总结或客服套话。问数量就说数量，别添没依据的本领。")
    return _PERSONA + "\n" + delivery


def visitor_style(context, robot_event=None):
    """Never mix a preference into the evidence for a tool receipt."""
    lang = context["language"]
    style = spoken_style(lang)
    if context.get("observation") is not None or robot_event:
        return style
    style += ("\nYou only have the conversation. Treat make-believe as such; don't guess what is on site."
              if lang == "en" else
              "\n本轮只有对话，现场画面、气味和实时脑活动都未知。问现场就只说不知道的部分，别猜。闲聊可以玩假设，别编见闻或新发现。玩伴说心里话时只聊那件事，不转去科普。")
    facts = relevant_facts(context["question"], lang)
    if facts:
        style += ("\nBackground: " if lang == "en" else "\n相关背景：") + facts
        style += ("\nOnly use the facts that answer this question. Leave room for your friend to respond."
                  if lang == "en" else "\n选最贴题的一点，用自己的话回答。事实部分说准，不添没给出的细节。")
    return style


# A narrow streaming subset of cleanOutbound. Only whole courtesy openers,
# never “yes”, “sure”, negations, quoted material, numbers or TTS punctuation.
_OPENERS = ("好问题！", "这是个好问题！", "很高兴为您服务！", "很高兴为你解答！",
            "great question!", "good question!", "excellent question!", "happy to help!")


def spoken_text(text, *, partial=False):
    start = text.lstrip()
    lower = start.lower()
    for opener in _OPENERS:
        if lower.startswith(opener):
            body = start[len(opener):].lstrip()
            return body or ("" if partial else start)
        if partial and opener.startswith(lower):
            return ""
    return start or ("" if partial else text)


class SpokenStream:
    """Hold only a possible split opener; send ordinary first tokens immediately."""

    def __init__(self, send):
        self.send = send
        self.prefix = ""

    def push(self, chunk):
        if self.prefix is None:
            visible = chunk
        else:
            self.prefix += chunk
            visible = spoken_text(self.prefix, partial=True)
            if visible:
                self.prefix = None
        if visible:
            self.send(visible)

    def finish(self, raw):
        text = spoken_text(raw)
        if self.prefix is not None and self.send:
            self.send(text)
        return text
