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


def fresh_sensor(node, stamp):
    ns=stamp.sec*10**9+stamp.nanosec
    return ns>0 and 0<=node.get_clock().now().nanoseconds-ns<550000000


class HeadTouch:
    """A local touch must work even without an audio device or paired host."""
    def __init__(self,node,events,qos,on_touch):
        from aimdk_msgs.msg import TouchState
        self.node=node
        def touched(msg):
            if fresh_sensor(node,msg.header.stamp) and events.touch(msg.event_type):
                on_touch()
        self.reader=node.create_subscription(TouchState,'/aima/hal/sensor/touch_head',touched,qos)

    def close(self):self.node.destroy_subscription(self.reader)


class AimAudio:
    def __init__(self,node,board,sensor_qos):
        from aimdk_msgs.msg import AudioCapture, AudioPlayback, FocusResponse, CommonState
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
        self.mic=self.ticket=None
        self.capture_type,self.qos=AudioCapture,sensor_qos
        with board.lock:board.out=self.output;board.capture_ready=True

    def sync_capture(self):
        # Only the ROS executor creates/destroys readers. A queued DDS callback
        # is also checked against its original grant, never the next visitor's.
        ticket=self.board.current_capture()
        if ticket==self.ticket:return
        if self.mic is not None:
            self.node.destroy_subscription(self.mic);self.mic=None
        self.ticket=ticket
        if not ticket:return
        since=self.node.get_clock().now().nanoseconds
        def microphone(msg):
            with self.board.lock:
                if ticket!=self.board.current_capture():return
                t=msg.stamps
                if t.sec*10**9+t.nanosec<since or not fresh_sensor(self.node,t):return
                try:self.board.input(capture_pcm(msg),ticket=ticket)
                except (ValueError,TypeError):pass
        self.mic=self.node.create_subscription(self.capture_type,'/aima/hal/audio/capture',microphone,self.qos)

    def close(self):
        with self.board.lock:
            with self.output.lock:
                self.output.stop()
                self.output.dead=True
            self.board.out=None;self.board.capture_ready=False
            self.board.current_capture()
        if self.mic is not None:self.node.destroy_subscription(self.mic)
        self.node.destroy_subscription(self.focus);self.node.destroy_publisher(self.pub)
        self.node.destroy_client(self.get);self.node.destroy_client(self.drop)
