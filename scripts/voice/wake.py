"""Acoustic wake gate. Its private pipe returns a classification, never a command."""
import json
from pathlib import Path
import struct
import sys


class WakeSpotter:
    def __init__(self, model):
        import sherpa_onnx
        model = Path(model)
        weights = {k: str(model / f'{k}-epoch-12-avg-2-chunk-16-left-64.int8.onnx')
                   for k in ('encoder', 'decoder', 'joiner')}
        self.engine = sherpa_onnx.KeywordSpotter(
            **weights, tokens=str(model / 'tokens.txt'),
            keywords_file=str(Path(__file__).with_name('wake-zh.txt')),
            provider='cpu', num_threads=1, keywords_score=1.3, keywords_threshold=.18)

    def detect(self, pcm):
        import numpy as np
        rate = 16000
        wave = np.frombuffer(pcm, '<i2').astype(np.float32) / 32768
        # Give tight VAD clips the same leading context as a continuous microphone.
        audio = np.concatenate((np.zeros(5120, np.float32), wave, np.zeros(12800, np.float32)))
        tiles = audio[:audio.size // 320 * 320].reshape(-1, 320)
        rms = np.sqrt((tiles * tiles).mean(axis=1))
        # Measure the word's position against speech, not the (variable) VAD pre-roll.
        active = np.flatnonzero(rms >= max(.004, .06 * float(rms.max())))
        if not active.size:
            return ''
        onset, end = active[0] * .02, (active[-1] + 1) * .02
        engine = self.engine
        stream = engine.create_stream()
        stream.accept_waveform(rate, audio)
        stream.input_finished()
        hits = []
        while engine.is_ready(stream):
            engine.decode_stream(stream)
            # sherpa consumes each hit when read. Get its name and timestamps together.
            result = engine.keyword_spotter.get_result(stream)
            if result.keyword and len(result.timestamps):
                hits.append((result.keyword, result.timestamps[0], result.timestamps[-1]))
        if not hits or abs(hits[0][1] - onset) > .22:
            return ''
        keys = [hit[0] for hit in hits]
        full = (keys[:2] == ['hello', 'name'] and hits[1][1] - hits[0][2] < .58)
        last = 1 if full else 0
        # Short words only count on their own, not inside 你好看 / 点点头 / 一点点.
        # A trailing syllable such as 吗 must not turn a short prefix into a greeting.
        tail_limit = .29 if full else .245
        if len(hits) == last + 1 and -.10 <= end - hits[last][2] <= tail_limit:
            return 'wake'
        # A full salutation at the front may introduce a question. Whisper must
        # independently confirm the complete prefix before any visitor intent runs.
        return 'verify' if full else ''


def main():
    spotter = WakeSpotter(sys.argv[1])
    print('{"ready":true}', flush=True)
    pipe = sys.stdin.buffer
    while header := pipe.read(4):
        size, = struct.unpack('!I', header)
        if not 0 < size <= 21 * 32000 or size % 2:
            raise ValueError('invalid wake audio length')
        audio = pipe.read(size)
        if len(audio) != size:
            return
        print(json.dumps({'text': spotter.detect(audio)}), flush=True)


if __name__ == '__main__':
    main()
