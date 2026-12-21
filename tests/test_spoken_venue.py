"""Venue ASR -> Pip -> native PlayTts, over anonymous pipes. No network or robot."""
from concurrent.futures import Future
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from malecns_backend.chat_context import ContextStore
from malecns_backend.native_voice import NativeNarrator
from malecns_backend.spoken_runtime import SpokenRuntime
from malecns_lab.exhibit.media import serve_media
from malecns_lab.exhibit.media_ros import RosMedia
from malecns_lab.exhibit.speech import CUES
from malecns_lab.exhibit.voice.input import pcm, read_wav
from malecns_lab.exhibit.voice.lane import HOP, TEXT_LIMIT
from test_spoken_aimdk import Node, srv
from test_spoken_dialogue import PipeEnd

ROOT=Path(__file__).resolve().parents[1]


class VenueSpeech(unittest.TestCase):
    def test_native_transport(self):
        self.run_venue()

    @unittest.skipUnless(os.getenv('X2_TEST_DIALOGUE_CONFIG') and os.getenv('X2_TEST_SPOKEN_INPUT'),
                         'optional local Whisper model and prerecorded question')
    def test_recording(self):
        self.run_venue(real_asr=True)

    def run_venue(self, real_asr=False):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        cfg=Path(tmp.name)/'dialogue.json'
        cfg.write_text(json.dumps({'asr_python':sys.executable,'asr_model':tmp.name,
                                   'tts_config':'missing','model':'missing'}))
        stop=threading.Event();ros=RosMedia(stop,voice_enabled=True)
        ros.wake=lambda:None;ros.audio.capture_ready=True
        typ=srv('PlayTts');client=Mock();client.service_is_ready.return_value=True
        requests=[];seen=threading.Event()
        def accept(req):
            requests.append(req.tts_req);seen.set()
            f=Future();r=typ.Response();r.tts_resp.is_success=True;r.tts_resp.estimated_duration=100
            f.set_result(r);return f
        client.call_async.side_effect=accept;ros.tts=(Node(),typ,client)
        @contextmanager
        def connection(sid,due):
            ar,aw=os.pipe();br,bw=os.pipe()
            host,peer=PipeEnd(br,aw),PipeEnd(ar,bw)
            def receiver():
                try:serve_media(peer,ros)
                except (OSError,EOFError):pass
                finally:peer.close()
            t=threading.Thread(target=receiver);t.start()
            try:yield host
            finally:host.close();t.join(2)
        app=Mock(mode='real',speech_language='zh',media=NS(connection=connection))
        app.audio_session.return_value=None  # Display chat alone, no movement/control session.
        app.snapshot.return_value={'mode':'real','seq':1,'session':'a'*32,'catalog':[],'current':None}
        answer='我是点点，很高兴见到你。'
        agent=Mock(cloud=True);agent.reply.return_value={'text':answer,'lang':'zh'}
        server=NS(app=app,agent=agent,chat_contexts=ContextStore(),voice=None)
        with (nullcontext() if real_asr else patch('malecns_backend.spoken_workers.PrivateWorker.request')), \
             patch('malecns_backend.spoken_runtime.PipeSynth',side_effect=AssertionError('local synthesis')), \
             patch('malecns_backend.spoken_runtime.LocalCompletion',side_effect=AssertionError('local LLM')):
            rt=SpokenRuntime(server,ROOT,os.environ['X2_TEST_DIALOGUE_CONFIG'] if real_asr else cfg)
            try:
                end=time.monotonic()+3
                while rt.dialog.command({'op':'status'})['state']!='idle' and time.monotonic()<end:time.sleep(.02)
                self.assertTrue(rt.narrator.live)
                if not real_asr:
                    self.assertTrue(ros.audio.touch(2))
                    self.assertFalse(ros.audio.touch(2))
                    deadline=time.monotonic()+2
                    while not app.energy.head_touch.called and time.monotonic()<deadline: time.sleep(.02)
                    app.energy.head_touch.assert_called_once_with()
                    self.assertIsNone(ros.audio.current_capture())
                if real_asr:
                    speech=read_wav(Path(os.environ['X2_TEST_SPOKEN_INPUT']))
                else:
                    rt.dialog.asr.transcribe=Mock(return_value='我该看哪里？')
                    speech=pcm([3000]*6500)
                from malecns_backend.api.routes import COMMANDS
                cmd=COMMANDS['/api/agent/voice']; self.assertTrue(cmd.display_token)
                def post(**body):
                    status,result=cmd.handle(server,body); self.assertEqual(status,200); return result
                self.assertIsNone(ros.audio.current_capture());self.assertFalse(requests)
                key=post(op='prepare')['id'];post(op='start',id=key,language='zh')
                self.assertTrue(seen.wait(2));self.assertEqual(requests[0].text,CUES['wake'])
                seen.clear()
                end=time.monotonic()+2
                while (rt.narrator.busy() or ros.audio.current_capture()!=key) and time.monotonic()<end:time.sleep(.03)
                clip=speech+bytes(24000)
                for idx in range(0,len(clip),HOP):
                    post(op='renew',id=key);ros.audio.input(clip[idx:idx+HOP],ticket=key);time.sleep(.08)
                end=time.monotonic()+(60 if real_asr else 3)
                while not seen.wait(.4) and time.monotonic()<end:post(op='renew',id=key)
                self.assertTrue(seen.is_set())
                self.assertTrue(rt.dialog.wait_input(2))
                agent.reply.assert_called_once()
                self.assertIsNone(rt.dialog.capture_ticket())
                self.assertIsNone(ros.audio.current_capture())
                _,req=requests
                post(op='stop',id=key)
                self.assertEqual((req.text,req.domain,req.priority_level.value,req.is_interrupted),
                                 (answer,'malecns_pip',6,False))
                self.assertEqual(len(req.trace_id),32);self.assertIs(server.agent,agent)
                if real_asr:
                    print('Whisper -> Pip (offline reply) -> PlayTts:',agent.reply.call_args.args[0]['text'],'->',req.text)
            finally:
                stop.set();rt.close()

    def test_cues_timeout_and_playback_echo_guard(self):
        ros=RosMedia(threading.Event(),voice_enabled=True)
        now=[1.];ros.audio.clock=lambda:now[0]
        typ=srv('PlayTts');client=Mock();ros.tts=(Node(),typ,client)
        future=Future();client.call_async.return_value=future  # Lost ACK.
        with ros.audio.lease():
            self.assertFalse(ros.speak_cue('wink'))
            self.assertEqual(client.call_async.call_args.args[0].tts_req.text,CUES['wink'])
            client.call_async.assert_called_once();client.remove_pending_request.assert_called_once_with(future)
            ros.audio.capture_ready=True;k='c'*32;ros.audio.authorize(k);ros.audio.input(b'AB',ticket=k);self.assertEqual(ros.audio.step(None,b'')[1],b'')
            now[0]+=35;ros.audio.playback_state('factory',1);k='d'*32;ros.audio.authorize(k)
            ros.audio.input(b'AB',ticket=k);self.assertEqual(ros.audio.step(None,b'')[1],b'')
            ros.audio.playback_state('factory',2);now[0]+=1
            k='e'*32;ros.audio.authorize(k);ros.audio.input(b'CD',ticket=k);self.assertEqual(ros.audio.step(None,b'')[1],b'CD')

    def test_no_old_replies_after_reset_disconnect_or_rejection(self):
        v=NativeNarrator();v.connected(True)
        t=v.begin('old',thinking=True);v.say(t,'旧的回答');v.reset('old')
        self.assertIsNone(v.take_text());self.assertFalse(v.say(t,'晚到的回答'))
        t=v.begin();v.cue(t,'wake');self.assertEqual(v.take_text(),CUES['wake'])
        v.receipt(True,True);v.cue(v.begin(),'head_touch');self.assertIsNone(v.take_text())
        v.receipt(None,False);self.assertEqual(v.take_text(),CUES['head_touch'])
        v.connected(False);self.assertFalse(v.say(t,'掉线之后'))
        v.connected(True);self.assertIsNone(v.take_text())
        v.say(v.begin(),'长'*(TEXT_LIMIT+8));self.assertEqual(len(v.take_text()),TEXT_LIMIT)
        with self.assertLogs('malecns_backend.native_voice',level='WARNING'):
            v.receipt(False,False)
        self.assertIsNone(v.take_text());self.assertFalse(v.busy())
