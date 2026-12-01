"""Export/load a fixed C3/N10 voice without reference-audio encoders or bootstrap weights."""
from io import StringIO
import json
from pathlib import Path
import shutil
import sys
import tempfile

from .speech import CHECKPOINT_SHA, REFERENCE_SHA, VOICE, digest
from .speech_engine import NativeGentle

FORMAT = "pip-gentle-native-v1"
PROFILE = "voice/gentle-c3-n10.safetensors"
BASE = "models/Fun-CosyVoice3-0.5B-2512"
TOKENIZER = "CosyVoice-BlankEN"
WEIGHTS = {
    "llm.pt": CHECKPOINT_SHA,
    "flow.pt": "a6fab32a7825e5b0bc855ddd948f8db9370b0a786fbc249caa4595e95b608e4b",
    "hift.pt": "b279d7641eb97ae55b3b540cfba4f953c26492a2df758328a89a4d007ab87a65",
    "cosyvoice3.yaml": "f5a6b2c6f05139d0f18861a1fe506f751e787026b77c05f7e8fef9f8a4405965",
}
FILES = (*WEIGHTS, *(f"{TOKENIZER}/{f}" for f in (
    "config.json", "merges.txt", "vocab.json", "tokenizer_config.json", "generation_config.json")))
TENSORS = {"prompt_text", "prompt_text_len", "llm_prompt_speech_token", "llm_prompt_speech_token_len",
           "flow_prompt_speech_token", "flow_prompt_speech_token_len", "prompt_speech_feat",
           "prompt_speech_feat_len", "llm_embedding", "flow_embedding"}


def extract(cfg, dest):
    from safetensors.torch import save_file

    dest, pack = Path(dest).resolve(), cfg["pack"].resolve()
    if dest.exists() or pack in dest.parents:
        raise ValueError("请使用原包以外尚不存在的输出目录")
    engine = NativeGentle(cfg)  # Validates the source reference, checkpoint and C3 recipe before extraction.
    features = engine.model.frontend.spk2info[VOICE]
    if set(features) != TENSORS:
        raise ValueError("当前引擎的音色特征格式不匹配")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".extract-gentle-") as tmp:
        stage = Path(tmp) / "pack"
        profile = stage / PROFILE
        profile.parent.mkdir(parents=True)
        # Make aliases independent in the portable file, without casting or quantizing.
        save_file({k: t.detach().cpu().contiguous().clone() for k, t in features.items()}, str(profile),
                  metadata={"voice": VOICE, "reference_sha256": REFERENCE_SHA})
        hashes = {}
        for name in FILES:
            target = stage / "base" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(pack / BASE / name, target)
            hashes[name] = digest(target)
            if name in WEIGHTS and hashes[name] != WEIGHTS[name]:
                raise ValueError(f"原模型校验失败：{name}")
        for name in ("NOTICE.md", "COPYRIGHT.md"):
            shutil.copyfile(pack / name, stage / name)
        shutil.copytree(pack / "licenses", stage / "licenses")
        shutil.copyfile(pack / BASE / "README.md", stage / "base" / "README.md")
        manifest = {"format": FORMAT, "voice": VOICE, "reference_sha256": REFERENCE_SHA,
                    "profile_sha256": digest(profile), "base_files": hashes, "seed": engine.seed_value,
                    "prompt": engine.prompt, "normalizer": engine.model.frontend.text_frontend}
        (stage / "compact.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        stage.rename(dest)
    return {"pack": str(dest), "profile_bytes": (dest / PROFILE).stat().st_size,
            "pack_bytes": sum(p.stat().st_size for p in dest.rglob("*") if p.is_file())}


def qwen_from_config(pretrain_path):
    """C3's llm.pt strictly loads every parameter; no second Qwen checkpoint is needed."""
    import torch
    from cosyvoice.llm.llm import Qwen2Encoder
    from transformers import AutoModelForCausalLM, Qwen2Config

    class Encoder(Qwen2Encoder):
        def __init__(self):
            torch.nn.Module.__init__(self)
            config = Qwen2Config.from_pretrained(pretrain_path, local_files_only=True)
            self.model = AutoModelForCausalLM.from_config(config, torch_dtype=torch.float32)
    return Encoder()


def fixed_frontend(configs, features, normalizer, source):
    import inflect
    import torch
    from cosyvoice.cli.frontend import CosyVoiceFrontEnd

    class FrontEnd(CosyVoiceFrontEnd):
        def __init__(self):
            # Reuse upstream text normalization/tokenization, never construct the audio encoders.
            self.device = torch.device("cpu")
            self.tokenizer = configs["get_tokenizer"]()
            self.allowed_special = configs["allowed_special"]
            self.spk2info = {VOICE: features}
            self.inflect_parser = inflect.engine()
            self.text_frontend = normalizer
            if normalizer == "wetext":
                from wetext import Normalizer
                self.zh_tn_model, self.en_tn_model = Normalizer(remove_erhua=False), Normalizer()
            elif normalizer == "ttsfrd":
                import ttsfrd
                self.frd = ttsfrd.TtsFrontendEngine()
                if not self.frd.initialize(str(source / "pretrained_models/CosyVoice-ttsfrd/resource")):
                    raise ValueError("缺少导出时使用的 ttsfrd 资源")
                self.frd.set_lang_type("pinyinvg")
            elif normalizer != "":
                raise ValueError("不支持此包的文本规范化器")
    return FrontEnd()


class CompactGentle(NativeGentle):
    name = "CosyVoice3 C3/N10 fixed-profile FP32 CPU"

    def __init__(self, cfg):
        pack, source = cfg["pack"], cfg["source"]
        base, profile = pack / "base", pack / PROFILE
        info = json.loads((pack / "compact.json").read_text(encoding="utf-8"))
        if (info.get("format"), info.get("voice"), info.get("reference_sha256")) != (FORMAT, VOICE, REFERENCE_SHA):
            raise ValueError("不是点点的温柔版精简包")
        hashes = info["base_files"]
        if (set(hashes) != set(FILES) or any(hashes[k] != v for k, v in WEIGHTS.items())
                or any(digest(base / k) != hashes[k] for k in FILES)
                or digest(profile) != info["profile_sha256"]):
            raise ValueError("温柔版精简包校验失败")
        sys.path[:0] = [str(source), str(source / "third_party/Matcha-TTS")]
        import torch
        from cosyvoice.cli.cosyvoice import CosyVoice3
        from cosyvoice.cli.model import CosyVoice3Model
        from cosyvoice.utils.common import set_all_random_seed
        from hyperpyyaml import load_hyperpyyaml
        from safetensors.torch import load_file

        if cfg["threads"] is not None:
            torch.set_num_threads(cfg["threads"])
        features = load_file(str(profile), device="cpu")
        if set(features) != TENSORS:
            raise ValueError("音色特征不完整")
        # This is the pinned, hash-verified upstream recipe; change just the redundant initializer.
        recipe = (base / "cosyvoice3.yaml").read_text().replace(
            "!new:cosyvoice.llm.llm.Qwen2Encoder", "!apply:malecns_lab.exhibit.speech_compact.qwen_from_config")
        configs = load_hyperpyyaml(StringIO(recipe), overrides={"qwen_pretrain_path": str(base / TOKENIZER)})

        class FixedVoice(CosyVoice3):
            def __init__(self):
                self.sample_rate = configs["sample_rate"]
                self.frontend = fixed_frontend(configs, features, info["normalizer"], source)
                self.model = CosyVoice3Model(configs["llm"], configs["flow"], configs["hift"], False)
                self.model.load(*(str(base / n) for n in ("llm.pt", "flow.pt", "hift.pt")))

        self.torch, self.seed, self.seed_value = torch, set_all_random_seed, info["seed"]
        self.model = FixedVoice()
        self.prompt = info["prompt"]
        self.ref = None  # With zero_shot_spk_id set, upstream reads only the saved tensors.
