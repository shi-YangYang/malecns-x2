#!/usr/bin/env python3
"""Air-gapped input WAVs -> chat-button/ASR -> Pip's real local model -> new WAVs. No robot or microphone."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import threading
import time
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'backend/src')]
from malecns_backend.chat_context import ContextStore
from malecns_backend.local_voice import LocalNarrator, PipeSynth
from malecns_backend.spoken_dialogue import Dialogue
from malecns_backend.spoken_workers import LocalCompletion, Recognizer, load_dialogue
from malecns_lab.exhibit.agent import VisitorAgent
from malecns_lab.exhibit.live import Unavailable
from malecns_lab.exhibit.speech import BUNDLED_CLIPS, configured_voice, wav_info
from malecns_lab.exhibit.voice.input import read_wav


class ReplayExhibit:
    mode='dev'
    def snapshot(self):
        return {'seq':0,'catalog':[],'current':None,'graph':None,'target_status':'offline','mode':'dev'}
    def spoken_permit(self, disconnected):
        from malecns_lab.exhibit.agent_drive import SpokenPermit
        return SpokenPermit(None, 0, 0., disconnected)  # No actuator in a file replay.
    def __getattr__(self,name):raise Unavailable('离线回放没有动作执行端')


class FilePlayback:
    def wait(self):return 0
    def terminate(self):pass


def verify_replay(record, output, *, turns=None, last=None):
    """Evaluate only after inference. Expectations are never passed to ASR or the model."""
    answers=[]
    for row in record['inputs']:
        replies=[e['text'] for e in row['events'] if e['event']=='reply']
        if replies:
            if not row['outputs']:raise ValueError('有回复但没有语音')
            for clip in row['outputs']:wav_info(output/clip['file'])
            answers.extend(replies)
    if turns is not None and len(answers)!=turns:
        raise ValueError(f'期望 {turns} 个语音问答，实际 {len(answers)} 个')
    if last is not None and (not answers or last not in answers[-1]):
        raise ValueError('最后一条回答没有接住预期的线索')
    return len(answers)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',type=Path,default=ROOT/'data/voice/dialogue.json')
    p.add_argument('--output',type=Path,required=True);p.add_argument('inputs',type=Path,nargs='+')
    p.add_argument('--expect-turns',type=int,help='只在回放后检查成功语音问答的轮数')
    p.add_argument('--expect-last',help='只在回放后检查最后一条回答是否含此线索')
    a=p.parse_args(); cfg=load_dialogue(a.config)
    if 'model' not in cfg:p.error('断网回放必须显式配置本地 GGUF；不会使用 .env 或云端')
    out=a.output.resolve();out.mkdir(parents=True,exist_ok=True)
    session={'inputs':[],'cloud':False,'source':'PCM WAV','inputs_are_transcripts':False}
    current={}; start=0;lock=threading.Lock()
    def event(kind,**fields):
        with lock:
            current['events'].append({'event':kind,'elapsed_s':round(time.monotonic()-start,3),**fields})
            print(kind,fields.get('text',''),flush=True)
    def sink(path):
        target=out/f"input-{len(session['inputs'])}-clip-{len(current['outputs'])+1}.wav"
        shutil.copyfile(path,target)
        with lock:
            current['outputs'].append({'file':target.name,'audio_s':wav_info(target),
                                       'ready_s':round(time.monotonic()-start,3)})
        return FilePlayback()
    llm=LocalCompletion(ROOT,cfg)
    synth=PipeSynth(ROOT,cfg['tts_config'])
    voice=LocalNarrator(cfg['tts_config'].parent/'clips',synth,sink,
                        voice=configured_voice(cfg['tts_config']),bundled=ROOT/BUNDLED_CLIPS)
    server=SimpleNamespace(app=ReplayExhibit(),chat_contexts=ContextStore(),voice=voice,
                           agent=VisitorAgent(local_model=llm))
    dialog=Dialogue(server,Recognizer(ROOT,cfg),on_event=event)
    dialog.linked()
    grant=None
    stopped=threading.Event()
    def heartbeat():
        while not stopped.wait(1):
            if grant: dialog.command({'op':'renew','id':grant})
    keeper=threading.Thread(target=heartbeat,daemon=True);keeper.start()
    try:
        for file in a.inputs:
            current={'file':file.name,'events':[],'outputs':[]};session['inputs'].append(current)
            start=time.monotonic()
            # Each input file is a new, explicit visitor tap, not automatic listening.
            grant=dialog.command({'op':'prepare',**({'previous':grant} if grant else {})})['id']
            dialog.command({'op':'start','id':grant,'language':'zh'})
            deadline=time.monotonic()+10
            while dialog.capture_ticket()!=grant:
                if time.monotonic()>=deadline:raise RuntimeError('唤醒应声未结束')
                time.sleep(.04)
            data=read_wav(file)+bytes(24000)
            for offset in range(0,len(data),2560):dialog.feed(data[offset:offset+2560],ticket=grant)
            if not dialog.wait_input(150):raise RuntimeError('语音输入回合超时')
            deadline=time.monotonic()+300
            while voice.busy():
                if time.monotonic()>deadline: raise RuntimeError('语音合成超时')
                dialog.feed(bytes(2560),ticket=grant);time.sleep(.1)
            time.sleep(.34)
            if any(e['event']=='error' for e in current['events']):raise RuntimeError('离线回合失败')
            if any(e['event'] in ('awake','reply') for e in current['events']) and not current['outputs']:
                raise RuntimeError('没有生成或准备好对应音频')
            (out/'result.json').write_text(json.dumps(session,ensure_ascii=False,indent=2)+'\n')
        count=verify_replay(session,out,turns=a.expect_turns,last=a.expect_last)
        print(f'{count} 个语音问答；记录：{out / "result.json"}',flush=True)
    finally:
        stopped.set();keeper.join();dialog.close();voice.close();llm.close()


if __name__=='__main__':main()
