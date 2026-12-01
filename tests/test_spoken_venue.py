"""Opt-in offline venue smoke. Production host wiring and audio frames, no network or robot."""
import os
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace as NS

from malecns_backend.api.routes import media
from malecns_backend.chat_context import ContextStore
from malecns_backend.spoken_runtime import SpokenRuntime
from malecns_lab.exhibit.media import serve_media
from malecns_lab.exhibit.speech import cue_path, sentences
from malecns_lab.exhibit.voice.input import read_wav,write_wav
from malecns_lab.exhibit.voice.lane import BoardAudio,HOP
from test_spoken_dialogue import PipeEnd

ROOT=Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.getenv('X2_TEST_DIALOGUE_CONFIG') and os.getenv('X2_TEST_SPOKEN_INPUT'),
                     'requires existing local ASR, GGUF, TTS and a spoken wake + question WAV')
class VenueSpeech(unittest.TestCase):
    def test_paired_capture_fixed_cues_and_free_spoken_answer(self):
        config=Path(os.environ['X2_TEST_DIALOGUE_CONFIG'])
        audio=BoardAudio();stop=threading.Event()
        cv=threading.Condition();captured=[];events=[];errors=[]
        class Hardware:
            token=None
            def step(self,token,pcm):
                with cv:
                    if token!=self.token:
                        if self.token:captured[-1]['done']=True;cv.notify_all()
                        if token:captured.append({'pcm':bytearray(),'done':False})
                        self.token=token
                    if token and pcm:
                        captured[-1]['pcm'].extend(pcm)
                        audio.input(pcm)  # Speaker leaks back into the microphone.
                return 'ready' if token else 'idle'
            def stop(self):self.step(None,b'')
        audio.out=Hardware()
        backend=NS(audio=audio,stop=stop,wake=lambda:None)
        @contextmanager
        def connection(sid,due):
            ar,aw=os.pipe();br,bw=os.pipe();host,board=PipeEnd(br,aw),PipeEnd(ar,bw)
            def peer():
                try:serve_media(board,backend)
                except (OSError,EOFError):pass
                except Exception as e:errors.append(type(e).__name__)
                finally:board.close()
            th=threading.Thread(target=peer);th.start()
            try:yield host
            finally:host.close();th.join(2)
        class Exhibit:
            mode='real';pc2_client='offline pipe only';media=NS(connection=connection)
            def audio_session(self):return '1'*32
            def snapshot(self):return {'mode':'real','seq':1,'session':self.audio_session(),'catalog':[],'current':None}
            def expression(self,face,sid):
                # The SDK video ACK is simulated here; no physical head was used.
                return {'status':'accepted'}
        server=NS(app=Exhibit(),agent=None,chat_contexts=ContextStore(),voice=None)
        rt=SpokenRuntime(server,ROOT,config)
        def event(kind,**data):
            events.append((kind,data))
        rt.dialog.on_event=event
        try:
            end=time.monotonic()+5
            while not (audio.active and rt.input.speaker.live) and time.monotonic()<end:time.sleep(.02)
            self.assertTrue(audio.active and rt.input.speaker.live)
            clips=rt.narrator.clips
            def collect(idx,timeout):
                with cv:
                    self.assertTrue(cv.wait_for(lambda:len(captured)>idx and captured[idx]['done'],timeout))
                    return bytes(captured[idx]['pcm'])
            media.expression(server,{'face':'starry','session':server.app.audio_session()})
            self.assertEqual(collect(0,12),read_wav(cue_path(clips,'starry',rt.narrator.voice)))
            audio.touch(2);self.assertEqual(collect(1,12),read_wav(cue_path(clips,'head_touch',rt.narrator.voice)))
            time.sleep(.55)
            input_path=Path(os.environ['X2_TEST_SPOKEN_INPUT'])
            mic=read_wav(input_path)+bytes(24000)
            for n in range(0,len(mic),HOP):
                audio.input(mic[n:n+HOP]);time.sleep(.079)
            first=collect(2,150)
            self.assertTrue(rt.narrator.wait_quiet(180))
            expected=len(list(sentences(events[-1][1]['text'])))
            output=b''.join(collect(2+i,3) for i in range(expected))
            self.assertEqual(len(captured),2+expected)
            self.assertTrue(output.startswith(first))
            self.assertGreater(len(output),8000)
            self.assertNotIn(output,[read_wav(cue_path(clips,k,rt.narrator.voice)) for k in ('wake','starry','head_touch')])
            self.assertEqual([k for k,_ in events],['awake','heard','reply'])
            self.assertTrue(server.agent.local_model and not server.agent.cloud)
            self.assertFalse(errors)
            if os.environ.get('X2_TEST_SPOKEN_OUTPUT'):
                write_wav(Path(os.environ['X2_TEST_SPOKEN_OUTPUT']),output)
            print('venue spoken:', events[1][1]['text'], '->', events[2][1]['text'],flush=True)
        finally:
            stop.set();rt.close()
