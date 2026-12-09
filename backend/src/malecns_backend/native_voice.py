"""X2 reads committed text. Only the current, connected microphone lease can take it."""
from collections import deque
import logging
from threading import RLock

from malecns_lab.exhibit.speech import CUES
from malecns_lab.exhibit.voice.lane import TEXT_LIMIT


LOG = logging.getLogger(__name__)


class NativeNarrator:
    def __init__(self):
        self.lock = RLock()
        self.live = self.playing = False
        self.generation = 0
        self.owner = self.thinking = self.sent = None
        self.parts = deque()

    def connected(self, live):
        with self.lock:
            self.live = live
            self.playing = False
            self.sent = None
            self.begin()

    def begin(self, owner=None, *, thinking=False):
        with self.lock:
            self.generation += 1
            self.owner = owner
            self.thinking = self.generation if thinking else None
            self.parts.clear()
            return self.generation

    def reset(self, owner):
        with self.lock:
            if owner == self.owner:
                self.begin()

    def thinking_ticket(self):
        with self.lock:
            return self.thinking

    def finish_thinking(self, ticket):
        with self.lock:
            if self.thinking == ticket:
                self.thinking = None

    def say(self, ticket, text):
        with self.lock:
            if not self.live or ticket != self.generation or not text.strip():
                return False
            # Send normal replies whole; bound each wire frame, not the answer.
            text = ' '.join(text.split())
            self.parts.clear()
            while len(text) > TEXT_LIMIT:
                prefix = text[:TEXT_LIMIT]
                cut = max(prefix.rfind(ch) for ch in '。！？.!?；;，, ')
                cut = cut + 1 if cut >= TEXT_LIMIT // 2 else TEXT_LIMIT
                self.parts.append(text[:cut].strip())
                text = text[cut:].lstrip()
            if text:
                self.parts.append(text)
            return True

    def cue(self, ticket, key):
        if key in CUES:
            self.say(ticket, CUES[key])

    def take_text(self):
        with self.lock:
            if self.live and self.parts and self.sent is None and not self.playing:
                self.sent = self.generation
                return self.parts.popleft()
            return None

    def receipt(self, accepted, playing):
        with self.lock:
            self.playing = playing
            if self.sent is not None:
                self.finish_thinking(self.sent)
                if accepted is not True and self.sent == self.generation:
                    self.parts.clear()  # Unknown outcome: do not resend.
                    LOG.warning("未收到 X2 原厂朗读确认；本轮不重播")
                self.sent = None

    def available(self):
        with self.lock: return self.live

    def busy(self):
        with self.lock:
            return bool(self.playing or self.sent is not None or self.parts)

    def close(self):
        self.connected(False)
