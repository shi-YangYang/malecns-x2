"""One ephemeral, hands-free conversation. Recording, ASR, the agent and the speaker have separate lifetimes."""
import logging
import os
import secrets
import subprocess
import threading
import time

from malecns_lab.exhibit.speech_engine import offline_env
from malecns_lab.exhibit.voice.input import Segmenter, meaningful, peel_wake
from .api.routes import guide
from .chat_context import ContextBusy, ContextStale

LOG=logging.getLogger(__name__)


class Dialogue:
    def __init__(self, server, recognizer, *, clock=time.monotonic, on_event=None, window=32):
        self.server,self.asr,self.clock,self.window=server,recognizer,clock,window
        self.on_event=on_event or (lambda kind, **data: None)
        self.cv=threading.Condition()
        self.vad=Segmenter()
        self.epoch=0; self.sid=None; self.topic=None; self.until=0.; self.echo_until=0.
        self.pending=None; self.processing=False; self.closed=False
        self.last_touch=-1e10
        self.worker=threading.Thread(target=self._run,name='pip-listener',daemon=True)
        self.worker.start()

    def _retire(self):
        sid,self.sid=self.sid,None
        self.topic=None; self.until=0.
        if sid: guide.reset_context(self.server,{'session':sid})

    def disconnect(self):
        with self.cv:
            self.epoch+=1; self.pending=None; self.vad.clear()
            self._retire()
            # Also revoke delayed typed replies and face cues belonging to the old link.
            self.server.voice.begin()
            self.echo_until=0.; self.last_touch=-1e10
            self.cv.notify_all()

    def linked(self):
        # Speech synthesized while offline must not play on a newly attached speaker.
        self.disconnect()

    def touch(self):
        with self.cv:
            now=self.clock()
            if self.closed or now-self.last_touch<1.25: return
            self.last_touch=now
            self.vad.clear()
            v=self.server.voice
            v.cue(v.begin(), 'head_touch')

    def feed(self,pcm,*,gap=False):
        with self.cv:
            if self.closed:return
            now=self.clock()
            if gap: self.vad.clear()
            if self.server.voice.busy():
                # A speaker and a microphone share the same space. Never submit Pip's own answer.
                self.vad.clear(); self.echo_until=now+.32
                if self.sid: self.until=now+self.window
                return
            if now<self.echo_until or self.processing:
                self.vad.clear(); return
            if self.sid and now>=self.until: self._retire()
            for line in self.vad.feed(pcm):
                if self.pending is None:
                    self.pending=(self.epoch,line,now)
                    self.cv.notify_all()

    def wait_input(self,timeout):
        with self.cv:
            return self.cv.wait_for(lambda: not self.pending and not self.processing,timeout)

    def _run(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.closed or self.pending is not None)
                if self.closed:return
                epoch,clip,heard=self.pending; self.pending=None; self.processing=True
                # Before wake verification this may just be another visitor talking nearby.
                voice=self.server.voice
                ticket=voice.begin(self.sid,thinking=True) if self.sid and heard<self.until else None
            try:
                text=self.asr.transcribe(clip)
                if meaningful(text) and self._turn(epoch,text,heard,ticket):
                    ticket=None  # The reply / first TTS playback now owns the indicator.
            except (ContextBusy, ContextStale): pass
            except Exception as exc:
                # Don't log visitor audio, transcripts, replies, or provider credentials.
                LOG.warning('语音回合中断：%s',type(exc).__name__)
                self.on_event('error',code=type(exc).__name__)
            finally:
                if ticket is not None:voice.finish_thinking(ticket)
                with self.cv:
                    self.processing=False
                    self.cv.notify_all()

    def _turn(self,epoch,text,heard,ticket=None):
        wake,question=peel_wake(text)
        with self.cv:
            if self.closed or epoch!=self.epoch:return
            if self.sid and heard>=self.until:self._retire()
            if not self.sid and not wake:return
            if wake and self.sid:
                self._retire()
                ticket=None
            if not self.sid:self.sid=secrets.token_hex(16)
            sid=self.sid
            self.until=self.clock()+self.window
            if wake:
                self.on_event('awake')
                if not meaningful(question):
                    v=self.server.voice
                    v.cue(v.begin(sid),'wake')
                    return
            if not meaningful(question):return
            body={'text':question,'session':sid,'topic':self.topic,'turn':secrets.token_hex(16)}
            state=self.server.app.snapshot()
            cur=state.get('current') or {}
            body.update({'round':cur.get('id'),'windows':len(cur.get('frames') or [])})
            self.on_event('heard',text=question)
            if ticket is None:ticket=self.server.voice.begin(sid,thinking=True)
        # Same server-side prompt, memory, tool guards and real-motion confirmation as typing.
        # ContextStore tombstones the SID on disconnect, even if this thread has not called begin yet.
        try:
            _,answer=guide.chat(self.server,body,transient=True,voice_ticket=ticket)
        except BaseException:
            self.server.voice.finish_thinking(ticket)
            raise
        with self.cv:
            if self.closed or epoch!=self.epoch or self.sid!=sid:return
            self.topic=answer.get('topic',self.topic)
            self.until=self.clock()+self.window
            self.on_event('reply',text=answer['text'],topic=self.topic,open=answer.get('open'))
            return True

    def close(self):
        with self.cv:
            self.closed=True; self.disconnect()
        self.asr.close()
        self.worker.join(timeout=100)


class LocalMicrophone:
    """Only launched by explicit opt-in. The recorder sends PCM on a private pipe."""
    def __init__(self,root,cfg,dialogue):
        self.dialogue=dialogue
        self.proc=subprocess.Popen([str(cfg['asr_python']),'-B',str(root/'scripts/voice/microphone.py')],
                                   stdout=subprocess.PIPE,
                                   env={**{k:v for k,v in os.environ.items() if k in
                                          ('HOME','PATH','TMPDIR','LANG','LC_ALL')}, **offline_env()})
        self.thread=threading.Thread(target=self._read,daemon=True,name='pip-local-mic')
        self.thread.start()

    def _read(self):
        try:
            while True:
                pcm=self.proc.stdout.read(2560)
                if len(pcm)!=2560:return
                self.dialogue.feed(pcm)
        except (OSError,ValueError):pass
        finally:self.dialogue.disconnect()

    def close(self):
        self.proc.terminate();self.proc.wait();self.thread.join();self.proc.stdout.close()
