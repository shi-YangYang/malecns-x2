#!/usr/bin/env python3
"""Local Whisper worker: PCM frames in, UTF-8 transcription out. No transcript hints from callers."""
import json
import os
from pathlib import Path
import struct
import sys


def main():
    from faster_whisper import WhisperModel
    import numpy as np
    model = Path(sys.argv[1])
    language = {'zh':'zh','auto':None}[sys.argv[2]]
    if not model.is_dir() or not (model/'model.bin').is_file() or not (model/'tokenizer.json').is_file():
        raise ValueError('missing local Whisper files')
    m=WhisperModel(str(model), device='cpu', compute_type='int8', local_files_only=True)
    print('{"ready":true}',flush=True)
    stream=sys.stdin.buffer
    while header:=stream.read(4):
        n,=struct.unpack('!I',header)
        if not 0<n<=16000*2*21 or n%2: raise ValueError('invalid PCM length')
        data=stream.read(n)
        if len(data)!=n: return
        segs,_=m.transcribe(np.frombuffer(data,dtype='<i2').astype(np.float32)/32768,
            language=language,beam_size=2,temperature=0,condition_on_previous_text=False,
            initial_prompt='果蝇展览。X、阿刚、阿城、脑机赛车、复眼、触角、神经元和脑区。')
        text=''.join(s.text.strip() for s in segs if s.no_speech_prob < .85 and s.avg_logprob > -1.3)
        print(json.dumps({'text':text},ensure_ascii=False),flush=True)


if __name__=='__main__':
    os.environ.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', TRANSFORMERS_OFFLINE='1')
    main()
