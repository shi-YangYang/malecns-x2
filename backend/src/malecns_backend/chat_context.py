"""Private display history and prompt context; active stream and dispatch tickets are process-local."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
import re
from threading import Lock, RLock
from time import monotonic
from uuid import uuid4

from .context_tokens import count_tokens as count_context_tokens
from .chat_history import ContextStale, History, LiveReply, TurnFailure, display_reply
from .chat_prompt import PromptMemory
from .chat_sqlite import ChatDatabase, StoredHistory

COMPACT_AT_TOKENS = 50_000_000
_SESSION = re.compile(r"[0-9a-f]{32}")


class ContextBusy(RuntimeError):
    """Another turn is pending, or all session slots are in use."""


@dataclass
class _Session:
    touched: float
    lock: RLock = field(default_factory=RLock)
    active: object | None = None
    retired: bool = False
    history: History | StoredHistory = field(default_factory=History)
    live: LiveReply | None = None
    display_history: bool = False
    prompt: PromptMemory = field(default_factory=PromptMemory)

    def retire(self):
        self.retired = True
        self.active = None
        self.history = History()
        if self.live:
            self.live.close(error="context_reset")
            self.live = None
        self.prompt = PromptMemory()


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
                return _Session(now, history=history, display_history=True, prompt=PromptMemory.restore(saved))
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
            return ContextTicket(session, state.prompt.for_agent(self.recent_bytes), state, nonce, state.live)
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
                prompt.remember(user, assistant, count_tokens=self._count_tokens, recent_bytes=self.recent_bytes,
                                summary_bytes=self.summary_bytes, threshold=self.compact_at_tokens)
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
