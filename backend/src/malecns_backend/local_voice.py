"""Opt-in speaker preview on the development host. No ROS, sockets or robot client."""
from contextlib import suppress
import json
import logging
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

from malecns_lab.exhibit.speech import (BUNDLED_CLIPS, CUES, DEFAULT_VOICE, LOCAL_CLIPS,
                                         available_cue, configured_voice, sentences)
from malecns_lab.exhibit.speech_engine import offline_env

LOG = logging.getLogger(__name__)


class SentenceError(Exception):
    """One request failed, but the resident worker still accepts the next one."""


class PipeSynth:
    """A private CPU worker per development server, never a dependency of the HTTP thread."""
    def __init__(self, root, config):
        self.root, self.config = root, config
        self.directory = tempfile.TemporaryDirectory(prefix="pip-speech-")
        self.path = Path(self.directory.name) / "current.wav"
        self.lock = threading.Lock()
        self.proc = None
        self.closed = False

    def _reply(self, proc, timeout):
        # The child writes exactly one small, flushed JSON record per request.
        if not select.select([proc.stdout], [], [], timeout)[0]:
            raise TimeoutError("语音子进程超时")
        reply = json.loads(proc.stdout.readline(8192))
        if not isinstance(reply, dict):
            raise ValueError("无效的语音回执")
        return reply

    def start(self):
        with self.lock:
            if self.closed:
                raise OSError("语音预览已关闭")
            cmd = [sys.executable, "-B", str(self.root / "scripts/voice/exhibit_voice.py"),
                   "--config", str(self.config), "worker", "--output", self.directory.name]
            # Child libraries don't need the exhibit/LLM credentials.
            env = {k: v for k, v in os.environ.items() if k in (
                "HOME", "PATH", "LANG", "LC_ALL", "TMPDIR", "MPLCONFIGDIR", "NUMBA_CACHE_DIR")}
            self.proc = proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, env={**env, **offline_env()}, start_new_session=True)
        if not self._reply(proc, 180).get("ready"):
            raise ValueError("语音引擎未就绪")

    def render(self, text):
        with self.lock:
            proc = self.proc
        if proc is None:
            raise OSError("语音引擎未启动")
        proc.stdin.write((json.dumps({"text": text}, ensure_ascii=False) + "\n").encode())
        proc.stdin.flush()
        if not self._reply(proc, 180).get("ok"):
            raise SentenceError("语音合成失败")
        return self.path

    def stop(self):
        with self.lock:
            self.closed = True
            proc, self.proc = self.proc, None
        if proc:
            # The GGUF adapter may itself have spawned an offline CLI.
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()

    def cleanup(self):
        self.directory.cleanup()


class LocalNarrator:
    """One current interaction; a reset or newer input invalidates even in-flight synthesis."""
    def __init__(self, clips, synth, player, *, voice=DEFAULT_VOICE, bundled=None):
        self.voice = voice
        self.bundled = bundled
        self.clips, self.synth, self.player = Path(clips), synth, player
        self.cv = threading.Condition()
        self.generation = 0
        self._thinking = None
        self.synthesis_available = synth is not None
        self.owner = None
        self.pending = self.playing = self.processing = None
        self.closed = False
        self.thread = None
        if synth is not None:
            self.thread = threading.Thread(target=self._run, name="pip-local-speech", daemon=True)
            self.thread.start()

    def begin(self, owner=None, *, thinking=False):
        with self.cv:
            self.owner = owner
            self.generation += 1
            self._thinking = self.generation if thinking else None
            self.pending = None
            if self.playing:
                with suppress(ProcessLookupError):
                    self.playing.terminate()
                self.playing = None
            self.cv.notify_all()
            return self.generation

    def thinking_ticket(self):
        with self.cv:
            return self._thinking

    def finish_thinking(self, ticket):
        with self.cv:
            if ticket == self._thinking:
                self._thinking = None

    def reset(self, owner):
        with self.cv:
            if self.owner == owner:
                self.begin()

    def _play(self, ticket, path):
        with self.cv:
            if self.closed or ticket != self.generation:
                return None
            self.finish_thinking(ticket)
            try:
                return self.player(path)
            except OSError:
                LOG.warning("本机扬声器未就绪")
                return None

    def cue(self, ticket, key):
        if key not in CUES:
            return
        path = available_cue(self.clips, key, self.voice, bundled=self.bundled)
        if path.is_file():
            with self.cv:
                p = self._play(ticket, path)
                if p is not None:
                    self.playing = p
                    # Fixed cues do not wait for the dynamic engine or block the controller.
                    def reap():
                        p.wait()
                        with self.cv:
                            if self.playing is p: self.playing = None
                            self.cv.notify_all()
                    threading.Thread(target=reap, name="pip-cue-player", daemon=True).start()

    def say(self, ticket, text):
        with self.cv:
            if self.synthesis_available and not self.closed and ticket == self.generation:
                self.pending = ticket, text
                self.cv.notify_all()
                return True
            return False

    def _run(self):
        try:
            self.synth.start()
            while True:
                with self.cv:
                    self.cv.wait_for(lambda: self.pending is not None or self.closed)
                    if self.closed:
                        break
                    ticket, text = self.pending
                    self.pending = None
                    self.processing = ticket
                try:
                    self._speak(ticket, text)
                finally:
                    with self.cv:
                        self.finish_thinking(ticket)  # Empty answer, failed render, or no player.
                        self.processing = None
                        self.cv.notify_all()
        except (OSError, ValueError, TimeoutError, EOFError):
            if not self.closed:
                LOG.warning("本地动态语音不可用；文字与预制表情仍可使用")
        finally:
            with self.cv:
                self.synthesis_available = False
                if self.pending:
                    self.finish_thinking(self.pending[0])
                    self.pending = None
                self.cv.notify_all()
            self.synth.stop()

    def _speak(self, ticket, text):
        # Synthesize one sentence ahead while the preceding WAV is playing.
        playing = None
        playing_path = None

        def finish():
            nonlocal playing, playing_path
            if playing is not None:
                playing.wait()
                with self.cv:
                    if self.playing is playing:
                        self.playing = None
                playing = None
            if playing_path is not None:
                playing_path.unlink(missing_ok=True)
                playing_path = None

        try:
            for part in sentences(text):
                with self.cv:
                    if self.closed or ticket != self.generation:
                        return
                try:
                    path = self.synth.render(part)
                except SentenceError:
                    LOG.warning("已跳过本次动态语音")
                    return
                try:
                    finish()
                    with self.cv:
                        if self.closed or ticket != self.generation:
                            return
                        playing_path = path.with_name("playing.wav")
                        path.replace(playing_path)
                        playing = self._play(ticket, playing_path)
                        if playing is None:
                            return
                        self.playing = playing
                finally:
                    path.unlink(missing_ok=True)
        finally:
            finish()

    def available(self):
        with self.cv: return self.synthesis_available and not self.closed

    def busy(self):
        with self.cv:
            return self.playing is not None or self.pending is not None or self.processing == self.generation

    def wait_quiet(self, timeout):
        with self.cv:
            return self.cv.wait_for(lambda: not self.busy(), timeout)

    def close(self):
        with self.cv:
            self.closed = True
            self.begin()
        if self.thread:
            self.synth.stop()
            self.thread.join()
            self.synth.cleanup()


def development_narrator(root, mode):
    setting = os.environ.get("X2_VOICE_PREVIEW")
    if mode != "dev" or setting not in ("cues", "1"):
        return None
    player = shutil.which("afplay" if sys.platform == "darwin" else "aplay")
    if not player:
        LOG.warning("本机没有可用的 WAV 播放器，已略过语音预览")
        return None
    config = Path(os.environ.get("X2_VOICE_CONFIG") or root / "data/voice/local.json")
    synth = PipeSynth(root, config) if setting == "1" else None
    return LocalNarrator(root / LOCAL_CLIPS, synth,
                         lambda p: subprocess.Popen([player, str(p)], stdout=subprocess.DEVNULL,
                                                    stderr=subprocess.DEVNULL),
                         voice=configured_voice(config) if config.is_file() else DEFAULT_VOICE,
                         bundled=root / BUNDLED_CLIPS)
