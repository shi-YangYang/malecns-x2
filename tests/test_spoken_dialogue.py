"""Speech-only regression tests; no sockets (including loopback), accounts, audio devices or DDS."""
import concurrent.futures
import os
from pathlib import Path
import select
import sys
import tempfile
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from malecns_backend.api.routes import guide, media
from malecns_backend.chat_context import ContextStore
from malecns_backend.spoken_dialogue import Dialogue, LocalMicrophone
from malecns_lab.exhibit.media import serve_media
from malecns_lab.exhibit.voice.aimdk import FocusOutput
from malecns_lab.exhibit.voice.input import capture_pcm, mono16, pcm, peel_wake, Segmenter, write_wav
from malecns_lab.exhibit.voice.lane import BoardAudio, HOP, Speaker, host_stream


class InputTests(unittest.TestCase):
    def test_only_front_wake_arms_a_window(self):
        for t in ('你好','你 好！','点点',' 點點。','你好点点'):
            self.assertEqual(peel_wake(t),(True,''),t)
        for t in ('灵犀灵犀','说一句你好点点','你好天天','你好，天天','你好看','点点头','一点点','前进','1234'):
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
        self.r=Mock();self.server=NS(voice=self.v,app=NS(mode='real',speech_language='zh',spoken_permit=Mock(),snapshot=lambda:{'seq':23,'catalog':[],'current':None,'session':'robot'}),
                                      agent=Mock(),chat_contexts=ContextStore())
        self.server.agent.describe.side_effect=lambda q,lang,state,facts,**kw: {"text":"writer:"+facts["status"],"lang":lang}
        self.d=Dialogue(self.server,self.r,clock=lambda:self.t)
        self.addCleanup(self.d.close)

    def tap(self):
        self.d.linked()
        self.next_tap()

    def next_tap(self):
        previous=getattr(self,'key',None)
        self.key=self.d.command({'op':'prepare',**({'previous':previous} if previous else {})})['id']
        self.d.command({'op':'start','id':self.key,'language':'zh'})

    def turn(self,s):
        self.r.transcribe.return_value=s
        self.d.feed(pcm([3000]*5000)+bytes(24000),ticket=getattr(self,"key",None))
        self.assertTrue(self.d.wait_input(3))

    def test_followups_share_memory_timeout_discards_and_own_loudspeaker_is_ignored(self):
        self.server.agent.reply.side_effect=lambda body,state,**kw:{'lang':'zh','text':'我记得这个名字。'}
        self.turn('灵犀灵犀');self.server.agent.reply.assert_not_called()
        self.r.transcribe.assert_not_called();self.tap();self.turn('刚开的小花像什么');self.next_tap();self.turn('那另一朵呢')
        first,second=self.server.agent.reply.call_args_list
        self.assertEqual(first.args[0]['session'],second.args[0]['session'])
        self.assertIn('刚开的小花像什么',str(second.kwargs['memory']))
        self.v.busy.return_value=True
        self.turn('你好点点我在');self.v.busy.return_value=False
        self.assertEqual(self.server.agent.reply.call_count,2)
        self.t+=45
        self.turn('那另一朵呢');self.assertEqual(self.server.agent.reply.call_count,2)
        self.tap();self.turn('新问题');self.assertNotEqual(first.args[0]['session'],self.server.agent.reply.call_args.args[0]['session'])

    def test_first_utterance_revokes_capture_before_asr_and_until_another_tap(self):
        entered,release=threading.Event(),threading.Event()
        def recognize(_):
            entered.set();release.wait(2);return '果蝇有几条腿？'
        self.tap();old=self.key;self.r.transcribe.side_effect=recognize
        self.server.agent.reply.return_value={'text':'六条腿。','lang':'zh'}
        def speaking(*_):self.v.busy.return_value=True;return True
        self.v.say.side_effect=speaking
        clip=pcm([3000]*6500)+bytes(24000)
        self.d.feed(clip+clip,ticket=old)
        try:
            self.assertTrue(entered.wait(1));self.assertIsNone(self.d.capture_ticket())
            self.assertEqual(self.d.command({'op':'cancel','id':old})['state'],'thinking')
            self.d.feed(clip,ticket=old)
        finally:release.set()
        self.assertTrue(self.d.wait_input(2))
        self.assertEqual(self.d.command({'op':'renew','id':old})['state'],'speaking')
        self.assertEqual(self.d.command({'op':'prepare'})['state'],'occupied')
        self.d.feed(clip,ticket=old);self.assertIsNone(self.d.capture_ticket())
        self.v.busy.return_value=False;self.t+=.5
        self.assertEqual(self.d.command({'op':'renew','id':old})['state'],'finished')
        self.d.feed(clip,ticket=old);self.assertIsNone(self.d.capture_ticket())
        self.next_tap();self.assertNotEqual(self.key,old)
        self.d.feed(clip,ticket=old);self.r.transcribe.assert_called_once()
        self.d.feed(clip,ticket=self.key);self.assertTrue(self.d.wait_input(2))
        self.assertEqual(self.r.transcribe.call_count,2)

    def test_link_loss_during_recognition_cannot_create_a_turn(self):
        decoding=threading.Event();resume=threading.Event()
        def delayed(_):
            decoding.set();resume.wait(2);return '你好点点，前进'
        self.tap();self.r.transcribe.side_effect=delayed
        self.d.feed(pcm([2000]*6000)+bytes(24000),ticket=self.key);self.assertTrue(decoding.wait(1))
        self.d.disconnect();resume.set();self.assertTrue(self.d.wait_input(2))
        self.server.agent.reply.assert_not_called();self.v.say.assert_not_called()

    def test_display_voice_is_one_resumable_sqlite_turn_not_a_second_chat(self):
        begun, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        self.d.linked()
        sid, tid = "a"*32, "b"*32
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"history.db"
            self.server.chat_contexts=ContextStore(db_path=path)
            self.server.agent.reply.return_value={"lang":"zh","text":"这是我的左视叶。"}
            guide.chat(self.server, {"session":sid,"turn":"c"*32,"resumable":True,"text":"左视叶是什么？"},emit=lambda *a,**kw:None)
            def answer(body,state,*,on_text,memory,microphone):
                self.assertTrue(microphone);self.assertEqual(body["topic"],"left")
                self.assertIn("左视叶是什么？",str(memory))
                on_text("另一侧");begun.set();release.wait(2)
                return {"lang":"zh","text":"另一侧是右视叶。"}
            self.server.agent.reply.side_effect=answer
            self.key=self.d.command({"op":"prepare"})["id"]
            self.d.command({"op":"start","id":self.key,"language":"zh","chat":{"session":sid,"turn":tid,"topic":"left"}})
            self.r.transcribe.return_value="那右边呢？"
            self.d.feed(pcm([3000]*5000)+bytes(24000),ticket=self.key)
            try:
                self.assertTrue(begun.wait(2))
                live=self.server.chat_contexts.history(sid)["active"]
                self.assertEqual((live["turn"],live["question"],live["partial"]),(tid,"那右边呢？","另一侧"))
                self.assertEqual(self.d.command({"op":"renew","id":self.key}),{"state":"thinking","turn":tid})
                self.assertEqual(self.d.command({"op":"status"}),{"state":"occupied"})
                self.assertNotIn("turn",self.d.command({"op":"renew","id":"f"*32}))
            finally: release.set()
            self.assertTrue(self.d.wait_input(2))
            self.assertEqual(self.d.command({"op":"renew","id":self.key}),{"state":"finished","turn":tid})
            self.d.disconnect();self.r.transcribe.assert_called_once()
            self.assertEqual((self.server.agent.reply.call_count,self.v.say.call_count),(2,2))
            rows=ContextStore(db_path=path).history(sid)["items"]
            self.assertEqual([(r["question"],r["reply"]["text"]) for r in rows],
                             [("左视叶是什么？","这是我的左视叶。"),("那右边呢？","另一侧是右视叶。")])
            self.assertEqual(ContextStore(db_path=path).history("d"*32)["items"],[])

    def test_invalid_page_binding_and_output_lock_cannot_start_another_turn(self):
        from malecns_backend.chat_context import ContextBusy
        self.d.linked()
        self.key=self.d.command({"op":"prepare"})["id"]
        with self.assertRaises(ValueError):
            self.d.command({"op":"start","id":self.key,"language":"zh","chat":{"session":"a"*32,"turn":"b"*32,"text":"假转写"}})
        self.assertIsNone(self.d.capture_ticket());self.d.command({"op":"stop","id":self.key})
        self.v.busy.return_value=True
        with self.assertRaises(ContextBusy):
            guide.chat(self.server,{"session":"a"*32,"turn":"b"*32,"text":"另一题","resumable":True},emit=lambda *a,**kw:None)
        self.server.agent.reply.assert_not_called();self.v.begin.assert_not_called()

    def test_new_link_never_rearms_or_resets_independent_typed_speech(self):
        self.tap();sid=self.d.sid
        self.d.disconnect();self.d.linked()
        self.v.reset.assert_called_once_with(sid)
        self.assertIsNone(self.d.capture_ticket())
        self.assertEqual(self.d.command({'op':'renew','id':self.key}),{'state':'idle'})

    def test_free_mic_grant_stays_chat_only_even_if_manual_returns_before_asr(self):
        self.d.linked()
        self.assertIsNone(self.d.capture_ticket())
        self.key=self.d.command({"op":"prepare"},read_only=True)["id"]
        self.d.command({"op":"start","id":self.key,"language":"zh"})
        self.server.agent.reply.return_value={"lang":"zh","text":"", "face":"blink"}
        self.turn("眨眨眼")
        self.server.app.spoken_permit.assert_not_called()
        self.assertTrue(self.server.agent.reply.call_args.kwargs["read_only"])
        self.assertEqual("writer:free_mode_declined",self.v.say.call_args.args[1])

    def test_spoken_move_announces_confirmation_but_gestures_and_faces_keep_their_path(self):
        app=self.server.app
        app.claim_agent_turn=Mock();app.offer_suggestion=Mock();app.execute_spoken=Mock(return_value={'status':'confirmation_required'})
        self.server.agent.reply.return_value={'text':'','suggest':'forward','lang':'zh'}
        self.tap();self.v.cue.reset_mock();self.turn('前进')
        app.execute_spoken.assert_called_once_with('forward',app.spoken_permit.return_value,23);app.offer_suggestion.assert_not_called()
        self.assertRegex(app.claim_agent_turn.call_args.args[0],r'^[0-9a-f]{32}$')
        self.assertEqual(self.v.say.call_args.args[1],'writer:awaiting_visitor_confirmation')
        self.server.agent.reply.return_value={'text':'','suggest':'forward','lang':'zh'}
        self.next_tap();self.turn('推荐前进');self.assertEqual(app.execute_spoken.call_count,1)
        app.execute_spoken.return_value={'status':'requested'}
        self.server.agent.reply.return_value={'text':'','suggest':'wave','lang':'zh'}
        self.next_tap();self.turn('挥挥手');self.assertEqual('writer:request_accepted',self.v.say.call_args.args[1])
        self.assertEqual([call.args[1] for call in self.v.cue.call_args_list],['wake','wake'])
        self.v.cue.reset_mock()  # Two explicit follow-up taps; expression playback is independent.
        app.expression=Mock(return_value={'status':'rejected'})
        media.expression(self.server,{'face':'wink','session':'robot'});self.v.cue.assert_not_called()
        # A real accepted face speaks from PC3; the host must not play a second cue.
        app.expression.return_value={'status':'accepted','speech_accepted':True}
        media.expression(self.server,{'face':'wink','session':'robot'});self.v.cue.assert_not_called()

    def test_local_recorder_is_not_opened_by_startup_and_is_closed_on_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);path=root/'scripts/voice/microphone.py';path.parent.mkdir(parents=True)
            opened=root/'opened';closed=root/'closed'
            path.write_text("import signal,time\nfrom pathlib import Path\n"
                +f"def stop(*a):\n Path({str(closed)!r}).touch()\n raise SystemExit\n"
                +f"signal.signal(signal.SIGTERM,stop)\nPath({str(opened)!r}).touch()\nwhile True: time.sleep(1)\n")
            mic=LocalMicrophone(root,{'asr_python':sys.executable},self.d)
            try:
                def wait_for(test):
                    end=time.monotonic()+2
                    while not test() and time.monotonic()<end:time.sleep(.01)
                    self.assertTrue(test())
                wait_for(lambda:self.d.online)
                time.sleep(.12);self.assertFalse(opened.exists())
                g=self.d.command({'op':'prepare'})['id']
                self.d.command({'op':'start','id':g,'language':'zh'});wait_for(opened.exists)
                self.d.command({'op':'stop','id':g});wait_for(closed.exists)
                self.r.transcribe.assert_not_called()
            finally:mic.close()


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
        clock=[1.];b=BoardAudio(clock=lambda:clock[0]);b.capture_ready=True;k='a'*32
        self.assertTrue(b.touch(2));self.assertFalse(b.touch(2))
        with b.lease() as owned:
            self.assertTrue(owned)
            with b.lease() as other:self.assertFalse(other)
            b.input(b'XX',ticket=k);self.assertFalse(b.step(None,b'')[1])
            b.authorize(k);b.input(b'AB',ticket=k);self.assertEqual(b.step(None,b'')[1],b'AB')
            b.input(b'CD',ticket=k);clock[0]+=.6
            rep,data=b.step(None,b'');self.assertFalse(data);self.assertTrue(rep['gap'])
            clock[0]+=.2;self.assertIsNone(b.authorize(k))  # timed out, a heartbeat cannot re-arm it
            b.input(b'EF',ticket=k)
        with b.lease():
            self.assertFalse(b.step(None,b'')[1]);self.assertIsNone(b.current_capture())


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
    def test_old_ungated_peer_cannot_take_a_microphone_lease(self):
        from malecns_lab.exhibit.media import VERSION
        from malecns_lab.exhibit.pc2_wire import send,receive
        ar,aw=os.pipe();br,bw=os.pipe();host,peer=PipeEnd(br,aw),PipeEnd(ar,bw)
        board=BoardAudio();backend=NS(audio=board,stop=threading.Event(),wake=Mock())
        try:
            send(host,{'protocol':VERSION,'op':'audio','native_tts':True},time.monotonic()+1)
            serve_media(peer,backend)
            self.assertEqual(receive(host,time.monotonic()+1),{'audio':False})
            self.assertFalse(board.active);backend.wake.assert_not_called()
        finally:host.close();peer.close()

    def test_gated_media_lane_moves_pcm_and_drops_playback_on_disconnect(self):
        ar,aw=os.pipe();br,bw=os.pipe();h,b=PipeEnd(br,aw),PipeEnd(ar,bw)
        stop=threading.Event();audio=BoardAudio();audio.capture_ready=True;sink=[];ready=threading.Event()
        sent=threading.Event();got=threading.Event()
        class Output:
            def step(self,token,data):
                if data:sink.append(data);sent.set()
                return 'ready' if token else 'idle'
            def stop(self):pass
        audio.out=Output()
        class Dialog:
            disconnected=False
            def capture_ticket(self):return "a"*32
            def feed(self,data,*,gap,ticket):
                if data==b'\x12\x00'*400:got.set()
                ready.set()
            def linked(self):pass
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
                audio.input(b'\x12\x00'*400,ticket='a'*32)
                self.assertTrue(got.wait(2));self.assertTrue(sent.wait(2))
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
