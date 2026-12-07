"""The exhibit's fixed voice identity, cue lines and local WAV contract."""
from array import array
import hashlib
import json
from pathlib import Path
import re
import sys
import wave

from .face_catalog import LIBRARY

BUNDLED_CLIPS = Path("assets/voice/clips")
LOCAL_CLIPS = Path("data/voice/clips")

VOICE = "feiyu-gentle-C3-N10"
KOKORO_PROFILE = "pip_toon_b_v1"
DEFAULT_VOICE = f"kokoro-v1.1-zh-int8-{KOKORO_PROFILE}"
REFERENCE_SHA = "d6f6365b66bc14f26def0f281beb2bd1db6392b76150b990603d04e34e364356"
CHECKPOINT_SHA = "69f43bd545131c30e98947fb360ea8b4dc9916d8e83dded7757c7ea4f5a24970"
REFERENCE_TEXT = "我刚刚把桌子收拾了一下，也给自己倒了一杯温水。现在可以坐下来，安安静静地听你说话了。"
CUES = {
    "wake": "我在，你想聊什么？",
    **{f.key: f.cue for f in LIBRARY},
    "head_touch": "嘿嘿，你摸到我的小脑袋啦。",
}


EN_CUES = {"wake":"I'm here. What would you like to ask?", **{f.key:f.cue_en for f in LIBRARY},
           "head_touch":"Hee hee, that tickles my little head!"}

def cue_text(key, language):
    return (EN_CUES if language == "en" else CUES)[key]


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def sentences(text, limit=100):
    """Local playback goes sentence by sentence; never send raw markup tokens to TTS."""
    if not isinstance(text, str):
        raise ValueError("需要文字")
    clean = re.sub(r"<\|[^<>]*\|>", "", text).strip()
    for item in re.findall(r"[^。！？!?\n]+[。！？!?]?|[^\s]", clean):
        item = item.strip()
        while item:
            end = min(len(item), limit)
            if end < len(item):
                parts = list(re.finditer(r"[，、；,;\s]", item[:end]))
                if parts and parts[-1].end() >= end // 2:
                    end = parts[-1].end()
            piece, item = item[:end].strip(), item[end:].strip()
            if any(c.isalnum() for c in piece):
                yield piece


def wav_info(path):
    """Accept only complete, non-silent 24 kHz mono signed PCM returned by our engine."""
    with wave.open(str(path), "rb") as f:
        rate, count = f.getframerate(), f.getnframes()
        if (f.getnchannels(), f.getsampwidth(), rate, f.getcomptype()) != (1, 2, 24000, "NONE"):
            raise ValueError("需要 24 kHz 单声道 PCM16 WAV")
        if not rate // 10 <= count <= rate * 180:
            raise ValueError("音频长度异常")
        raw = f.readframes(count)
    samples = array("h")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    if len(samples) != count or max(abs(x) for x in samples) < 4:
        raise ValueError("音频不完整或无声")
    return round(count / rate, 4)


def backend_voice(backend):
    if backend == "kokoro":
        return DEFAULT_VOICE
    if backend in ("native", "rapid"):
        return VOICE
    raise ValueError("backend 必须为 kokoro、native 或 rapid")


def configured_voice(path):
    # Cached cues can be played without a numerical runtime or installed weights.
    with Path(path).open(encoding="utf-8") as f:
        return backend_voice(json.load(f).get("backend", "native"))


def cue_path(directory, key, voice=DEFAULT_VOICE):
    # Ties cached speech to both the selected voice and the current caption.
    caption = CUES[key]
    tag = hashlib.sha256((voice + "\n" + caption).encode()).hexdigest()[:12]
    return Path(directory) / f"{key}-{tag}.wav"


def available_cue(directory, key, voice=DEFAULT_VOICE, *, bundled=None):
    """Read a matching local clip first. Never change where cue_path writes."""
    local = cue_path(directory, key, voice)
    if bundled is not None and not local.is_file():
        shipped = Path(bundled) / local.name
        if shipped.is_file():
            return shipped
    return local


def read_config(path):
    path = Path(path).expanduser().resolve()
    with path.open(encoding="utf-8") as f:
        cfg = json.load(f)
    backend = cfg.get("backend", "native")
    backend_voice(backend)
    threads = cfg.get("threads")
    if threads is not None and (type(threads) is not int or threads < 1):
        raise ValueError("threads 若显式指定，必须为正整数")
    keys = {"kokoro": ("python", "pack"), "native": ("python", "pack", "source"),
            "rapid": ("binary", "model", "reference", "speech_tokenizer", "campplus")}[backend]
    def local(key):
        value = cfg.get(key)
        if not isinstance(value, str) or not value or "://" in value:
            raise ValueError(f"缺少本地路径：{key}")
        p = path.parent / Path(value).expanduser()
        if not p.exists():
            raise FileNotFoundError(f"缺少本地资源：{p}")
        # A venv interpreter is a symlink; resolving it would discard the venv.
        return p.absolute() if key == "python" else p.resolve()
    return {"backend": backend, "threads": threads, **{k: local(k) for k in keys}}
