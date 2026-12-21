"""Tap-to-talk: an attached player is not permission to capture a visitor."""
import logging
import os
import secrets
import select
import subprocess
import threading
import time

from malecns_lab.exhibit.pc2_wire import ident
from malecns_lab.exhibit.speech_engine import offline_env
from malecns_lab.exhibit.voice.input import Segmenter, meaningful
from .api.routes import guide
from .chat_context import ContextBusy, ContextStale

LOG = logging.getLogger(__name__)
VIEWER_TTL = 5.0  # A visible page renews once a second; losing the page is fail-closed.


def page_context(value):
    # A display may supply only its opaque chat handle and the view it already shows.
    # Never accept a transcript, a tool, a robot session or a microphone permit here.
    if (not isinstance(value, dict) or not {"session", "turn"} <= value.keys()
            or value.keys() - {"session", "turn", "topic", "view", "focus", "round", "windows"}
            or not all(ident(value[k]) for k in ("session", "turn"))
            or any(v is not None and (not isinstance(v, str) or len(v) > 256)
                   for k, v in value.items() if k in ("topic", "view", "focus", "round"))
            or type(value.get("windows", 0)) is not int or value.get("windows", 0) < 0):
        raise ValueError("无效的展示页对话")
    return dict(value)


class Dialogue:
    def __init__(self, server, recognizer, *, playback_guarded=False, clock=time.monotonic,
                 on_event=None, window=32):
        self.server, self.asr, self.clock, self.window = server, recognizer, clock, window
        self.playback_guarded = playback_guarded
        self.on_event = on_event or (lambda kind, **data: None)
        self.cv = threading.Condition()
        self.vad = Segmenter()
        self.online = self.closed = self.processing = False
        self.grant = self.sid = self.topic = self.pending = None
        self.page = self.admitted = None
        self.phase = 'idle'
        self.read_only = False
        self.last_turn = None  # private continuation, not a microphone grant
        self.viewer_until = self.until = self.echo_until = 0.
        self.revoked = threading.Event()
        self.worker = threading.Thread(target=self._run, name='pip-listener', daemon=True)
        self.worker.start()

    def _forget_last(self):
        if self.last_turn:
            _, sid, _, _, _ = self.last_turn
            self.last_turn = None
            if sid: guide.reset_context(self.server, {'session':sid})

    def _clear(self, *, keep_context=False):
        # A normal end of speech closes capture, not the bounded action that
        # was just submitted. Cancellation and loss of the grant still revoke it.
        if not keep_context:
            self.revoked.set()
        if self.page is not None and not keep_context:
            self.server.voice.reset(self.grant)  # Stop only this grant's output, never erase page history.
        sid, self.sid = self.sid, None
        self._forget_last()
        if keep_context and self.grant:
            self.last_turn = (self.grant, sid, self.topic, self.admitted, self.clock() + self.window)
        elif sid:
            guide.reset_context(self.server, {'session':sid})
        self.phase = 'idle'
        self.grant = self.topic = self.pending = self.page = self.admitted = None
        self.viewer_until = self.until = self.echo_until = 0.
        self.vad.clear()
        self.cv.notify_all()

    def _expire(self):
        now = self.clock()
        if self.last_turn and now >= self.last_turn[-1]:
            self._forget_last()
        if not self.grant: return
        if now >= self.viewer_until:
            self._clear()
        elif self.phase == 'starting':
            if self.server.voice.busy():
                self.until = now + self.window
                if not self.playback_guarded: self.echo_until = now + .32
            elif now >= self.echo_until:
                self.phase = 'listening'
        elif self.phase == 'speaking' and not self.server.voice.busy():
            self._clear(keep_context=True)
        elif self.phase == 'listening' and now >= self.until:
            self._clear()

    def interacting(self):
        with self.cv:
            self._expire()
            return bool(self.grant or self.processing)

    def command(self, body, *, read_only=False):
        """Each explicit start grants one utterance. Ownership outlives capture, not vice versa."""
        op = body.get('op')
        if op not in ('status', 'prepare', 'start', 'renew', 'cancel', 'stop'): raise ValueError('未知语音操作')
        keys = {'op'} if op in ('status', 'prepare') else {'op','id'}
        chat = None
        if op == 'start':
            keys.add('language')
            if 'chat' in body:
                keys.add('chat')
                chat = page_context(body['chat'])
        if op == 'prepare' and 'previous' in body: keys.add('previous')
        if set(body) != keys or any(not ident(body[k]) for k in keys & {'id','previous'}):
            raise ValueError('无效的语音请求')
        if op == 'start' and body['language'] not in ('zh','en'): raise ValueError('无效的语言')
        with self.cv:
            self._expire()
            if self.closed or not self.online: return {'state':'offline'}
            if op == 'prepare':
                if self.grant or self.processing or self.server.voice.busy(): return {'state':'occupied'}
                if self.last_turn and self.last_turn[0] == body.get('previous'):
                    _, self.sid, self.topic, _, _ = self.last_turn
                    self.last_turn = None
                else: self._forget_last()
                self.grant = secrets.token_hex(16)
                self.read_only = read_only
                self.phase = 'reserved'
                self.viewer_until = self.clock() + VIEWER_TTL
                return {'state':'reserved', 'id':self.grant}
            owns = self.grant is not None and self.grant == body.get('id')
            if owns and (op == 'stop' or op == 'cancel' and self.phase in ('reserved','starting','listening')):
                self._clear()
            elif owns and op == 'start' and self.phase == 'reserved':
                self.read_only |= read_only  # Reclaiming manual control cannot upgrade an earlier mic grant.
                self.page, self.language = chat, body['language']
                if chat is None:
                    self.sid = self.sid or secrets.token_hex(16)
                elif self.sid:  # An older client used a private, transient voice session.
                    guide.reset_context(self.server, {'session':self.sid})
                    self.sid = self.topic = None
                self.phase = 'starting'
                self.revoked = threading.Event()
                self.until = self.clock() + self.window
                self.viewer_until = self.clock() + VIEWER_TTL
                self.server.voice.cue(self.server.voice.begin(self.grant if chat else self.sid), 'wake')
                self.on_event('awake')
                self._expire()
            elif owns and op == 'renew' and self.phase != 'reserved':
                self.viewer_until = self.clock() + VIEWER_TTL
            if not self.grant:
                if self.last_turn and self.last_turn[0] == body.get('id'):
                    if op == 'stop': self._forget_last()
                    elif op == 'renew':
                        turn = self.last_turn[3]
                        return {'state':'finished', **({'turn':turn} if turn else {})}
                return {'state':'occupied' if self.processing or self.server.voice.busy() else 'idle'}
            return {'state':self.phase if owns else 'occupied',
                    **({'turn':self.admitted} if owns and self.admitted else {})}

    def capture_ticket(self):
        with self.cv:
            self._expire()
            return self.grant if self.phase == 'listening' else None

    def _owns_turn(self, grant):
        # A consumed mic ticket cannot deliver audio, but its worker can still finish.
        self._expire()
        return self.grant == grant and self.phase == 'thinking'

    def linked(self):
        with self.cv:
            self._clear()
            self.online = not self.closed

    def disconnect(self):
        with self.cv:
            self.online = False
            self._clear()

    def feed(self, pcm, *, ticket=None, gap=False):
        with self.cv:
            if not ticket or self.capture_ticket() != ticket: return
            now = self.clock()
            if gap: self.vad.clear()
            if self.server.voice.busy():
                self.vad.clear()
                if not self.playback_guarded: self.echo_until = now + .32
                return
            if now < self.echo_until or self.processing:
                self.vad.clear()
                return
            for line in self.vad.feed(pcm):
                self.phase = 'thinking'  # close the physical capture gate before waking ASR
                self.pending = (ticket, line, None if self.read_only else self.server.app.spoken_permit(self.revoked))
                self.vad.clear()
                self.cv.notify_all()
                break

    def wait_input(self, timeout):
        with self.cv:
            return self.cv.wait_for(lambda: not self.pending and not self.processing, timeout)

    def _run(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.closed or self.pending is not None)
                if self.closed: return
                grant, clip, permit = self.pending
                self.pending = None
                if not self._owns_turn(grant): continue
                self.processing = True
                voice = self.server.voice
                page = self.page
                read_only = self.read_only
                ticket = voice.begin(grant if page else self.sid, thinking=not read_only)
            try:
                question = self.asr.transcribe(clip)
                with self.cv:
                    if not self._owns_turn(grant) or not meaningful(question): continue
                    if page:
                        body = {**page, 'resumable': True}
                    else:
                        cur = self.server.app.snapshot().get('current') or {}
                        body = {'session':self.sid, 'topic':self.topic, 'turn':secrets.token_hex(16),
                                'round':cur.get('id'), 'windows':len(cur.get('frames') or [])}
                    body.update(text=question, language=self.language)
                    self.on_event('heard', text=question)
                def admitted(kind, **fields):
                    # guide.chat already published the frame to its resumable turn. Only
                    # announce the handle after begin(); a UI follower must never submit ASR again.
                    if kind == 'status' and fields.get('state') == 'thinking':
                        with self.cv:
                            if self.grant == grant: self.admitted = body['turn']

                _, answer = guide.chat(self.server, body, emit=admitted if page else None,
                                       transient=page is None, voice_ticket=ticket, spoken=permit,
                                       **({"restrict_body":True} if read_only else {}))
                with self.cv:
                    if not self._owns_turn(grant): continue
                    self.topic = answer.get('topic', self.topic)
                    self.until = self.clock() + self.window
                    self.on_event('reply', text=answer['text'], topic=self.topic, open=answer.get('open'))
                    ticket = None  # Narrator owns the indicator until playback starts.
            except (ContextBusy, ContextStale): pass
            except Exception as exc:
                LOG.warning('语音回合中断：%s', type(exc).__name__)
                self.on_event('error', code=type(exc).__name__)
            finally:
                if ticket is not None: voice.finish_thinking(ticket)
                with self.cv:
                    self.processing = False
                    if self.grant == grant:
                        self.phase = 'speaking'
                        self._expire()
                    self.cv.notify_all()

    def close(self):
        with self.cv:
            self.closed = True
            self.disconnect()
        self.asr.close()
        self.worker.join(timeout=100)


class LocalMicrophone:
    """Even in development the audio device is unopened until the visitor taps."""
    def __init__(self, root, cfg, dialogue):
        self.dialogue = dialogue
        self.cmd = [str(cfg['asr_python']), '-B', str(root/'scripts/voice/microphone.py')]
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._read, daemon=True, name='pip-local-mic')
        self.thread.start()

    def _read(self):
        self.dialogue.linked()
        env = {**{k:v for k,v in os.environ.items() if k in ('HOME','PATH','TMPDIR','LANG','LC_ALL')}, **offline_env()}
        try:
            while not self.stop.is_set():
                ticket = self.dialogue.capture_ticket()
                if not ticket:
                    self.stop.wait(.08)
                    continue
                with subprocess.Popen(self.cmd, stdout=subprocess.PIPE, bufsize=0, env=env) as proc:
                    try:
                        while not self.stop.is_set() and self.dialogue.capture_ticket() == ticket:
                            if not select.select([proc.stdout], [], [], .08)[0]: continue
                            pcm = os.read(proc.stdout.fileno(), 2560)
                            if not pcm: return
                            self.dialogue.feed(pcm, ticket=ticket)
                    finally:
                        proc.terminate()
        finally: self.dialogue.disconnect()

    def close(self):
        self.stop.set()
        self.thread.join()
