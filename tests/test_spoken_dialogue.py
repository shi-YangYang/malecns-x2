"""Speech-only regression tests; no sockets (including loopback), accounts, audio devices or DDS."""
import concurrent.futures
import os
from pathlib import Path
import select
import tempfile
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from malecns_backend.api.routes import media
from malecns_backend.chat_context import ContextStore
from malecns_backend.spoken_dialogue import Dialogue
from malecns_lab.exhibit.media import serve_media
from malecns_lab.exhibit.voice.aimdk import FocusOutput
from malecns_lab.exhibit.voice.input import capture_pcm, mono16, pcm, peel_wake, Segmenter, write_wav
from malecns_lab.exhibit.voice.lane import BoardAudio, HOP, Speaker, host_stream


class InputTests(unittest.TestCase):
    def test_only_front_wake_arms_a_window(self):
        for t in ('灵犀灵犀','说一句你好点点','你好','点点','一点点','前进'):
            self.assertFalse(peel_wake(t)[0],t)
        self.assertEqual(peel_wake('你好，點點！为什么会发光？'),(True,'为什么会发光？'))

    def test_reference_channels_are_never_sent_to_asr_and_unbounded_noise_is_dropped(self):
        msg=NS(mic_channels=2,ref_channels=1,info=NS(channels=3,sample_format='S16_LE',coding_format='pcm',sample_rate=48000),
               data=NS(data=pcm([0,1500,9000]*2400)))
        self.assertEqual(capture_pcm(msg),bytes(1600))
        msg.info.sample_format='float'; self.assertRaises(ValueError,capture_pcm,msg)
        seg=Segmenter()
        self.assertEqual(seg.feed(bytes(4096)),[])
        for _ in range(260):self.assertEqual(seg.feed(pcm([3000]*1280)),[])
        self.assertEqual(seg.feed(bytes(24000)),[])
        self.assertEqual(len(seg.feed(pcm([3000]*5000)+bytes(24000))),1)


class SpeechRoutes(unittest.TestCase):
    def setUp(self):
        self.t=100.; self.v=Mock();self.v.busy.return_value=False
        self.r=Mock();self.server=NS(voice=self.v,app=NS(mode='real',snapshot=lambda:{'seq':23,'catalog':[],'current':None,'session':'robot'}),
                                      agent=Mock(),chat_contexts=ContextStore())
        self.d=Dialogue(self.server,self.r,clock=lambda:self.t)
        self.addCleanup(self.d.close)

    def turn(self,s):
        self.r.transcribe.return_value=s
        self.d.feed(pcm([3000]*5000)+bytes(24000))
        self.assertTrue(self.d.wait_input(3))

    def test_followups_share_memory_timeout_discards_and_own_loudspeaker_is_ignored(self):
        self.server.agent.reply.side_effect=lambda body,state,**kw:{'lang':'zh','text':'我记得这个名字。'}
        self.turn('灵犀灵犀');self.server.agent.reply.assert_not_called()
        self.turn('你好点点，刚开的小花像什么');self.turn('那另一朵呢')
        first,second=self.server.agent.reply.call_args_list
        self.assertEqual(first.args[0]['session'],second.args[0]['session'])
        self.assertIn('刚开的小花像什么',str(second.kwargs['memory']))
        self.v.busy.return_value=True
        self.turn('你好点点我在');self.v.busy.return_value=False
        self.assertEqual(self.server.agent.reply.call_count,2)
        self.t+=45
        self.turn('那另一朵呢');self.assertEqual(self.server.agent.reply.call_count,2)
        self.turn('你好点点，新问题');self.assertNotEqual(first.args[0]['session'],self.server.agent.reply.call_args.args[0]['session'])

    def test_link_loss_during_recognition_cannot_create_a_turn(self):
        decoding=threading.Event();resume=threading.Event()
        def delayed(_):
            decoding.set();resume.wait(2);return '你好点点，前进'
        self.r.transcribe.side_effect=delayed
        self.d.feed(pcm([2000]*6000)+bytes(24000));self.assertTrue(decoding.wait(1))
        self.d.disconnect();resume.set();self.assertTrue(self.d.wait_input(2))
        self.server.agent.reply.assert_not_called();self.v.say.assert_not_called()

    def test_new_speaker_lease_revokes_even_pending_typed_audio(self):
        self.d.linked()
        first=self.v.begin.call_count
        self.d.disconnect();self.d.linked()
        self.assertEqual(self.v.begin.call_count,first+2)
        self.assertIsNone(self.d.sid)

    def test_no_voice_motion_bypass_and_no_face_speech_without_confirmed_play(self):
        app=self.server.app
        app.claim_agent_turn=Mock();app.offer_suggestion=Mock();app.simulate_agent_action=Mock(side_effect=AssertionError('direct motion'))
        self.server.agent.reply.return_value={'text':'','suggest':'forward','lang':'zh'}
        self.turn('你好点点，前进')
        app.offer_suggestion.assert_called_once_with('forward',23);app.simulate_agent_action.assert_not_called()
        self.assertRegex(app.claim_agent_turn.call_args.args[0],r'^[0-9a-f]{32}$')
        self.assertIn('60 秒',self.v.say.call_args.args[1])
        app.expression=Mock(return_value={'status':'rejected'})
        media.expression(self.server,{'face':'wink','session':'robot'});self.v.cue.assert_not_called()
        # A real accepted face speaks from PC3; the host must not play a second cue.
        app.expression.return_value={'status':'accepted','speech_accepted':True}
        media.expression(self.server,{'face':'wink','session':'robot'});self.v.cue.assert_not_called()
        self.d.touch();self.d.touch();self.assertEqual(self.v.cue.call_count,1)
        self.assertEqual(self.v.cue.call_args.args[1],'head_touch')


class FocusTests(unittest.TestCase):
    def test_denial_focus_loss_and_late_grants_never_resume_a_clip(self):
        req,release,publish=Mock(),Mock(),Mock()
        o=FocusOutput(req,release,publish)
        self.assertEqual(o.step('a',b'noise'),'waiting');publish.assert_not_called()
        name,ack=req.call_args.args;ack(name,True);self.assertEqual(o.step('a',b'yes'),'ready')
        o.changed(name,False);self.assertEqual(o.step('a',b'old'),'denied')
        self.assertEqual(o.step('b',b'old'),'waiting');ack(name,True)
        self.assertEqual(release.call_args.args,(name,));self.assertEqual(publish.call_count,1)
        name2,ack2=req.call_args.args;ack2(name2,False);self.assertEqual(o.step('b',b'no'),'denied')
        self.assertEqual(o.step(None,b''),'idle')

    def test_audio_boundaries_stale_mic_and_held_touch(self):
        clock=[1.];b=BoardAudio(clock=lambda:clock[0])
        with b.lease() as owned:
            self.assertTrue(owned)
            with b.lease() as other:self.assertFalse(other)
            b.input(b'AB');b.touch(2);b.touch(2)
            rep,data=b.step(None,b'');self.assertEqual(data,b'AB');self.assertTrue(rep['touch'])
            b.touch(2);self.assertFalse(b.step(None,b'')[0]['touch'])
            b.input(b'CD');clock[0]+=.6
            rep,data=b.step(None,b'');self.assertFalse(data);self.assertTrue(rep['gap'])
            b.input(b'EF');b.touch(1);b.touch(4)
        with b.lease():
            rep,data=b.step(None,b'');self.assertFalse(data);self.assertFalse(rep['touch'])


class PipeEnd:
    """The exact socket framing, exercised over anonymous OS pipes (no network access)."""
    def __init__(self,r,w):self.r=r;self.w=w;self.t=1.
    def settimeout(self,t):self.t=t
    def recv(self,n):
        if not select.select([self.r],[],[],self.t)[0]:raise TimeoutError()
        return os.read(self.r,n)
    def sendall(self,b):
        while b:
            n=os.write(self.w,b);b=b[n:]
    def close(self):os.close(self.r);os.close(self.w)


class DuplexTests(unittest.TestCase):
    def test_media_lane_moves_real_pcm_touch_and_drops_playback_on_disconnect(self):
        ar,aw=os.pipe();br,bw=os.pipe();h,b=PipeEnd(br,aw),PipeEnd(ar,bw)
        stop=threading.Event();audio=BoardAudio();sink=[];ready=threading.Event();touched=threading.Event()
        sent=threading.Event();got=threading.Event()
        class Output:
            def step(self,token,data):
                if data:sink.append(data);sent.set()
                return 'ready' if token else 'idle'
            def stop(self):pass
        audio.out=Output()
        class Dialog:
            disconnected=False
            def feed(self,data,*,gap):
                if data==b'\x12\x00'*400:got.set()
                ready.set()
            def linked(self):pass
            def touch(self):touched.set()
            def disconnect(self):self.disconnected=True
        dialog=Dialog();speaker=Speaker()
        backend=NS(audio=audio,stop=stop,wake=lambda:None)
        with tempfile.TemporaryDirectory() as d, concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            path=Path(d)/'new.wav';sample=pcm([270,-270]*6000);write_wav(path,sample)
            f=pool.submit(serve_media,b,backend)
            g=pool.submit(host_stream,h,speaker,dialog,stop)
            try:
                self.assertTrue(ready.wait(2))
                play=speaker.play(path)
                audio.input(b'\x12\x00'*400);audio.touch(4)
                self.assertTrue(touched.wait(2));self.assertTrue(got.wait(2));self.assertTrue(sent.wait(2))
                self.assertEqual(sink[0],sample[:HOP])
                stop.set();g.result(3);h.close();h=None
                try:f.result(2)
                except EOFError:pass
                self.assertTrue(play.done.is_set());self.assertTrue(dialog.disconnected)
                self.assertRaises(OSError,speaker.play,path)
                speaker.connected(True);self.assertEqual(speaker.next(None,'idle'),(None,b''))
            finally:
                stop.set()
                if h:h.close()
                b.close()
