"""16 kHz mono PCM, acoustic turn boundaries and the visitor's wake window."""
from array import array
from collections import deque
from pathlib import Path
import re
import sys
import wave

RATE, FRAME = 16000, 640  # 20 ms at signed 16-bit mono.
_HELLO = r'你\s*好'
_PIP = r'[点點][\s，,、]*[点點]'
_WAKE = re.compile(rf'^\s*{_HELLO}[\s，,、。.!！]*{_PIP}(?=$|[^A-Za-z0-9])')
_SHORT_WAKE = re.compile(rf'\s*(?:{_HELLO}|{_PIP})[\s，,、。.!！:：?？]*')
_GAP = re.compile(r'^[\s，,、。.!！:：?？]+')
_NONWORD = re.compile(r'[^\w\u3400-\u9fff]+')


def peel_wake(text):
    # A short call wakes on its own, not inside ordinary speech like 你好看 or 点点头.
    if _SHORT_WAKE.fullmatch(text):
        return True, ''
    m = _WAKE.match(text)
    return (True, _GAP.sub('', text[m.end():]).strip()) if m else (False, text.strip())


def samples(data):
    a = array('h')
    a.frombytes(data)
    if sys.byteorder != 'little':
        a.byteswap()
    return a


def pcm(values):
    a = array('h', values)
    if sys.byteorder != 'little':
        a.byteswap()
    return a.tobytes()


def mono16(data, rate, channels=1, channel=0):
    """Average over intervals when downsampling; never mix in an echo reference."""
    if (rate not in (16000, 24000, 32000, 44100, 48000) or not 1 <= channels <= 16
        or not 0 <= channel < channels or len(data) % (2*channels)):
        raise ValueError('unsupported PCM format')
    if channels == 1 and rate == RATE:
        return bytes(data)
    x = samples(data)[channel::channels]
    if rate == RATE:
        return pcm(x)
    return pcm(sum(x[(i*rate)//RATE:((i+1)*rate)//RATE]) //
               (((i+1)*rate)//RATE-(i*rate)//RATE) for i in range(len(x)*RATE//rate))


def capture_pcm(msg):
    mic, ref, info = msg.mic_channels, msg.ref_channels, msg.info
    if (mic < 1 or ref < 0 or mic+ref > 16 or info.channels not in (0, mic, mic+ref)
        or info.sample_format.lower().replace('_', '') not in ('', 's16le')
        or info.coding_format.lower() not in ('','pcm','raw') or len(msg.data.data) > 192000):
        raise ValueError('invalid AimDK microphone block')
    return mono16(bytes(msg.data.data), info.sample_rate, mic+ref)


def read_wav(path):
    with wave.open(str(Path(path)), 'rb') as f:
        if f.getsampwidth()!=2 or f.getcomptype()!='NONE' or f.getnframes()>f.getframerate()*120:
            raise ValueError('expected a PCM16 WAV of at most two minutes')
        return mono16(f.readframes(f.getnframes()), f.getframerate(), f.getnchannels())


def write_wav(path, data):
    with wave.open(str(path), 'wb') as f:
        f.setparams((1,2,RATE,0,'NONE','not compressed'))
        f.writeframes(data)


class Segmenter:
    """Bounded VAD with pre-roll, release silence and overflow rejection."""
    def __init__(self, threshold=180):
        self.threshold = threshold
        self.clear()

    def clear(self):
        # Keep the quiet greeting before a louder name; this adds no end-of-turn wait.
        self.pre = deque(maxlen=50)  # 1 second of 20 ms frames, in memory only.
        self.data, self.tail = bytearray(), bytearray()
        self.loud = self.quiet = 0
        self.overflow = False

    def feed(self, data):
        result = []
        self.tail.extend(data)
        while len(self.tail)>=FRAME:
            frame = bytes(self.tail[:FRAME]); del self.tail[:FRAME]
            loud = sum(v*v for v in samples(frame)) >= self.threshold**2 * (FRAME//2)
            self.quiet = 0 if loud else self.quiet+1
            if self.overflow:
                if self.quiet >= 28: self.overflow=False; self.pre.clear()
                continue
            if self.data:
                self.data.extend(frame)
                self.loud += int(loud)
                if len(self.data) > 20*RATE*2:
                    self.data.clear(); self.pre.clear(); self.loud=0; self.overflow=True
                elif self.quiet >= 28:
                    if self.loud >= 9: result.append(bytes(self.data))
                    self.data.clear(); self.pre.clear(); self.loud=0
            else:
                self.pre.append(frame)
                self.loud = self.loud+1 if loud else 0
                if self.loud >= 2:
                    self.data.extend(b''.join(self.pre)); self.pre.clear()
        return result


def meaningful(text):
    return isinstance(text,str) and bool(_NONWORD.sub('',text))
