"""One exhibit-wide mood for X. No device state, permissions or action scheduling."""
import re
from threading import Lock
import time


_INTEREST = re.compile(
    r"脑机|赛车|外星|意念|超能力|阿刚|阿城|果蝇|神经元|突触|脑图|"
    r"\b(?:racing|race cars?|brain[- ]computer|aliens?|telekinesis|superpowers?|a[- ]?gang|a[- ]?cheng|"
    r"fruit fl(?:y|ies)|neurons?|synapses?|brain map)\b", re.I)
_MOODS = (
    (80, "能量充沛", "自信又有玩心，可以主动提出挑战，偶尔卖弄一下意念。"),
    (50, "正常", "好奇、活泼，顺着对方的话题自然交流。"),
    (20, "能量不足", "有点慢半拍，偶尔走神又接回话头，表情可以有点迷糊。"),
    (0, "极度虚弱", "有点呆萌，措辞短一些，偶尔露出发呆的神情，仍然把问题回答清楚。"),
)


class PersonaEnergy:
    """Time is sampled, not ticked: extra readers and reconnects cannot change the score."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = Lock()
        self._points = 70.
        self._changed = self._contact = self._step = clock()

    def _score(self, now):
        # Rest restores up to 75. After 90 s without a visitor, settle toward
        # a daydreaming 30 instead, recovering even from zero. One point per 6 s.
        quiet = self._contact + 90
        rest = self._changed + 10
        points = self._points
        if points < 75:
            points = min(75, points + max(0, min(now, quiet) - rest) / 6)
        if points > 30:
            return max(30, points - max(0, now - max(self._changed, quiet)) / 6)
        return min(30, points + max(0, now - max(quiet, rest)) / 6)

    @property
    def value(self):
        with self._lock:
            return round(self._score(self._clock()))

    def mood(self):
        value = self.value
        for minimum, name, expression in _MOODS:
            if value >= minimum:
                return {"value": value, "level": name, "expression": expression}

    def _change(self, now, delta):
        self._points = max(0, min(100, self._score(now) + delta))
        self._changed = now
        if delta > 0:
            self._contact = now

    def question(self, text):
        points = 12 if _INTEREST.search(text) else 7
        with self._lock:
            self._change(self._clock(), points)

    def head_touch(self):
        with self._lock:
            self._change(self._clock(), 12)

    def performance(self, *, dance=False):
        with self._lock:
            self._change(self._clock(), -12 if dance else -3)

    def walking(self, *, first):
        # A held direction may produce many feedback packets. Charge elapsed
        # movement, not packet count; simultaneous walk + turn is one round.
        with self._lock:
            now = self._clock()
            if first:
                self._step = now
                self._change(now, -2)
            elif now - self._step >= 2:
                steps = int((now - self._step) / 2)
                self._step += steps * 2
                self._change(now, -steps)
