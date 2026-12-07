"""Private, in-memory display projection. Reading a page or a live turn never runs the agent."""
from array import array
import json
from threading import Condition

PAGE = 16
PAGE_BYTES = 256 * 1024  # A page budget, not a truncation limit: always return one whole turn.
_PUBLIC = ("text", "lang", "topic", "subject", "focus", "cell", "cells", "error", "receipt", "notice")


def display_reply(reply):
    # History is presentational. In particular it contains no executable open/face/suggest intent.
    return {key: reply[key] for key in _PUBLIC if key in reply}


def encode_turn(seq, turn, question, reply):
    """Both history backends store the same display-only record, byte for byte."""
    item = {"seq": seq, "turn": turn, "question": question, "reply": display_reply(reply)}
    return json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace")


def completed_reply(record):
    return {**record["reply"], "history_seq": record["seq"]}


class ContextStale(RuntimeError):
    """The conversation has been reset or its owner is no longer current."""


class History:
    """UTF-8 records plus direct offsets. Paging near either end decodes only that page."""
    def __init__(self):
        self.base = 0
        self.data = bytearray()
        self.offsets = array("Q", [0])
        self.turns = {}  # Retained opaque IDs -> sequence, never a second transcript.

    def append(self, turn, question, reply):
        seq = self.base + len(self.offsets)
        self.data.extend(encode_turn(seq, turn, question, reply))
        self.offsets.append(len(self.data))
        self.turns[turn] = seq
        return seq

    def contains(self, turn):
        return turn in self.turns

    def completed(self, turn):
        seq = self.turns.get(turn)
        if seq is None: return None
        pos = seq - self.base - 1
        row = json.loads(self.data[self.offsets[pos]:self.offsets[pos+1]])
        return completed_reply(row)

    def retain(self, count):
        drop = len(self.offsets) - 1 - count
        if drop > 0:
            cut = self.offsets[drop]
            del self.data[:cut]
            self.offsets = array("Q", (offset - cut for offset in self.offsets[drop:]))
            self.base += drop
            self.turns = {turn:seq for turn,seq in self.turns.items() if seq > self.base}

    def page(self, before=None, after=None):
        n = len(self.offsets) - 1
        if after is not None:
            lo = max(0, min(n, after - self.base))
            hi = min(n, lo + PAGE)
            while hi > lo + 1 and self.offsets[hi] - self.offsets[lo] > PAGE_BYTES:
                hi -= 1
        else:
            hi = n if before is None else max(0, min(n, before - self.base - 1))
            lo = max(0, hi - PAGE)
            while lo < hi - 1 and self.offsets[hi] - self.offsets[lo] > PAGE_BYTES:
                lo += 1
        items = [json.loads(self.data[self.offsets[i]:self.offsets[i+1]]) for i in range(lo, hi)]
        return {"items": items, "older": lo > 0, "newer": hi < n}


class TurnFailure(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class LiveReply:
    """One producer; a lost response or a read-only follower cannot restart it."""
    def __init__(self, turn, question):
        self.turn, self.question = turn, question
        self.condition = Condition()
        self.phase, self.pieces = "thinking", []
        self.reply = self.error = None

    def descriptor(self, *, include_prefix):
        with self.condition:
            state = "streaming" if self.pieces else self.phase
            result = {"turn": self.turn, "question": self.question, "state": state}
            if include_prefix:
                result.update(partial="".join(self.pieces), offset=len(self.pieces))
            return result

    def publish(self, kind, fields):
        with self.condition:
            if self.error or self.reply is not None:
                raise TurnFailure(self.error or "invalid_turn")
            if kind == "delta":
                self.pieces.append(fields["text"])
            elif kind == "status":
                self.phase = fields["state"]
            self.condition.notify_all()

    def close(self, reply=None, error=None):
        with self.condition:
            self.reply, self.error = reply, error
            self.question = ""
            self.pieces.clear()
            self.condition.notify_all()

    def follow(self, emit, offset):
        phase = None
        while True:
            with self.condition:
                changed = self.condition.wait_for(
                    lambda: self.reply is not None or self.error or phase != self.phase or len(self.pieces) > offset,
                    timeout=12)
                if self.error:
                    raise TurnFailure(self.error)
                if self.reply is not None:
                    return self.reply
                if offset > len(self.pieces):
                    raise ValueError("无效的回复游标")
                new_phase = self.phase
                delta = "".join(self.pieces[offset:])
                offset = len(self.pieces)
            # Never hold a context or writer lock across socket I/O. The heartbeat
            # also discovers an abandoned follower during a long silent think.
            if phase != new_phase or not changed:
                emit("status", state=new_phase)
            phase = new_phase
            if delta:
                emit("delta", text=delta)
