"""Automatic voice-wait film. No robot, cloud, microphone, or timing sleeps."""
from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

from malecns_backend.chat_context import ContextStore
from malecns_backend.local_voice import LocalNarrator, SentenceError
from malecns_backend.spoken_dialogue import Dialogue
from malecns_lab.exhibit.media import FACES, PC3_DIR
from malecns_lab.exhibit.media_ros import RosMedia
from malecns_lab.exhibit.voice.input import pcm
from malecns_lab.exhibit.voice.lane import BoardAudio


class ThinkingTests(unittest.TestCase):
    def test_wake_gate_and_unbroken_ticket_from_followup_asr_to_first_audio(self):
        checks=[]
        rendering,release=Event(),Event()
        with TemporaryDirectory() as tmp:
            def render(text):
                checks.append(('synthesis',voice.thinking_ticket()))
                rendering.set()
                if not release.wait(3):raise TimeoutError()
                p=Path(tmp)/'current.wav';p.write_bytes(b'test audio');return p
            def play(path):
                checks.append(('play',voice.thinking_ticket()))
                return Mock()
            voice=LocalNarrator(tmp,NS(start=lambda:None,render=render,stop=release.set,cleanup=lambda:None),play)
            texts=iter(('它为什么会亮？',))
            def recognize(_):
                checks.append(('asr',voice.thinking_ticket()));return next(texts)
            def answer(*args,**kwargs):
                checks.append(('agent',voice.thinking_ticket()));return {'text':'我们来看看。','lang':'zh'}
            s=NS(voice=voice,agent=NS(reply=answer),app=NS(snapshot=lambda:{},spoken_permit=Mock()),chat_contexts=ContextStore())
            d=Dialogue(s,NS(transcribe=recognize,close=lambda:None))
            try:
                d.linked();d.feed(pcm([3000]*5000)+bytes(24000));self.assertEqual(checks,[])
                k=d.command({'op':'prepare'})['id'];d.command({'op':'start','id':k,'language':'zh'})
                d.feed(pcm([3000]*5000)+bytes(24000),ticket=k);self.assertTrue(d.wait_input(2))
                self.assertTrue(rendering.wait(2));ticket=voice.thinking_ticket()
                self.assertIsNotNone(ticket)
                self.assertEqual(checks,[('asr',ticket),('agent',ticket),('synthesis',ticket)])
                release.set();self.assertTrue(voice.wait_quiet(2))
                self.assertEqual(checks[-1],('play',None))
            finally:release.set();d.close();voice.close()

    def test_render_failure_and_stale_ticket_end_only_their_own_wait(self):
        with TemporaryDirectory() as tmp:
            v=LocalNarrator(tmp,NS(start=lambda:None,render=Mock(side_effect=SentenceError()),
                                  stop=lambda:None,cleanup=lambda:None),Mock())
            try:
                old=v.begin('first',thinking=True)
                current=v.begin('new',thinking=True)
                v.finish_thinking(old);self.assertEqual(v.thinking_ticket(),current)
                self.assertFalse(v.say(old,'旧回答'));self.assertTrue(v.say(current,'新回答'))
                self.assertTrue(v.wait_quiet(2));self.assertIsNone(v.thinking_ticket())
                v.begin('session',thinking=True);v.reset('session')
                self.assertIsNone(v.thinking_ticket());v.player.assert_not_called()
            finally:v.close()

    def test_button_wake_shows_listening_once_and_the_four_manual_faces_are_distinct(self):
        ros=RosMedia(Event(),voice_enabled=True);board=ros.audio;board.capture_ready=True
        client=Mock();future=Future();future.set_result(NS(success=True));client.call_async.return_value=future
        ros.ros=(Mock(),NS(Request=lambda:NS(header=NS(header=NS(stamp=None)))),[client])
        ros.wake=lambda:None
        with board.lease():
            ros._tick_thinking();client.call_async.assert_not_called()
            k='a'*32;board.authorize(k);ros._tick_thinking()
            board.authorize(k);ros._tick_thinking();board.authorize(None);ros._tick_thinking()
            self.assertEqual(len(client.call_async.call_args_list),1)
            for face in FACES:self.assertTrue(ros.play(face))
            self.assertFalse(ros.play('head_touch'))
        self.assertEqual([c.args[0].video_path for c in client.call_async.call_args_list],
                         [f'{PC3_DIR}/{f}.mp4' for f in ('voice_listen',*FACES)])

    def test_reply_eyes_follow_actual_tts_and_yield_to_selected_face(self):
        now=[10.]; b=BoardAudio(clock=lambda:now[0]); shown=[]
        def tick(t):
            now[0]=t;b.step(None,b"",reply_face=True);b.show_speaking_if_due(shown.append)
        with b.lease():
            f=b.begin_speech(10.,wake=False,expressive=True)
            b.confirm_speech(f,10.,True);tick(10.1);self.assertFalse(shown)
            b.playback_state("tts",1);tick(10.2);tick(11.);tick(13.3)
            self.assertEqual(shown,["curious","wink"])
            b.playback_state("tts",2);tick(16.5);self.assertEqual(len(shown),2)
            f=b.begin_speech(9.,wake=False,expressive=True);b.confirm_speech(f,9.,True)
            b.playback_state("tts",1);b.suppress_thinking(3.);tick(20.)
            self.assertEqual(len(shown),2)
        self.assertIsNone(b.current_capture())

    def test_only_fresh_waits_request_silent_one_shots_touch_and_manual_face_win(self):
        now=[1.];board=BoardAudio(clock=lambda:now[0]);ros=RosMedia(Event())
        ros.audio=board
        request=lambda:NS(header=NS(header=NS(stamp=None)))
        future=Future();future.set_result(NS(success=True))
        client=Mock();client.call_async.return_value=future
        ros.ros=(Mock(),NS(Request=request),[client]);ros.wake=lambda:None
        def step(t, ticket, playing=None):
            now[0]=t;board.step(playing,b'',ticket);ros._tick_thinking()
        self.assertNotIn('thinking',FACES)
        with board.lease():
            step(1.,1);step(1.1,None);client.call_async.assert_not_called()
            step(2.,2);step(2.31,2);step(2.5,2);step(3.82,2)
            calls=client.call_async.call_args_list
            self.assertEqual([(c.args[0].video_path,c.args[0].mode) for c in calls],
                             [(PC3_DIR+'/thinking.mp4',1)]*2)
            step(4.,None,'audio');step(6.,None)
            self.assertEqual(client.call_async.call_count,2)
            step(7.,3);board.touch(2);step(10.,3)
            step(11.,4);now[0]=13.;ros._tick_thinking()  # no fresh heartbeat
            self.assertEqual(client.call_async.call_count,2)
            self.assertTrue(ros.play('starry'));step(18.,4)
            self.assertEqual(client.call_async.call_count,3)
        with board.lease():
            now[0]=21.;ros._tick_thinking();self.assertEqual(client.call_async.call_count,3)

if __name__=='__main__':unittest.main()
