"""Local CPU synthesis only. The numerical dependencies are never imported by the web server."""
import gc
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from .speech import CHECKPOINT_SHA, REFERENCE_SHA, REFERENCE_TEXT, VOICE, digest, wav_info


def offline_env(threads=None):
    env = dict(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_DATASETS_OFFLINE="1",
               HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1", CUDA_VISIBLE_DEVICES="-1",
               PYTHONDONTWRITEBYTECODE="1")
    if threads is not None:
        for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
            env[key] = str(threads)
    return env


class NativeGentle:
    name = "CosyVoice3 native FP32 CPU"

    def __init__(self, cfg):
        import json
        pack, source = cfg["pack"], cfg["source"]
        folder = "models/Fun-CosyVoice3-0.5B-2512"
        model = pack / folder
        self.ref = pack / "references/gentle_N10.wav"
        manifest = json.loads((pack / "manifest.json").read_text(encoding="utf-8-sig"))
        gentle, opts = manifest["styles"]["gentle"], manifest["inference"]
        if (manifest["base_model_dir"], gentle["candidate"], gentle["llm_checkpoint"],
            gentle["reference_text"], gentle["reference_audio"]) != (
                folder, "C3", folder + "/llm.pt", REFERENCE_TEXT, "references/gentle_N10.wav"):
            raise ValueError("不是选定的温柔版 C3/N10 配方")
        required = ("cosyvoice3.yaml", "flow.pt", "hift.pt", "speech_tokenizer_v3.onnx", "campplus.onnx",
                    "CosyVoice-BlankEN/config.json", "CosyVoice-BlankEN/model.safetensors")
        if not (source / "cosyvoice/cli/cosyvoice.py").is_file() or not all((model / n).is_file() for n in required):
            raise ValueError("本地引擎或权重不完整，不会下载")
        if digest(self.ref) != REFERENCE_SHA or digest(model / "llm.pt") != CHECKPOINT_SHA:
            raise ValueError("温柔版参考音频或权重校验不符")
        sys.path.insert(0, str(source))
        sys.path.append(str(source / "third_party/Matcha-TTS"))
        import torch
        from cosyvoice.cli.cosyvoice import AutoModel
        from cosyvoice.utils.common import set_all_random_seed
        if cfg["threads"] is not None:
            torch.set_num_threads(cfg["threads"])
        self.torch, self.seed = torch, set_all_random_seed
        self.model = AutoModel(model_dir=str(model), fp16=False, load_trt=False, load_vllm=False)
        self.model.model.llm.eval()
        self.prompt = opts["prompt_prefix"] + REFERENCE_TEXT
        self.seed_value = opts["seed"]
        with torch.inference_mode():
            self.seed(self.seed_value)
            prompt = self.model.frontend.text_normalize(self.prompt, split=False, text_frontend=True)
            self.model.add_zero_shot_spk(prompt, str(self.ref), VOICE)
        # The prompt is fixed for the entire exhibit; no need to keep its ONNX encoders resident.
        del self.model.frontend.speech_tokenizer_session, self.model.frontend.campplus_session
        gc.collect()

    def write(self, text, path):
        import numpy as np
        import soundfile as sf
        with self.torch.inference_mode():
            self.seed(self.seed_value)
            chunks = [x["tts_speech"].detach().float().cpu().numpy().ravel()
                      for x in self.model.inference_zero_shot(text, self.prompt, str(self.ref),
                          zero_shot_spk_id=VOICE, stream=False, speed=1.0, text_frontend=True)]
        if not chunks:
            raise ValueError("引擎没有返回音频")
        audio = np.concatenate(chunks)
        if not np.isfinite(audio).all():
            raise ValueError("无效音频")
        peak = float(np.max(np.abs(audio)))
        sf.write(path, audio * min(1.0, .98 / max(peak, 1e-8)),
                 self.model.sample_rate, subtype="PCM_16", format="WAV")


class RapidGentle:
    """Adapter for an already installed rs-tts-offline. No default speaker fallback."""
    name = "RapidSpeech GGUF CPU (local CLI)"

    def __init__(self, cfg):
        self.cfg = cfg
        if digest(cfg["reference"]) != REFERENCE_SHA:
            raise ValueError("不是温柔版 N10 参考音频")
        if not os.access(cfg["binary"], os.X_OK):
            raise ValueError("本地 rs-tts-offline 不可执行")
        self.cache = tempfile.TemporaryDirectory(prefix="pip-gguf-voice-")
        self.voice = Path(self.cache.name) / "N10.gguf"

    def write(self, text, path):
        c = self.cfg
        if self.voice.is_file():
            reference = ["--voice", str(self.voice)]
        else:
            reference = ["--ref", str(c["reference"]), "--ref-text", REFERENCE_TEXT,
                         "--speech-tokenizer", str(c["speech_tokenizer"]), "--campplus", str(c["campplus"]),
                         "--save-voice", str(self.voice)]
        thread_args = [] if c["threads"] is None else ["--threads", str(c["threads"])]
        try:
            subprocess.run([str(c["binary"]), "-m", str(c["model"]), *reference,
                            "--seed", "42", "--gpu", "false", *thread_args,
                            "-t", text, "-o", str(path)], check=True, timeout=120, stdout=sys.stderr)
        except (OSError, subprocess.SubprocessError):
            self.voice.unlink(missing_ok=True)
            raise



def open_engine(cfg):
    os.environ.update(offline_env(cfg["threads"]))
    if cfg["backend"] == "kokoro":
        from .speech_kokoro import KokoroBoy
        return KokoroBoy(cfg)
    if cfg["backend"] == "rapid":
        return RapidGentle(cfg)
    if (cfg["pack"] / "compact.json").is_file():
        from .speech_compact import CompactGentle
        return CompactGentle(cfg)
    return NativeGentle(cfg)


def render(engine, text, dest):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=".speech-", dir=dest.parent) as scratch:
        wav = Path(scratch) / "speech.wav"
        engine.write(text, wav)
        duration = wav_info(wav)
        os.replace(wav, dest)
    elapsed = time.monotonic() - start
    return {"wav": str(dest), "audio_s": duration, "file_ready_s": round(elapsed, 3),
            "rtf": round(elapsed / duration, 3)}
