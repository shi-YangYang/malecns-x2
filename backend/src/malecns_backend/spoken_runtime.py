"""Opt-in host wiring: local microphone for development, paired audio-only media for X2."""
import shutil
import subprocess
import sys
import threading
import time

from malecns_lab.exhibit.speech import BUNDLED_CLIPS, CUES, available_cue, configured_voice
from malecns_lab.exhibit.agent import VisitorAgent
from malecns_lab.exhibit.voice.lane import host_stream
from .native_voice import NativeNarrator
from .local_voice import LocalNarrator, PipeSynth
from .spoken_dialogue import Dialogue, LocalMicrophone
from .spoken_workers import LocalCompletion, Recognizer, load_dialogue



class PairedAudio:
    def __init__(self,app,speaker,dialog):
        self.app,self.speaker,self.dialog=app,speaker,dialog
        self.stop=threading.Event()
        self.thread=threading.Thread(target=self._run,daemon=True,name='pip-paired-audio')
        self.thread.start()

    def face_ok(self, sid):
        if not sid:return False
        a=self.app
        with a.cv:
            if sid!=a.state["session"] or a.active or a.change or a.state.get("face_busy") or a.state["halted"]:
                return False
            link=a._robot_frame()
            return bool(link and link.get("ready") and a._free_body_idle(link))

    def _run(self):
        while not self.stop.is_set():
            sid=self.app.audio_session()
            # This is the already paired media port, not a control connection.
            # The touch display can converse without opening the player controls.
            try:
                with self.app.media.connection(sid,time.monotonic()+1.2) as sock:
                    host_stream(sock,self.speaker,self.dialog,self.stop,lambda:self.app.audio_session()==sid,
                                native=True, face_ok=lambda:self.face_ok(sid), language=lambda:self.app.speech_language,
                                thinking_ticket=self.speaker.thinking_ticket, on_head_touch=self.app.energy.head_touch)
            except (OSError,EOFError,ValueError,KeyError):pass
            self.stop.wait(2.)

    def close(self):
        self.stop.set();self.thread.join(4)


class SpokenRuntime:
    def __init__(self,server,root,config):
        real=server.app.mode=='real'
        cfg=load_dialogue(config, asr_only=real)
        self.model=None
        previous_agent=server.agent
        if real and not server.app.pc2_client:raise ValueError('语音实机模式需要已配对的 PC2 媒体通道')
        if not real:
            clips=cfg['tts_config'].parent/'clips'
            bundled=root/BUNDLED_CLIPS
            voice=configured_voice(cfg['tts_config'])
            if any(not available_cue(clips,k,voice,bundled=bundled).is_file() for k in CUES):
                raise ValueError('缺少预制唤醒、表情或摸头台词，请先运行 voice -- prepare')
            exe=shutil.which('afplay' if sys.platform=='darwin' else 'aplay')
            if not exe:raise ValueError('没有本机 WAV 播放器')
            def play(path):return subprocess.Popen([exe,str(path)])
        if 'model' in cfg:
            self.model=LocalCompletion(root,cfg)
            server.agent=VisitorAgent(local_model=self.model, read_position=previous_agent.read_position,
                                      energy=previous_agent.energy)
        elif not server.agent.cloud:
            raise ValueError('请先为 X 配置问答服务' if real else '语音自由问答需要本地模型或已配置的 X 问答提供方')
        self.narrator=server.voice=(NativeNarrator() if real else
            LocalNarrator(clips,PipeSynth(root,cfg['tts_config']),play,voice=voice,bundled=bundled))
        asr=Recognizer(root,cfg)
        self.server=server
        self.dialog=Dialogue(server,asr,playback_guarded=real)
        try:
            if real: asr.request()  # Load weights only; no PCM and no inference.
            self.input=PairedAudio(server.app,self.narrator,self.dialog) if real else LocalMicrophone(root,cfg,self.dialog)
            server.voice_input=self.dialog
        except BaseException:
            self.dialog.close();self.narrator.close()
            if self.model:self.model.close()
            server.voice=None;server.agent=previous_agent
            raise

    def close(self):
        self.server.voice_input=None
        self.dialog.disconnect()
        self.input.close()
        if self.model:self.model.close()
        self.dialog.close();self.narrator.close()
