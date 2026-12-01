"""Pip's single-speaker Kokoro CPU renderer. The web process never imports sherpa."""
from pathlib import Path
import re
import wave

from .speech import KOKORO_PROFILE, digest

SOURCE_STYLES = ((43, "zf_076", .72), (38, "zf_071", .13), (75, "zm_041", .15))
VOICE_BYTES = 510 * 256 * 4
VECTOR_SHA = "a644114bb85840eab0bfc1e206b9f9fcc61d188773bc0fe1b029ab4055dec28e"


def _phrases(text):
    """Use the audition's question, exclamation and short lead-in beats on new text."""
    for part in re.findall(r"[^。！？!?\n]+[。！？!?]*", text):
        part = part.strip()
        if not any(c.isalnum() for c in part):
            continue
        head, comma, tail = part.partition("，")
        if comma and 3 <= len(head) <= 6 and len(tail.rstrip("。！？!?")) >= 4:
            yield head + comma, 1.09, .075
            part = tail.strip()
        if part.endswith(("?", "？")):
            yield part, 1.05, .17
        elif part.endswith(("!", "！")):
            yield part, 1.08, .16
        else:
            yield part, 1.06, .14


def _trim_edges(samples):
    import numpy as np

    x = np.asarray(samples, dtype=np.float32)
    n = x.size // 120 * 120
    if not n:
        return x
    power = np.mean(x[:n].reshape(-1, 120)**2, axis=1)
    active = np.flatnonzero(power > max(1e-6, power.max() * .0002))
    if active.size:
        x = x[max(0, active[0]*120-480):(active[-1]+1)*120+720].copy()
        fade = min(x.size // 2, 85)
        if fade:
            ramp = np.linspace(0, 1, fade, dtype=np.float32)
            x[:fade] *= ramp
            x[-fade:] *= ramp[::-1]
    return x


def _level(samples):
    import numpy as np

    n = samples.size // 960 * 960
    if not n:
        return samples
    means = np.mean(samples[:n].reshape(-1, 960)**2, axis=1)
    active = means[means > means.max() * .007]
    if not active.size:
        return samples
    return samples * min(.115 / np.sqrt(active.mean()), .94 / np.max(np.abs(samples)))


class KokoroBoy:
    name = "Kokoro v1.1-zh INT8 CPU (Pip Toon B)"

    def __init__(self, cfg):
        import sherpa_onnx as sh

        p = Path(cfg["pack"])
        voice = p / f"{KOKORO_PROFILE}.bin"
        if digest(voice) != VECTOR_SHA:
            raise ValueError("音色包与点点的小男孩声线不符，请用 pack_kokoro.py 重新提取")
        def paths(*names):
            return ",".join(str(p / n) for n in names)
        kokoro = sh.OfflineTtsKokoroModelConfig(
            model=paths("model.int8.onnx"), voices=str(voice), tokens=paths("tokens.txt"),
            lexicon=paths("lexicon-zh.txt", "lexicon-us-en.txt"))
        options = {} if cfg["threads"] is None else {"num_threads": cfg["threads"]}
        model = sh.OfflineTtsModelConfig(kokoro=kokoro, provider="cpu", **options)
        config = sh.OfflineTtsConfig(model=model, rule_fsts=paths("date-zh.fst", "phone-zh.fst", "number-zh.fst"))
        if not config.validate():
            raise ValueError("点点朗读模型不完整")
        self.tts = sh.OfflineTts(config)

    def write(self, text, path):
        import numpy as np

        parts = list(_phrases(text.replace("’", "'")))
        if not parts:
            raise ValueError("没有可朗读的文字")
        chunks = []
        for i, (part, speed, pause) in enumerate(parts):
            # The blended table is the sole speaker in the local pack.
            audio = self.tts.generate(part, sid=0, speed=speed)
            if audio.sample_rate != 24000:
                raise ValueError("点点语音需要 24 kHz")
            chunks.append(_trim_edges(audio.samples))
            if i + 1 < len(parts):
                chunks.append(np.zeros(round(24000 * pause), dtype=np.float32))
        samples = _level(np.concatenate(chunks))
        pcm = (np.clip(samples, -1, 1) * 32767).round().astype("<i2")
        with wave.open(str(path), "wb") as out:
            out.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            out.writeframes(pcm.tobytes())
