"""Optional offline recognition/generation in private pipes, never in the HTTP process."""
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import threading

from malecns_lab.exhibit.agent_provider import ProviderError
from malecns_lab.exhibit.speech_engine import offline_env


def load_dialogue(path, *, asr_only=False):
    path=Path(path).expanduser().resolve()
    cfg=json.loads(path.read_text())
    def local(k):
        v=cfg[k]
        if not isinstance(v,str) or not v or '://' in v: raise ValueError(f'需要本地路径：{k}')
        p=(path.parent/Path(v).expanduser()).absolute()
        if not p.exists(): raise ValueError(f'缺少本地文件：{k}')
        return p
    out={k:local(k) for k in ('asr_python','asr_model')}
    if not asr_only: out['tts_config']=local('tts_config')
    out['asr_language']=cfg.get('asr_language','zh')
    if out['asr_language'] not in ('zh','auto'):raise ValueError('asr_language 须为 zh 或 auto')
    if not asr_only and cfg.get('model') is not None: out.update({k:local(k) for k in ('node','binding','model')})
    return out


class PrivateWorker:
    def __init__(self,args):
        self.args=list(map(str,args))
        self.proc=None
        self.io=threading.Lock()
        self.state=threading.Lock()
        self.closed=False

    def _read(self,p):
        if not select.select([p.stdout],[],[],90)[0]: raise TimeoutError('本地语音工作进程超时')
        data=p.stdout.readline(262145)
        if not data.endswith(b'\n') or len(data)>262144: raise ValueError('本地语音工作进程中断')
        reply=json.loads(data)
        if not isinstance(reply,dict) or 'error' in reply: raise ValueError('本地模型没有返回结果')
        return reply

    def request(self,data=None):
        with self.io:
            with self.state:
                if self.closed: raise OSError('工作进程已关闭')
                new=self.proc is None
                if new:
                    env={k:v for k,v in os.environ.items() if k in ('HOME','PATH','TMPDIR','LANG','LC_ALL','MPLCONFIGDIR','NUMBA_CACHE_DIR')}
                    self.proc=subprocess.Popen(self.args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,env={**env,**offline_env()},start_new_session=True)
                p=self.proc
            try:
                if new and self._read(p).get('ready') is not True: raise ValueError('模型没有就绪')
                if data is None: return  # Load weights once, without transcribing synthetic silence.
                p.stdin.write(data); p.stdin.flush()
                return self._read(p)['text']
            except (OSError,ValueError,KeyError):
                self._kill(p)
                raise

    def _kill(self,p):
        with self.state:
            if self.proc is not p: return
            self.proc=None
        if p.poll() is None: p.kill()
        p.wait()
        p.stdin.close(); p.stdout.close()

    def close(self):
        with self.state:
            self.closed=True
            p=self.proc
        if p: self._kill(p)


class Recognizer(PrivateWorker):
    def __init__(self,root,cfg):
        super().__init__([cfg['asr_python'],'-B',root/'scripts/voice/asr.py',cfg['asr_model'],cfg['asr_language']])

    def transcribe(self,pcm):
        return self.request(struct.pack('!I',len(pcm))+pcm)


class LocalCompletion(PrivateWorker):
    def __init__(self,root,cfg):
        super().__init__([cfg['node'],root/'scripts/voice/model.mjs',cfg['binding'],cfg['model']])

    def answer(self,system,visitor,on_text=None):
        try:
            # Facts/history remain untrusted visitor data, never a system or tool message.
            body=dict(visitor)
            if 'conversation' in body:
                mem=body['conversation']
                body['conversation']={'summary':str(mem.get('summary',''))[-900:],
                    'recent':[{'role':m['role'],'content':m['content'][-700:]} for m in mem.get('recent',[])[-6:]]}
            result=self.request((json.dumps({'system':system,'visitor':body},ensure_ascii=False)+'\n').encode())
            if not isinstance(result,str) or not result.strip(): raise ValueError()
        except (OSError,ValueError,KeyError) as exc:
            raise ProviderError('local_model_unavailable') from exc
        if on_text: on_text(result)
        return result
