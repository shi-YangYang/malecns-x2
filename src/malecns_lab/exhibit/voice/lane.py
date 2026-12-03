"""One paired, live, bounded duplex audio stream. No utterance/file/motor protocol on this lane."""
from collections import deque
from contextlib import contextmanager
import secrets
import threading
import time

from ..pc2_wire import ident, receive, send
from .input import read_wav

HOP=2560                       # 80 ms PCM16 / 16 kHz / mono
MAX_IN=6*HOP
STATES=('idle','waiting','ready','denied')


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
        self.capture=deque();self.total=0;self.gap=False;self.tapped=False;self.latched=False
        self.touch_at=-1e10
        self.thought=None;self.thought_seen=self.thought_due=self.face_until=0.
        self.muted_thought=None

    @contextmanager
    def lease(self):
        with self.lock:
            owns=not self.active
            if owns:
                self.active=True; self.capture.clear();self.total=0;self.gap=False
                self.tapped=self.latched=False;self.touch_at=-1e10
                self.thought=self.muted_thought=None
        try:yield owns
        finally:
            if owns:
                with self.lock:
                    self.active=False;self.capture.clear();self.total=0;self.tapped=False
                    self.thought=None
                    if self.out:self.out.stop()

    def input(self,pcm):
        with self.lock:
            if not self.active:return
            now=self.clock()
            if not pcm:return
            self.capture.append((now,pcm));self.total+=len(pcm)
            while self.total>MAX_IN:
                _,old=self.capture.popleft();self.total-=len(old);self.gap=True

    def touch(self,kind):
        with self.lock:
            if not self.active:return
            if kind in (0,1):self.latched=False;return
            if kind not in (2,3,4,5,6):return
            t=self.clock()
            if (not self.latched or kind in (4,5,6)) and t-self.touch_at>=1.25:
                self.tapped=True;self.touch_at=t
                self.suppress_thinking(2.6)
            self.latched=True

    def suppress_thinking(self, duration):
        with self.lock:
            self.face_until=self.clock()+duration
            self.muted_thought=self.thought

    def show_thinking_if_due(self, submit):
        # Called by the ROS executor. Submission is async; never wait here for a service ACK.
        with self.lock:
            now=self.clock()
            if (not self.active or self.thought is None or self.thought==self.muted_thought or
                now-self.thought_seen>.55 or now<max(self.thought_due,self.face_until)):
                return
            self.thought_due=now+1.5  # Exactly one short, silent film. No persistent robot-side loop.
            submit()

    def step(self,token,data,thinking=None):
        with self.lock:
            if not self.active:raise ValueError('inactive audio lease')
            now=self.clock()
            if token is not None:thinking=None
            if thinking!=self.thought:
                self.thought=thinking;self.thought_due=now+.30
            self.thought_seen=now
            while self.capture and now-self.capture[0][0]>.55:
                self.total-=len(self.capture.popleft()[1]);self.gap=True
            audio=b''.join(p for _,p in self.capture)
            self.capture.clear();self.total=0
            gap,touch=self.gap,self.tapped and now-self.touch_at<.55
            self.gap=self.tapped=False
            state=self.out.step(token,data) if self.out else ('denied' if token else 'idle')
            return {'state':state,'touch':touch,'gap':gap},audio


def serve_audio(sock,board,stop):
    # Caller has already verified the exhibit's TLS peer or private local socket.
    if board is None:
        send(sock,{'audio':False},time.monotonic()+1);return
    with board.lease() as owned:
        send(sock,{'audio':owned},time.monotonic()+1)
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
            reply,mic=board.step(token,buf,thinking)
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


def host_stream(sock,speaker,dialog,stop,valid=lambda:True,*,thinking_ticket=lambda:None):
    # A second TCP connection is used for audio; camera and motion are independent.
    from ..media import VERSION
    send(sock,{'protocol':VERSION,'op':'audio'},time.monotonic()+1)
    if receive(sock,time.monotonic()+1).get('audio') is not True:raise OSError('audio lane not enabled')
    dialog.linked()
    speaker.connected(True)
    last_id,state=None,'idle';seq=0
    try:
        while not stop.is_set() and valid():
            start=time.monotonic();due=start+.85
            token,pcm=speaker.next(last_id,state)
            head={'seq':seq,'id':token}
            thought=thinking_ticket()
            if not token and thought is not None:head['thinking']=thought
            send_block(sock,head,pcm,due)
            reply,mic=read_block(sock,due,MAX_IN)
            if (type(reply.get('seq')) is not int or reply['seq']!=seq or reply.get('state') not in STATES or
                type(reply.get('touch')) is not bool or type(reply.get('gap')) is not bool):
                raise ValueError('invalid audio response')
            last_id,state=token,reply['state'];seq+=1
            if reply['touch']:dialog.touch()
            dialog.feed(mic,gap=reply['gap'])
            stop.wait(max(0,.08-(time.monotonic()-start)))
    finally:
        speaker.connected(False);dialog.disconnect()
