"""No sockets or device access: exercise the real route handlers and the audio boundary."""
from array import array
import json
import os
from pathlib import Path
import queue
import shutil
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import wave

from malecns_backend.api.routes import guide, media, state
from malecns_backend.chat_context import ContextStore
from malecns_backend.local_voice import LocalNarrator, PipeSynth, development_narrator
from malecns_lab.exhibit.agent import VisitorAgent
from malecns_lab.exhibit.media import FACES
from malecns_lab.exhibit.speech import (BUNDLED_CLIPS, CUES, LOCAL_CLIPS, VOICE, available_cue,
                                         configured_voice, cue_path, read_config, sentences, wav_info)
from malecns_lab.exhibit.speech_engine import RapidGentle, render

ROOT = Path(__file__).resolve().parents[1]
SID = "a" * 32


def sample(path, value=700):
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        f.writeframes(array("h", [value, -value] * 1800).tobytes())


def server(voice, agent=None):
    app = SimpleNamespace(mode="dev", snapshot=lambda: {"current":None, "session":"sim", "seq":1},
                          expression=lambda face, sid: {"status":"preview"})
    return SimpleNamespace(app=app, agent=agent or Mock(), voice=voice, chat_contexts=ContextStore())


class SpeechContracts(unittest.TestCase):
    def test_all_cue_ids_and_identity(self):
        self.assertEqual(set(CUES), set(FACES) | {"head_touch", "wake"})
        with tempfile.TemporaryDirectory() as d:
            old = cue_path(d, "wink")
            self.assertNotEqual(old, cue_path(d, "wink", VOICE))
            with patch.dict(CUES, wink="换一句"):
                self.assertNotEqual(old, cue_path(d, "wink"))
        pieces = list(sentences("你好！<|endofprompt|>我是点点。" + "飞" * 210))
        self.assertEqual(pieces[:2], ["你好！", "我是点点。"])
        self.assertTrue(all(len(p) <= 100 for p in pieces))
        self.assertEqual("".join(pieces[2:]), "飞" * 210)

    def test_cue_lookup_prefers_local_then_matching_bundled_clip(self):
        with tempfile.TemporaryDirectory() as d:
            local, bundled = Path(d) / "local", Path(d) / "shipped"
            local.mkdir()
            bundled.mkdir()
            shipped = cue_path(bundled, "wink")
            sample(shipped)
            self.assertEqual(available_cue(local, "wink", bundled=bundled), shipped)
            self.assertEqual(available_cue(local, "wink", VOICE, bundled=bundled),
                             cue_path(local, "wink", VOICE))
            override = cue_path(local, "wink")
            sample(override, value=500)
            self.assertEqual(available_cue(local, "wink", bundled=bundled), override)

    def test_bad_render_never_overwrites_good_clip(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d)/"one.wav"
            sample(dest)
            original = dest.read_bytes()
            engine = SimpleNamespace(write=lambda text, wav: sample(wav, 0))
            with self.assertRaises(ValueError):
                render(engine, "你好", dest)
            self.assertEqual(dest.read_bytes(), original)

    def test_rapid_is_local_cpu_and_never_uses_the_generic_voice(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td)
            config = dict(binary=d/"cli", model=d/"q4.gguf", reference=d/"ref.wav",
                          speech_tokenizer=d/"tokenizer", campplus=d/"cam", threads=4)
            for k, v in config.items():
                if k != "threads":
                    v.touch()
            config["binary"].chmod(0o700)
            with self.assertRaisesRegex(ValueError, "N10"):
                RapidGentle(config)
            from malecns_lab.exhibit.speech import REFERENCE_SHA, REFERENCE_TEXT
            with patch("malecns_lab.exhibit.speech_engine.digest", return_value=REFERENCE_SHA):
                engine = RapidGentle(config)
            self.addCleanup(engine.cache.cleanup)
            calls = []
            def cli(argv, **kwargs):
                self.assertTrue(kwargs["check"])
                self.assertFalse(kwargs.get("shell", False))
                calls.append(argv)
                if "--save-voice" in argv:
                    Path(argv[argv.index("--save-voice")+1]).write_bytes(b"test cache")
                sample(Path(argv[argv.index("-o")+1]))
            # The adapter contract, NOT a measurement of a quantized model.
            with patch("malecns_lab.exhibit.speech_engine.subprocess.run", side_effect=cli):
                for i in range(2):
                    render(engine, "你好", d/f"{i}.wav")
            first, second = calls
            self.assertIn(REFERENCE_TEXT, first)
            self.assertEqual(first[first.index("--ref")+1],str(config["reference"]))
            self.assertEqual(second[second.index("--voice")+1], str(engine.voice))
            self.assertNotIn("--ref", second)
            for cmd in calls:
                self.assertEqual(cmd[cmd.index("--threads")+1],"4")
                self.assertEqual(cmd[cmd.index("--gpu")+1],"false")

    def test_missing_files_stop_without_download(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"local.json"
            for value in ("/does/not/exist/rs-tts-offline", "https://invalid/model"):
                p.write_text(json.dumps({"backend":"rapid", "binary":value}))
                with self.assertRaises((ValueError, FileNotFoundError)):
                    read_config(p)
        with patch.dict(os.environ, {"X2_VOICE_PREVIEW":"1"}):
            self.assertIsNone(development_narrator(ROOT, "real"))


class NarrationRoutes(unittest.TestCase):
    def test_only_completed_reply_spoken_once_not_each_delta_history_or_follow(self):
        voice = Mock(spec=LocalNarrator)
        voice.busy.return_value = False
        voice.begin.return_value = 7
        voice.say.return_value = True
        s = server(voice)
        def reply(body,state,*,on_text,**kw):
            on_text("你"); on_text("好")
            return {"text":"你好。", "lang":"zh"}
        s.agent.reply.side_effect=reply
        body={"text":"你是谁","session":SID,"turn":"d"*32,"resumable":True}
        frames=[]
        def emit(kind,**row): frames.append(kind)
        _, answer = guide.chat(s, body, emit=emit)
        self.assertEqual(answer["text"], "你好。")
        self.assertTrue(answer["speech_queued"])
        guide.history(s,body); guide.follow(s,body,emit=emit)
        voice.say.assert_called_once_with(7, "你好。")
        guide.reset_context(s,body)
        voice.reset.assert_called_once_with(SID)

    def test_face_voice_only_after_previews_and_no_call_to_hardware(self):
        voice=Mock()
        s=server(voice)
        self.assertTrue(state.screen_snapshot(s)["voice_preview"])
        self.assertEqual(media.expression(s,{"face":"hearts","preview_only":True})[1]["status"],"preview")
        voice.cue.assert_called_once_with(voice.begin.return_value,"hearts")
        s.app.mode="real"; s.app.expression=Mock(side_effect=AssertionError("hardware path called"))
        self.assertEqual(media.expression(s,{"face":"wink","preview_only":True})[0],409)
        s.app.expression.assert_not_called()
        s.app.mode="dev"; s.app.offer_suggestion=Mock()
        s.app.accept_suggestion=Mock(return_value={"status":"preview","face":"starry"})
        s.app.claim_agent_turn=Mock();s.agent.reply.return_value={"text":"预览","face":"starry","lang":"zh"}
        guide.chat(s,{"text":"给我看看星星眼","session":SID})
        s.app.offer_suggestion.assert_called_once_with("starry",1)
        self.assertIn("60 秒",voice.say.call_args.args[1])
        s.app.accept_suggestion.assert_not_called()
        guide.accept(s,{"id":"test","session":"sim"})
        voice.cue.assert_called_with(voice.begin.return_value,"starry")


class DonePlayer:
    def wait(self): return 0
    def terminate(self): pass


class Cancellation(unittest.TestCase):
    def test_old_reply_dropped_while_new_fixed_cue_plays_immediately(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td); cached=cue_path(d,"wink");sample(cached)
            started,release=threading.Event(),threading.Event()
            def generate(t):
                started.set()
                if not release.wait(5): raise TimeoutError()
                p=d/"current.wav"; sample(p); return p
            synth=SimpleNamespace(start=lambda:None,render=generate,stop=release.set,cleanup=lambda:None)
            played=[]
            def player(path):
                played.append(path.name)
                return DonePlayer()
            voice=LocalNarrator(d,synth,player)
            try:
                t=voice.begin("a");voice.say(t,"早上好。")
                self.assertTrue(started.wait(2))
                n=voice.begin();voice.cue(n,"wink");voice.reset("a");voice.say(t,"旧的句子。")
                self.assertEqual(played,[cached.name])
            finally: voice.close()
            self.assertEqual(played,[cached.name])
            self.assertFalse((d/"current.wav").exists())


@unittest.skipUnless(os.environ.get("X2_TEST_VOICE_CONFIG"), "opt-in: needs a local voice pack")
class ActualVoicePipeline(unittest.TestCase):
    def test_offline_visitor_to_speaker_input_and_cached_face(self):
        cfg=Path(os.environ["X2_TEST_VOICE_CONFIG"])
        clipdir=ROOT/LOCAL_CLIPS
        received=queue.Queue()
        def sink(path):
            received.put((path.name, wav_info(path)))
            return DonePlayer()  # Speaker boundary only; never play in an automated test.
        selected=configured_voice(cfg)
        voice=LocalNarrator(clipdir, PipeSynth(ROOT,cfg), sink, voice=selected, bundled=ROOT/BUNDLED_CLIPS)
        try:
            with patch.dict(os.environ, {"X2_AGENT_CHAT_URL":"","X2_AGENT_API_KEY":"","X2_AGENT_MODEL":""}):
                s=server(voice,VisitorAgent())
                self.assertFalse(s.agent.cloud)
                media.expression(s,{"face":"starry","preview_only":True})
                self.assertEqual(received.get(timeout=1)[0],cue_path(clipdir,"starry",selected).name)
                reply=guide.chat(s,{"text":"你是谁","session":SID})[1]
                self.assertIn("点点",reply["text"])
                count=len(list(sentences(reply["text"])))
                for _ in range(count):
                    name,secs=received.get(timeout=150)
                    self.assertEqual(name,"playing.wav")
                    self.assertGreater(secs,.1)
            guide.reset_context(s,{"session":SID})
        finally:
            voice.close()
