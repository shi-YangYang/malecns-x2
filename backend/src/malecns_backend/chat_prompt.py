"""Bounded conversation memory for the model, independent of the visitor transcript."""
from collections import deque
from dataclasses import dataclass, field


def _excerpt(text: bytes, budget: int) -> bytes:
    """Return a UTF-8-safe excerpt of both ends; the gap is explicit, not a fabricated quote."""
    if len(text) <= budget:
        return text
    room = max(0, budget - 3)
    left = (room * 2) // 3
    head = text[:left].decode("utf-8", "ignore").encode()
    if not head:
        # Even a tight budget should retain a whole leading glyph when possible.
        head = text[:room].decode("utf-8", "ignore")[:1].encode()
    right = room - len(head)
    tail = text[-right:].decode("utf-8", "ignore").encode() if right else b""
    return head + ("…".encode() if budget >= 3 else b"") + tail


@dataclass(frozen=True)
class _Pair:
    user: bytes
    assistant: bytes

    @property
    def size(self):
        return len(self.user) + len(self.assistant)

    def within(self, budget):
        if self.size <= budget:
            return self
        ask = min(len(self.user), budget - min(len(self.assistant), budget // 2))
        return _Pair(_excerpt(self.user, ask), _excerpt(self.assistant, budget - ask))


@dataclass
class PromptMemory:
    recent: deque = field(default_factory=deque)
    notes: list = field(default_factory=list)
    recent_size: int = 0
    retained_tokens: int = 0
    compactions: int = 0

    def copy(self):
        return PromptMemory(self.recent.copy(), self.notes.copy(), self.recent_size, self.retained_tokens, self.compactions)

    def dump(self):
        return {"recent": [[p.user.decode(), p.assistant.decode()] for p in self.recent],
                "notes": self.notes, "tokens": self.retained_tokens, "compactions": self.compactions}

    @classmethod
    def restore(cls, data):
        recent = deque(_Pair(q.encode(), a.encode()) for q, a in data["recent"])
        return cls(recent, data["notes"], sum(p.size for p in recent), data["tokens"], data["compactions"])

    def for_agent(self, recent_bytes):
        recent = []
        for item in self.recent:
            pair = item.within(recent_bytes)
            recent.extend(({"role": "user", "content": pair.user.decode()},
                           {"role": "assistant", "content": pair.assistant.decode()}))
        return {"summary": "\n".join(self.notes), "recent": recent}

    def remember(self, user, assistant, *, count_tokens, recent_bytes, summary_bytes, threshold):
        pair = _Pair(user.encode("utf-8", "replace"), assistant.encode("utf-8", "replace"))
        tokens = count_tokens(user) + count_tokens(assistant)
        self.recent.append(pair)
        self.recent_size += pair.size
        self.retained_tokens += tokens
        while len(self.recent) > 1 and (self.recent_size > recent_bytes or len(self.recent) > 12):
            older = self.recent.popleft()
            self.recent_size -= older.size
            self._fold(older, summary_bytes)
        if self.recent_size > recent_bytes:
            # Only the bounded model projection is excerpted, never the display transcript.
            self.recent[0] = self.recent[0].within(recent_bytes)
            self.recent_size = self.recent[0].size
        if self.retained_tokens >= threshold:
            self._compact(count_tokens, threshold, summary_bytes)

    def _fold(self, pair, summary_bytes):
        # Short, attributed extracts; neither commands nor inferred robot measurements.
        note = pair.within(max(12, min(640, summary_bytes // 3) - 8))
        clean = lambda b: " ".join(b.decode().split())
        line = "Q: " + clean(note.user) + " / A: " + clean(note.assistant)
        if line not in self.notes:
            self.notes.append(line)
            # Anchor the opening subject, then favor the newest non-duplicate exchanges.
            while len("\n".join(self.notes).encode()) > summary_bytes and len(self.notes) > 1:
                del self.notes[1 if len(self.notes) > 2 else 0]

    def _compact(self, count_tokens, threshold, summary_bytes):
        """Commit the incrementally folded prefix, then re-tokenize the surviving text."""
        def checkpoint_tokens():
            return count_tokens("\n".join(self.notes)) + sum(
                count_tokens(p.user.decode()) + count_tokens(p.assistant.decode())
                for p in self.recent)

        # The independent model projection normally fits easily. For a smaller
        # threshold, preserve complete recent pairs before resorting to excerpts.
        while (tokens := checkpoint_tokens()) >= threshold:
            if len(self.recent) > 1:
                older = self.recent.popleft()
                self.recent_size -= older.size
                self._fold(older, summary_bytes)
            elif self.notes:
                if len(self.notes) > 1:
                    self.notes.pop(0)
                else:
                    note = self.notes[0].encode()
                    self.notes[:] = [_excerpt(note, len(note) // 2).decode()] if len(note) > 6 else []
            else:
                pair = self.recent[0]
                self.recent[0] = pair.within(pair.size // 2)
                self.recent_size = self.recent[0].size
        self.retained_tokens = tokens
        self.compactions += 1
