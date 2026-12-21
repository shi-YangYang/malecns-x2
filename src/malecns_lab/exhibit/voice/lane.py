"""One paired, live microphone lease. Negotiated native speech carries text, never motor commands."""
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
import secrets
import threading
import time

from ..pc2_wire import ident, receive, send
from .input import read_wav

HOP=2560                       # 80 ms PCM16 / 16 kHz / mono
TEXT_LIMIT=960                  # Also fits in an 8 KiB JSON frame with escapes.
CAPTURE_TTL=.75                # Active visitor consent, independently timed on PC2.
MAX_IN=6*HOP
STATES=('idle','waiting','ready','denied')


@dataclass
class SpeechFence:
    """A single unqueued native utterance may end its *own* estimate on a HAL edge."""
    origin: float
    eligible: bool
    wake: bool
    confirmed: bool = False
    play_start: float | None = None
    play_end: float | None = None
    expressive: bool = False
    visual_until: float = 0.


def send_block(sock,head,data,due):
    send(sock,{**head,'bytes':len(data)},due)
    if data:
        left=due-time.monotonic()
        if left<=0:raise TimeoutError()
        sock.settimeout(left);sock.sendall(data)


def read_block(sock,due,limit):
    head=receive(sock,due);n=head.get('bytes')
    if type(n) is not int or not 0<=n<=limit or n%2:raise ValueError('invalid PCM length')
    arr=bytearray()
    while len(arr)<n:
        left=due-time.monotonic()
        if left<=0:raise TimeoutError()
        sock.settimeout(left);part=sock.recv(n-len(arr))
        if not part:raise EOFError()
        arr.extend(part)
    return head,bytes(arr)


class BoardAudio:
    def __init__(self,clock=time.monotonic):
        self.lock=threading.RLock();self.clock=clock;self.active=False;self.out=None
        self.capture=deque();self.total=0;self.gap=False;self.latched=False
        self.touch_at=-1e10
        self.touch_pending=False
        self.capture_ready=False; self.grant=self.expired_grant=self.listen_face=None; self.capture_until=0.
        self.mic_muted_until=self.speech_until=0.
        self.speech=None
        self.players={}
        self.thought=None;self.thought_seen=self.thought_due=self.face_until=0.
        self.muted_thought=None
        self.thought_beat=self.speaking_beat=0
        self.next_speaking_face=0.
        self.reply_face_ok=False

    @contextmanager
    def lease(self):
        with self.lock:
            owns=not self.active
            if owns:
                self.touch_pending=False  # Never replay an old touch on reconnect.
                self.active=True; self.capture.clear();self.total=0;self.gap=False
                self.grant=self.expired_grant=self.listen_face=None
                self.thought=self.muted_thought=None
        try:yield owns
        finally:
            if owns:
                with self.lock:
                    self.active=False;self._set_grant(None)
                    self.thought=None
                    if self.speech: self.speech.eligible=False
                    if self.out:self.out.stop()

    def playback_state(self, source, state):
        # HAL reports the active player, not necessarily the TTS request domain.
        with self.lock:
            now=self.clock(); fence=self.speech
            if state==1:
                if fence and fence.eligible:
                    if (source=='tts' and fence.play_start is None and not self.players.get(source,0)>now
                            and 0 <= now-fence.origin <= 1.5):
                        fence.play_start=now
                    else:
                        fence.eligible=False   # queued, repeated or overlapping player
                self.players[source]=now+600
                self.capture.clear();self.total=0;self.gap=True
            elif state in (0,2):
                if self.players.pop(source,None) is not None:
                    self.mic_muted_until=max(self.mic_muted_until,now+.32)
                    if fence and fence.eligible and source=='tts' and fence.play_start is not None:
                        fence.play_end=now
                        self._finish_observed(fence)

    def _muted(self, now):
        return now<max(self.mic_muted_until,self.speech_until) or any(t>now for t in self.players.values())

    def begin_speech(self, seconds, *, wake, expressive=False):
        with self.lock:
            now=self.clock()
            fence=SpeechFence(max(self.speech_until,now),not self._muted(now),wake)
            fence.expressive=expressive
            self.speech=fence
            self.speech_until=fence.origin+seconds
            self.capture.clear(); self.total=0; self.gap=True
            return fence

    def confirm_speech(self, fence, seconds, matched):
        with self.lock:
            if self.speech is not fence: return
            self.speech_until=max(fence.origin,self.clock())+seconds
            fence.confirmed=matched
            fence.visual_until=self.clock()+min(seconds,30.)
            self._finish_observed(fence)

    def _finish_observed(self, fence):
        if not (fence.eligible and fence.confirmed and fence.play_end is not None): return
        # Ignore very short transitions (e.g. player startup). The fixed greeting
        # lasts about two seconds on X2; an unrelated blip isn't its playback.
        if fence.play_end-fence.play_start < (1.05 if fence.wake else .30): return
        self.speech_until=fence.play_end
        self.speech=None  # The HAL tail and any other playing sources still mute the mic.

    def _set_grant(self, grant):
        self.grant = self.listen_face = grant
        self.capture.clear(); self.total=0; self.gap=True

    def current_capture(self):
        with self.lock:
            if self.grant and (not self.capture_ready or self.clock() >= self.capture_until):
                self.expired_grant=self.grant
                self._set_grant(None)
            return self.grant if self.active else None

    def authorize(self, grant):
        with self.lock:
            self.current_capture()
            if not self.active or not self.capture_ready or grant==self.expired_grant: grant=None
            if grant!=self.grant: self._set_grant(grant)
            if grant: self.capture_until=self.clock()+CAPTURE_TTL
            return self.grant

    def input(self,pcm,*,ticket=None):
        with self.lock:
            if not ticket or ticket!=self.current_capture():return
            now=self.clock()
            if not pcm or self._muted(now):return
            self.capture.append((now,pcm));self.total+=len(pcm)
            while self.total>MAX_IN:
                _,old=self.capture.popleft();self.total-=len(old);self.gap=True

    def touch(self,kind):
        # A touch edge is local to X2, independent of visitor microphone consent.
        with self.lock:
            if kind in (0,1):self.latched=False;return False
            if kind not in (2,3,4,5,6):return False
            t=self.clock()
            edge=(not self.latched or kind in (4,5,6)) and t-self.touch_at>=1.25
            self.latched=True
            if edge:
                self.touch_at=t
                self.touch_pending=self.active
                self.suppress_thinking(2.6)
            return edge

    def take_listen_face(self):
        with self.lock:
            self.current_capture()
            face,self.listen_face=self.listen_face,None
            return bool(face and self.clock()>=self.face_until)

    def suppress_thinking(self, duration):
        with self.lock:
            self.face_until=max(self.face_until,self.clock()+duration)
            self.muted_thought=self.thought
            if self.speech:self.speech.expressive=False

    def show_speaking_if_due(self, submit):
        with self.lock:
            f,now=self.speech,self.clock()
            if not (self.active and self.reply_face_ok and now-self.thought_seen<=.55 and f and f.expressive and f.eligible
                    and f.play_start is not None and f.play_end is None and now<f.visual_until
                    and self.players.get("tts",0)>now and now>=max(self.face_until,self.next_speaking_face)):
                return False
            face=("curious","wink","joy")[self.speaking_beat%3]
            self.speaking_beat+=1
            self.next_speaking_face=now+3.
            submit(face)
            return True

    def show_thinking_if_due(self, submit):
        # Called by the ROS executor. Submission is async; never wait here for a service ACK.
        with self.lock:
            now=self.clock()
            if (not self.active or self._muted(now) or self.current_capture() or self.thought is None or self.thought==self.muted_thought or
                now-self.thought_seen>.55 or now<max(self.thought_due,self.face_until)):
                return
            self.thought_due=now+1.5  # Exactly one short, silent film. No persistent robot-side loop.
            self.thought_beat+=1
            submit("focus" if self.thought_beat%3==0 else "thinking")

    def step(self,token,data,thinking=None,*,reply_face=False):
        with self.lock:
            if not self.active:raise ValueError('inactive audio lease')
            now=self.clock()
            grant=self.current_capture()
            self.reply_face_ok = reply_face is True
            if token is not None:thinking=None
            if thinking!=self.thought:
                self.thought=thinking;self.thought_due=now+.30;self.thought_beat=0
            self.thought_seen=now
            while self.capture and now-self.capture[0][0]>.55:
                self.total-=len(self.capture.popleft()[1]);self.gap=True
            audio=b''.join(p for _,p in self.capture)
            self.capture.clear();self.total=0
            gap,self.gap=self.gap,False
            state=self.out.step(token,data) if self.out else ('denied' if token else 'idle')
            reply = {'state':state,'capture':grant,'ready':self.capture_ready,'gap':gap,'speaking':self._muted(now)}
            if self.touch_pending:
                reply['head_touch'] = True
                self.touch_pending = False
            return reply, audio if grant else b''


def serve_audio(sock,board,stop,*,speak=None,set_language=None):
    # Caller has already verified the exhibit's TLS peer or private local socket.
    if board is None:
        send(sock,{'audio':False},time.monotonic()+1);return
    with board.lease() as owned:
        send(sock,{'audio':owned,'gate':1,'native_tts':speak is not None},time.monotonic()+1)
        if not owned:return
        seq=0
        while not stop.is_set():
            due=time.monotonic()+1
            msg,buf=read_block(sock,due,HOP)
            token=msg.get('id');thinking=msg.get('thinking')
            if (type(msg.get('seq')) is not int or msg['seq']!=seq or
                (thinking is not None and (type(thinking) is not int or not 0<thinking<2**63)) or
                (token is not None and not ident(token)) or (buf and not token)):
                raise ValueError('invalid audio round')
            grant=msg.get('capture')
            if 'capture' not in msg or (grant is not None and not ident(grant)):
                raise ValueError('missing or invalid capture grant')
            if "language" in msg:
                if msg["language"] not in ("en","zh"): raise ValueError("unsupported speech language")
                if set_language: set_language(msg["language"])
            board.authorize(grant)
            text=msg.get('tts')
            if text is not None:
                if (speak is None or token or buf or not isinstance(text,str) or
                    not 0<len(text)<=TEXT_LIMIT or not text.strip()):
                    raise ValueError('invalid native speech request')
                accepted=speak(text)
            reply,mic=board.step(token,buf,thinking if text is None else None,reply_face=msg.get("reply_face_ok") is True)
            if text is not None:reply['accepted']=accepted is True
            send_block(sock,dict(seq=seq,**reply),mic,due);seq+=1


class PlaybackHandle:
    def __init__(self,pcm):
        self.data=pcm;self.offset=0;self.id=secrets.token_hex(16)
        self.done=threading.Event();self.drain=None;self.started=time.monotonic()
    def wait(self):self.done.wait()
    def terminate(self):self.done.set()


class Speaker:
    """Pending audio is owned by this live link, never carried across reconnect."""
    def __init__(self):
        self.lock=threading.RLock();self.live=False;self.handle=None
    def connected(self,yes):
        with self.lock:
            self.live=yes
            if self.handle:self.handle.terminate();self.handle=None
    def play(self,path):
        audio=read_wav(path)
        if not audio:raise OSError('empty audio')
        h=PlaybackHandle(audio)
        with self.lock:
            if not self.live:raise OSError('robot audio is offline')
            if self.handle:self.handle.terminate()
            self.handle=h
            return h
    def next(self,last_id,last_state):
        with self.lock:
            h=self.handle
            if h and (h.done.is_set() or (h.id==last_id and last_state=='denied')
                    or (last_state!='ready' and time.monotonic()-h.started>1.6 and not h.offset)):
                h.terminate();self.handle=h=None
            if not h:return None,b''
            if last_id!=h.id or last_state!='ready':return h.id,b''
            if h.offset<len(h.data):
                b=h.data[h.offset:h.offset+HOP];h.offset+=len(b);return h.id,b
            if h.drain is None:h.drain=time.monotonic()+.14
            if time.monotonic()<h.drain:return h.id,b''
            h.terminate();self.handle=None
            return None,b''


def host_stream(sock,speaker,dialog,stop,valid=lambda:True,*,thinking_ticket=lambda:None,native=False,language=None,face_ok=lambda:False,on_head_touch=None):
    # A second TCP connection is used for audio; camera and motion are independent.
    from ..media import VERSION
    send(sock,{'protocol':VERSION,'op':'audio_gated',**({'native_tts':True} if native else {})},time.monotonic()+1)
    hello=receive(sock,time.monotonic()+1)
    if hello.get('gate')!=1 or hello.get('audio') is not True or (native and hello.get('native_tts') is not True):
        raise OSError('compatible audio lane not enabled')
    available=False
    speaker.connected(True)
    last_id,state=None,'idle';seq=0;sent_language=None
    try:
        while not stop.is_set() and valid():
            start=time.monotonic();due=start+.85
            token,pcm=(None,b'') if native else speaker.next(last_id,state)
            grant=dialog.capture_ticket()
            head={'seq':seq,'id':token,'capture':grant}
            if language:
                selected=language()
                if selected!=sent_language:
                    head['language']=sent_language=selected
            if native:
                text=speaker.take_text()
                if text is not None:head['tts']=text
            thought=thinking_ticket()
            quiet = face_ok() if (thought is not None or native and (text is not None or speaker.busy())) else False
            if native and quiet:head['reply_face_ok']=True
            if not token and thought is not None and (not native or quiet):head['thinking']=thought
            send_block(sock,head,pcm,due)
            reply,mic=read_block(sock,due,MAX_IN)
            if (type(reply.get('seq')) is not int or reply['seq']!=seq or reply.get('state') not in STATES or
                type(reply.get('ready')) is not bool or type(reply.get('gap')) is not bool or
                'capture' not in reply or reply['capture'] not in (None,grant) or (mic and not reply['capture'])):
                raise ValueError('invalid audio response')
            if native:
                if type(reply.get('speaking')) is not bool:raise ValueError('missing speech status')
                speaker.receipt(reply.get('accepted'),reply['speaking'])
            # Optional feedback from newer receivers; never authorizes capture.
            if on_head_touch and reply.get('head_touch') is True:
                on_head_touch()
            last_id,state=token,reply['state'];seq+=1
            if reply['ready']!=available:
                available=reply['ready']
                if available:dialog.linked()
                else:dialog.disconnect()
            if grant and reply['capture']!=grant:
                dialog.command({'op':'stop','id':grant})  # PC2 expired it; no automatic restart.
            elif grant:
                dialog.feed(mic,gap=reply['gap'],ticket=grant)
            stop.wait(max(0,.08-(time.monotonic()-start)))
    finally:
        speaker.connected(False);dialog.disconnect()
