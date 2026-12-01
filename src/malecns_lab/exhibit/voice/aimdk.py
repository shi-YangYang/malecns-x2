"""Audio-only AimDK adapter. Each utterance needs its own positive focus grant."""
import threading

from .input import capture_pcm


class FocusOutput:
    def __init__(self,request,release,publish):
        self.request,self.release,self.publish=request,release,publish
        self.lock=threading.RLock();self.token=None;self.name=None;self.state='idle';self.dead=False

    def changed(self,name,granted):
        with self.lock:
            if name==self.name and not granted:self.state='denied' # do not auto-regain priority

    def _result(self,name,granted):
        with self.lock:
            if self.dead:return
            if self.name!=name or self.state!='waiting':
                if granted:self.release(name)
                return
            self.state='ready' if granted else 'denied'

    def stop(self):
        with self.lock:
            name=self.name
            self.name=self.token=None;self.state='idle'
            if name:self.release(name)

    def step(self,token,pcm):
        with self.lock:
            if self.dead:return 'denied'
            if self.token!=token:
                self.stop()
                if token:
                    self.name='malecns_voice_'+token;self.token=token;self.state='waiting'
                    self.request(self.name,self._result)
            if token and pcm and self.state=='ready':self.publish(self.name,token,pcm)
            return self.state


class AimAudio:
    def __init__(self,node,board,sensor_qos):
        from aimdk_msgs.msg import AudioCapture, AudioPlayback, TouchState, FocusResponse, CommonState
        from aimdk_msgs.srv import RequestAudioFocus, AbandonAudioFocus
        self.node,self.board=node,board
        self.get=node.create_client(RequestAudioFocus,'/aimdk_5Fmsgs/srv/RequestAudioFocus')
        self.drop=node.create_client(AbandonAudioFocus,'/aimdk_5Fmsgs/srv/AbandonAudioFocus')
        self.pub=node.create_publisher(AudioPlayback,'/aima/hal/audio/playback',10)
        def release(name):
            if self.drop.service_is_ready():
                req=AbandonAudioFocus.Request();req.focus_requester.pkg_name=name
                self.drop.call_async(req)
        def request(name,done):
            if not self.get.service_is_ready():
                done(name,False);return
            req=RequestAudioFocus.Request();req.focus_requester.pkg_name=name;req.focus_requester.priority=6
            fut=self.get.call_async(req)
            def ack(f):
                try:
                    r=f.result()
                    ok=(r is not None and r.reponse.status.value==CommonState.SUCCESS
                        and r.focus_response.focus_gain and r.focus_response.pkg_name in ('',name))
                except Exception:ok=False
                done(name,ok)
            fut.add_done_callback(ack)
        def publish(name,token,pcm):
            msg=AudioPlayback();msg.pkg_name=name;msg.token_id=token
            msg.stamps=node.get_clock().now().to_msg()
            msg.info.channels=1;msg.info.sample_rate=16000;msg.info.size=len(pcm)
            msg.info.sample_format='S16LE';msg.info.coding_format='pcm'
            msg.data.data=bytes(pcm);self.pub.publish(msg)
        self.output=FocusOutput(request,release,publish)
        self.focus=node.create_subscription(FocusResponse,'/aima/hal/audio/focus_response',
            lambda m:self.output.changed(m.pkg_name,m.focus_gain),10)
        def fresh(t):
            stamp=t.sec*10**9+t.nanosec
            return stamp>0 and 0<=node.get_clock().now().nanoseconds-stamp<550000000
        def microphone(msg):
            if not board.active or not fresh(msg.stamps):return
            try:board.input(capture_pcm(msg))
            except (ValueError,TypeError):pass
        self.mic=node.create_subscription(AudioCapture,'/aima/hal/audio/capture',microphone,sensor_qos)
        self.touch=node.create_subscription(TouchState,'/aima/hal/sensor/touch_head',
            lambda m:board.touch(m.event_type) if board.active and fresh(m.header.stamp) else None,10)
        with board.lock:board.out=self.output

    def close(self):
        with self.board.lock:
            with self.output.lock:
                self.output.stop()
                self.output.dead=True
            self.board.out=None
        self.node.destroy_subscription(self.mic);self.node.destroy_subscription(self.touch)
        self.node.destroy_subscription(self.focus);self.node.destroy_publisher(self.pub)
        self.node.destroy_client(self.get);self.node.destroy_client(self.drop)
