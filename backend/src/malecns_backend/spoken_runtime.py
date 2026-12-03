"""Opt-in host wiring: local microphone for development, paired audio-only media for X2."""
import shutil
import subprocess
import sys
import threading
import time

from malecns_lab.exhibit.speech import CUES, configured_voice, cue_path
from malecns_lab.exhibit.agent import VisitorAgent
from malecns_lab.exhibit.voice.lane import Speaker, host_stream
from .local_voice import LocalNarrator, PipeSynth
from .spoken_dialogue import Dialogue, LocalMicrophone
from .spoken_workers import LocalCompletion, Recognizer, load_dialogue



class PairedAudio:
    def __init__(self,app,speaker,dialog):
        self.app,self.speaker,self.dialog=app,speaker,dialog
        self.stop=threading.Event()
        self.thread=threading.Thread(target=self._run,daemon=True,name='pip-paired-audio')
        self.thread.start()

    def _run(self):
        while not self.stop.is_set():
            sid=self.app.audio_session()
            if sid:
                try:
                    with self.app.media.connection(sid,time.monotonic()+1.2) as sock:
                        host_stream(sock,self.speaker,self.dialog,self.stop,lambda:self.app.audio_session()==sid,
                                    thinking_ticket=self.dialog.server.voice.thinking_ticket)
                except (OSError,EOFError,ValueError,KeyError):pass
            self.stop.wait(2.)

    def close(self):
        self.stop.set();self.thread.join(4)


class SpokenRuntime:
    def __init__(self,server,root,config):
        cfg=load_dialogue(config)
        self.model=None
        clips=cfg['tts_config'].parent/'clips'
        voice = configured_voice(cfg['tts_config'])
        if any(not cue_path(clips,k,voice).is_file() for k in CUES):
            raise ValueError('缺少预制唤醒、表情或摸头台词，请先运行 voice -- prepare')
        previous_agent=server.agent
        real=server.app.mode=='real'
        if real and not server.app.pc2_client:raise ValueError('语音实机模式需要已配对的 PC2 媒体通道')
        speaker=Speaker() if real else None
        if real: play=speaker.play
        else:
            exe=shutil.which('afplay' if sys.platform=='darwin' else 'aplay')
            if not exe:raise ValueError('没有本机 WAV 播放器')
            def play(path):return subprocess.Popen([exe,str(path)])
        if 'model' in cfg:
            self.model=LocalCompletion(root,cfg)
            server.agent=VisitorAgent(local_model=self.model)
        elif not server.agent.cloud:
            raise ValueError('语音自由问答需要本地模型或已配置的点点问答提供方')
        self.narrator=server.voice=LocalNarrator(clips,
                                                PipeSynth(root,cfg['tts_config']),play,voice=voice)
        self.dialog=Dialogue(server,Recognizer(root,cfg))
        try:
            self.input=PairedAudio(server.app,speaker,self.dialog) if real else LocalMicrophone(root,cfg,self.dialog)
        except BaseException:
            self.dialog.close();self.narrator.close()
            if self.model:self.model.close()
            server.voice=None;server.agent=previous_agent
            raise

    def close(self):
        self.input.close()
        if self.model:self.model.close()
        self.dialog.close();self.narrator.close()
