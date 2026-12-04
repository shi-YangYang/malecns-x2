"""The idle gate, active ASR path and the near-speaker echo fence."""
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from malecns_backend.chat_context import ContextStore
from malecns_backend.spoken_dialogue import Dialogue
from malecns_lab.exhibit.voice.input import pcm
from malecns_lab.exhibit.voice.lane import BoardAudio


class WakeRouting(unittest.TestCase):
    def setUp(self):
        self.now=[10.]
        self.server=NS(app=Mock(),voice=Mock(),chat_contexts=ContextStore(),agent=Mock())
        self.server.app.snapshot.return_value={'current':None}
        self.server.voice.busy.return_value=False
        self.asr=Mock()
        self.dialog=Dialogue(self.server,self.asr,playback_guarded=True,clock=lambda:self.now[0])
        self.addCleanup(self.dialog.close)
        self.cmd=self.dialog.command;self.dialog.linked()

    def send(self,grant=None):
        self.dialog.feed(pcm([1900]*5600)+bytes(23000), ticket=grant)
        self.assertTrue(self.dialog.wait_input(1))

    def test_closed_reserved_and_stopped_never_recognize_tap_needs_no_wake_word(self):
        self.send();g=self.cmd({'op':'prepare'})['id'];self.send(g)
        self.asr.transcribe.assert_not_called();self.server.voice.cue.assert_not_called()
        self.assertEqual(self.cmd({'op':'status'}),{'state':'occupied'})
        self.assertNotIn('id',self.cmd({'op':'prepare'}))
        self.cmd({'op':'start','id':g,'language':'en'})
        self.cmd({'op':'start','id':g,'language':'en'})
        self.server.voice.cue.assert_called_once()
        self.asr.transcribe.return_value='果蝇有几条腿？'
        with patch('malecns_backend.spoken_dialogue.guide.chat',return_value=(200,{'text':'Six.'})) as chat:
            self.send(g);chat.assert_called_once()
            self.assertEqual((chat.call_args.args[1]['text'],chat.call_args.args[1]['language']),('果蝇有几条腿？','en'))
        self.cmd({'op':'stop','id':g});self.send(g);self.asr.transcribe.assert_called_once()
        self.assertEqual(self.cmd({'op':'start','id':g,'language':'en'}),{'state':'idle'})

    def test_visible_heartbeat_is_not_conversation_activity(self):
        g=self.cmd({'op':'prepare'})['id'];self.cmd({'op':'start','id':g,'language':'zh'})
        for _ in range(33):
            self.now[0]+=1;self.cmd({'op':'renew','id':g})
        self.assertIsNone(self.dialog.capture_ticket());self.send(g)
        self.asr.transcribe.assert_not_called()
        g=self.cmd({'op':'prepare'})['id'];self.now[0]+=6
        self.assertEqual(self.cmd({'op':'start','id':g,'language':'zh'}),{'state':'idle'})

    def test_closed_page_revokes_inflight_asr_and_grant_does_not_survive_reconnect(self):
        began=threading.Event();release=threading.Event()
        def decode(clip):
            began.set();release.wait(2);return '前进'
        self.asr.transcribe.side_effect=decode
        g=self.cmd({'op':'prepare'})['id'];self.cmd({'op':'start','id':g,'language':'zh'})
        self.dialog.feed(pcm([1900]*5600)+bytes(23000),ticket=g)
        self.assertTrue(began.wait(1));self.now[0]+=6
        self.assertIsNone(self.dialog.capture_ticket())
        self.assertEqual(self.cmd({'op':'prepare'}),{'state':'occupied'})
        self.dialog.disconnect();self.dialog.linked();release.set()
        self.assertTrue(self.dialog.wait_input(1))
        self.server.agent.reply.assert_not_called()
        self.assertEqual(self.cmd({'op':'renew','id':g}),{'state':'idle'})


class EchoGuard(unittest.TestCase):
    def test_only_one_accepted_uncontested_play_cycle_can_shorten_the_estimate(self):
        for case in ('observed','late_ack','missing_start','missing_end','unknown_ack','short_blip',
                     'other','overlap','queued','stale_end'):
            with self.subTest(case=case):
                now=[10.];b=BoardAudio(lambda:now[0])
                with b.lease():
                    if case=='queued':b.playback_state('other',1)
                    f=b.begin_speech(5.8,wake=True)
                    if case!='late_ack':b.confirm_speech(f,5.8,case!='unknown_ack')
                    now[0]+=.1
                    if case not in ('missing_start','stale_end'):
                        b.playback_state('other' if case=='other' else 'tts',1)
                    if case=='overlap':b.playback_state('other',1);b.playback_state('other',2)
                    now[0]+=.05 if case=='short_blip' else 2.
                    if case!='missing_end':b.playback_state('other' if case=='other' else 'tts',2)
                    if case=='late_ack':b.confirm_speech(f,5.8,True)
                    b.capture_ready=True;k='f'*32;b.authorize(k);b.input(b'AB',ticket=k);self.assertFalse(b.step(None,b'')[1])  # Physical tail still protected.
                    now[0]+=.34;b.input(b'CD',ticket=k)
                    self.assertEqual(b.step(None,b'')[1],b'CD' if case in ('observed','late_ack') else b'')

    def test_new_utterance_is_not_unmuted_by_an_old_ack_or_old_end(self):
        t=[10.];b=BoardAudio(lambda:t[0])
        with b.lease():
            a=b.begin_speech(5.,wake=True);b.playback_state('tts',1);t[0]+=.1
            b.begin_speech(6.,wake=True);t[0]+=2
            b.confirm_speech(a,2.,True);b.playback_state('tts',2)
            t[0]+=.5;b.capture_ready=True;k='f'*32;b.authorize(k);b.input(b'AB',ticket=k);self.assertFalse(b.step(None,b'')[1])
