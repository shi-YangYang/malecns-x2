"""Private display history and prompt context; active stream and dispatch tickets are process-local."""
from __future__ import annotations

from collections import deque, OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
import re
from threading import Lock, RLock
from time import monotonic
from uuid import uuid4

from .context_tokens import count_tokens as count_context_tokens
from .chat_history import ContextStale, History, LiveReply, TurnFailure, display_reply
from .chat_sqlite import ChatDatabase, StoredHistory

COMPACT_AT_TOKENS = 50_000_000
_SESSION = re.compile(r"[0-9a-f]{32}")


class ContextBusy(RuntimeError):
    """Another turn is pending, or all session slots are in use."""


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
class _Prompt:
    recent: deque = field(default_factory=deque)
    notes: list = field(default_factory=list)
    recent_size: int = 0
    retained_tokens: int = 0
    compactions: int = 0

    def copy(self):
        return _Prompt(self.recent.copy(), self.notes.copy(), self.recent_size, self.retained_tokens, self.compactions)

    def dump(self):
        return {"recent": [[p.user.decode(), p.assistant.decode()] for p in self.recent],
                "notes": self.notes, "tokens": self.retained_tokens, "compactions": self.compactions}

    @classmethod
    def restore(cls, data):
        recent = deque(_Pair(q.encode(), a.encode()) for q, a in data["recent"])
        return cls(recent, data["notes"], sum(p.size for p in recent), data["tokens"], data["compactions"])


@dataclass
class _Session:
    touched: float
    lock: RLock = field(default_factory=RLock)
    active: object | None = None
    retired: bool = False
    history: History | StoredHistory = field(default_factory=History)
    live: LiveReply | None = None
    display_history: bool = False
    prompt: _Prompt = field(default_factory=_Prompt)

    def retire(self):
        self.retired = True
        self.active = None
        self.history = History()
        if self.live:
            self.live.close(error="context_reset")
            self.live = None
        self.prompt = _Prompt()


@dataclass(frozen=True)
class ContextTicket:
    session: str
    memory: dict
    _state: _Session = field(repr=False)
    _nonce: object = field(repr=False)
    live: LiveReply | None = field(default=None, repr=False)


class ContextStore:
    """Each session is single-flight. Distinct sessions do not serialize provider/tool I/O."""

    def __init__(self, *, compact_at_tokens=COMPACT_AT_TOKENS, count_tokens=count_context_tokens,
                 recent_bytes=24*1024, summary_bytes=4*1024,
                 max_sessions=4, ttl=180.0, clock=monotonic, db_path=None):
        if compact_at_tokens < 128 or min(recent_bytes, summary_bytes) < 32 or max_sessions < 1 or ttl <= 0:
            raise ValueError("invalid context limits")
        self.compact_at_tokens = compact_at_tokens
        self._count_tokens = count_tokens
        self.recent_bytes = recent_bytes
        self.summary_bytes = summary_bytes
        self.max_sessions = max_sessions
        self.ttl = ttl
        self._clock = clock
        self._lock = Lock()
        self._sessions = {}
        self._dead = OrderedDict()
        self._database = ChatDatabase(db_path) if db_path is not None else None

    @staticmethod
    def _validate(session):
        if not isinstance(session, str) or not _SESSION.fullmatch(session):
            raise ValueError("无效的对话会话")

    def _tombstone(self, sid, now):
        self._dead[sid] = now
        self._dead.move_to_end(sid)
        while len(self._dead) > max(128, self.max_sessions * 16):
            self._dead.popitem(last=False)

    def _evict(self, sid, state, now, *, capacity=False):
        # Never hold the global registry lock while waiting for a running effect.
        if not state.lock.acquire(blocking=False):
            return False
        try:
            if state.active is not None and state.live is not None:
                return False  # An admitted resumable answer owns its context until terminal.
            if not capacity and state.active is None and state.display_history and not isinstance(state.history, StoredHistory):
                return False  # An idle page may still be reading this transcript.
            if now - state.touched < self.ttl and (not capacity or state.active is not None):
                return False
            on_disk = isinstance(state.history, StoredHistory) and state.history.seq != 0
            del self._sessions[sid]
            if on_disk and state.active is None:
                state.live = None   # Readers already holding this state can still page the archive.
            else:
                state.retire()
                if not on_disk:
                    self._tombstone(sid, now)
            return True
        finally:
            state.lock.release()

    def _load(self, sid, now, *, create, transient=False):
        if self._database is not None and not transient:
            history = StoredHistory(self._database, sid)
            saved = history.restore()
            if saved is not None:
                return _Session(now, history=history, display_history=True, prompt=_Prompt.restore(saved))
            if create:
                return _Session(now, history=history)
        elif create:
            return _Session(now)
        return None

    def begin(self, session, *, turn=None, question=None, transient=False):
        self._validate(session)
        if turn is not None:
            self._validate(turn)
            if not isinstance(question, str) or not question.strip():
                raise ValueError("请输入问题")
        now = self._clock()
        with self._lock:
            while self._dead and now - next(iter(self._dead.values())) >= self.ttl:
                self._dead.popitem(last=False)
            for sid, state in tuple(self._sessions.items()):
                if now - state.touched >= self.ttl:
                    self._evict(sid, state, now)
            if session in self._dead:
                raise ContextStale("对话已重置，请开始新对话")
            state = self._sessions.get(session)
            if state is None:
                if len(self._sessions) >= self.max_sessions:
                    oldest = sorted(self._sessions.items(), key=lambda row: row[1].touched)
                    if not any(self._evict(k, s, now, capacity=True) for k, s in oldest):
                        raise ContextBusy("对话服务正忙")
                state = self._sessions[session] = self._load(session, now, create=True, transient=transient)
            if not state.lock.acquire(blocking=False):
                raise ContextBusy("正在回复")
        try:
            if state.retired:
                raise ContextStale("对话已重置")
            if state.active is not None:
                raise ContextBusy("正在回复")
            if turn is not None and (state.history.contains(turn) or state.live and state.live.turn == turn):
                raise ContextBusy("请恢复已有回复")
            state.touched = self._clock()
            state.active = nonce = object()
            state.live = LiveReply(turn, question) if turn is not None else None
            recent = []
            for item in state.prompt.recent:
                pair = item.within(self.recent_bytes)
                recent.extend(({"role": "user", "content": pair.user.decode()},
                               {"role": "assistant", "content": pair.assistant.decode()}))
            return ContextTicket(session, {"summary": "\n".join(state.prompt.notes), "recent": recent}, state, nonce, state.live)
        finally:
            state.lock.release()

    def _current(self, ticket):
        s = ticket._state
        return (not s.retired and s.active is ticket._nonce
                and (ticket.live is not None or self._clock() - s.touched < self.ttl))

    def _read_state(self, session):
        self._validate(session)
        with self._lock:
            state = self._sessions.get(session)
            now = self._clock()
            if state and self._evict(session, state, now):
                state = None
            if session in self._dead:
                raise ContextStale("上下文已清空")
            return state or self._load(session, now, create=False)

    def history(self, session, *, before=None, after=None):
        if ((before is not None and after is not None)
                or any(type(i) is not int or not 0 < i < 2**53 for i in (before, after) if i is not None)):
            raise ValueError("无效的历史游标")
        s = self._read_state(session)
        if s is None:
            return {"items": [], "older": False, "newer": False, "active": None, "present": False, "expires_ms": 0}
        with s.lock:
            if s.retired:
                raise ContextStale("上下文已清空")
            # Resuming a page is not visitor activity. Manually paging the transcript is.
            now = self._clock()
            if before is not None or after is not None:
                s.touched = now
            live = (s.live.descriptor(include_prefix=before is None and after is None)
                    if s.active is not None and s.live else None)
            return {**s.history.page(before, after), "active": live, "present": True,
                    "expires_ms": 0 if s.display_history or live else max(0, int(1000 * (self.ttl - (now - s.touched))))}

    def follow(self, session, turn, emit, offset=0):
        self._validate(turn)
        if type(offset) is not int or not 0 <= offset < 2**53:
            raise ValueError("无效的回复游标")
        s = self._read_state(session)
        if s is not None:
            with s.lock:
                if s.retired:
                    raise ContextStale("上下文已清空")
                live = s.live
                if not live or live.turn != turn:
                    # The turn may have finished and another started since history().
                    done = s.history.completed(turn)
                    if done is not None: return done
                    live = None
            if live:
                return live.follow(emit, offset)
        raise TurnFailure("turn_gone")

    def is_current(self, ticket):
        with ticket._state.lock:
            if not self._current(ticket):
                return False
            ticket._state.touched = self._clock()
            return True

    @contextmanager
    def guard(self, ticket):
        """Fence effect dispatch against reset; no other visitor's context lock is held."""
        with ticket._state.lock:
            if not self._current(ticket):
                raise ContextStale("对话已结束")
            ticket._state.touched = self._clock()
            try:
                yield
            finally:
                ticket._state.touched = self._clock()

    def _fold(self, state, pair):
        # Short, attributed extracts; neither commands nor inferred robot measurements.
        note = pair.within(max(12, min(640, self.summary_bytes // 3) - 8))
        clean = lambda b: " ".join(b.decode().split())
        line = "Q: " + clean(note.user) + " / A: " + clean(note.assistant)
        if line not in state.notes:
            state.notes.append(line)
            # Anchor the opening subject, then favor the newest non-duplicate exchanges.
            while len("\n".join(state.notes).encode()) > self.summary_bytes and len(state.notes) > 1:
                del state.notes[1 if len(state.notes) > 2 else 0]

    def _compact(self, state):
        """Commit the incrementally folded prefix, then re-tokenize the surviving text."""
        def checkpoint_tokens():
            return self._count_tokens("\n".join(state.notes)) + sum(
                self._count_tokens(p.user.decode()) + self._count_tokens(p.assistant.decode())
                for p in state.recent)

        # The independent model projection normally fits easily. For a smaller
        # threshold, preserve complete recent pairs before resorting to excerpts.
        while (tokens := checkpoint_tokens()) >= self.compact_at_tokens:
            if len(state.recent) > 1:
                older = state.recent.popleft()
                state.recent_size -= older.size
                self._fold(state, older)
            elif state.notes:
                if len(state.notes) > 1:
                    state.notes.pop(0)
                else:
                    note = state.notes[0].encode()
                    state.notes[:] = [_excerpt(note, len(note) // 2).decode()] if len(note) > 6 else []
            else:
                pair = state.recent[0]
                state.recent[0] = pair.within(pair.size // 2)
                state.recent_size = state.recent[0].size
        state.retained_tokens = tokens
        state.compactions += 1

    def finish(self, ticket, user, assistant, *, reply=None, remember=True):
        if not isinstance(user, str) or not isinstance(assistant, str):
            raise ValueError("无效的对话内容")
        with ticket._state.lock:
            if not self._current(ticket):
                return False
            s = ticket._state
            public = display_reply(reply) if reply is not None else {"text": assistant}
            if remember:
                turn = ticket.live.turn if ticket.live else uuid4().hex
                prompt = s.prompt.copy()
                self._remember(prompt, user, assistant)
                if isinstance(s.history, StoredHistory):
                    # Publish neither history_seq nor new model context until COMMIT succeeds.
                    seq = s.history.append(turn, user, public, prompt.dump())
                    s.display_history = True
                else:
                    seq = s.history.append(turn, user, public)
                    if prompt.compactions != s.prompt.compactions:
                        s.history.retain(len(prompt.recent))
                s.prompt = prompt
                if ticket.live:
                    s.display_history = True
                    public["history_seq"] = seq
                    if reply is not None:
                        reply["history_seq"] = seq
            if ticket.live:
                ticket.live.close(reply=public)
                if not remember:
                    s.live = None  # Intercepted questions are not retrievable after completion.
            s.touched = self._clock()
            s.active = None
            return True

    def _remember(self, s, user, assistant):
        pair = _Pair(user.encode("utf-8", "replace"), assistant.encode("utf-8", "replace"))
        tokens = self._count_tokens(user) + self._count_tokens(assistant)
        s.recent.append(pair)
        s.recent_size += pair.size
        s.retained_tokens += tokens
        while len(s.recent) > 1 and (s.recent_size > self.recent_bytes or len(s.recent) > 12):
            older = s.recent.popleft()
            s.recent_size -= older.size
            self._fold(s, older)
        if s.recent_size > self.recent_bytes:
            # Only the bounded model projection is excerpted, never the display transcript.
            s.recent[0] = s.recent[0].within(self.recent_bytes)
            s.recent_size = s.recent[0].size
        if s.retained_tokens >= self.compact_at_tokens:
            self._compact(s)

    def cancel(self, ticket, error="chat_error"):
        s = ticket._state
        with s.lock:
            if s.active is ticket._nonce:
                if ticket.live:
                    ticket.live.close(error=error)
                s.touched = self._clock()
                s.active = None

    def reset(self, session):
        self._validate(session)
        with self._lock:
            state = self._sessions.get(session)
            self._tombstone(session, self._clock())
            if state is None and self._database is not None:
                self._database.reset(session)
        if state is not None:
            with state.lock:
                if self._database is not None:
                    self._database.reset(session)
                state.retire()
            with self._lock:
                if self._sessions.get(session) is state:
                    del self._sessions[session]
