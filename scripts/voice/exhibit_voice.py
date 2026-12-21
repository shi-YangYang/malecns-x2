#!/usr/bin/env python3
"""Prepare cues, measure local synthesis, or run the exhibit's private pipes-only worker."""
import argparse
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import shutil
import sys
import time
import wave

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from malecns_lab.exhibit.speech import (BUNDLED_CLIPS, CUES, LOCAL_CLIPS, available_cue,
                                         backend_voice, cue_path, read_config, wav_info)
from malecns_lab.exhibit.speech_engine import offline_env, open_engine, render

DEFAULT = ROOT / "data/voice/local.json"
CLIPS = ROOT / LOCAL_CLIPS


def load(cfg):
    start = time.monotonic()
    engine = open_engine(cfg)
    return engine, {"voice": backend_voice(cfg["backend"]), "engine": engine.name, "threads": (engine.torch.get_num_threads() if cfg["backend"] == "native" else cfg["threads"]),
                    "thread_policy": "runtime-default" if cfg["threads"] is None else "configured",
                    "load_s": round(time.monotonic() - start, 3)}


def announce(payload):
    print(json.dumps(payload, ensure_ascii=False), file=sys.__stdout__, flush=True)


def worker(cfg, directory):
    engine, meta = load(cfg)
    announce({"ready": True, **meta})
    for line in sys.stdin:
        try:
            req = json.loads(line)
            text = req["text"]
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 200:
                raise ValueError("invalid sentence")
            announce({"ok": True, **render(engine, text, directory / "current.wav")})
        except Exception as exc:
            announce({"ok": False, "error": type(exc).__name__})


def prepare(engine, directory, voice):
    results = []
    bundled = ROOT / BUNDLED_CLIPS if directory == CLIPS else None
    for key, text in CUES.items():
        dest = cue_path(directory, key, voice)
        cached = available_cue(directory, key, voice, bundled=bundled)
        if cached.is_file():
            try:
                seconds = wav_info(cached)
            except (OSError, EOFError, ValueError, wave.Error):
                pass
            else:
                if cached != dest:
                    shutil.copyfile(cached, dest)
                results.append({"cue": key, "wav": str(dest), "audio_s": seconds, "cached": True})
                continue
        row = {"cue": key, **render(engine, text, dest)}
        results.append(row)
        print(f"{key}: {row['audio_s']}s audio, {row['file_ready_s']}s synthesis", file=sys.stderr, flush=True)
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=DEFAULT, help="本机文件路径配置，不读取 .env")
    sub = p.add_subparsers(dest="command", required=True)
    b = sub.add_parser("bench", help="测首句完整 WAV 就绪时间、生成速度，保留样音")
    b.add_argument("--output", type=Path, required=True)
    b.add_argument("--text", action="append", help="可添加多句；每句单独测量")
    b.add_argument("--prepare-cues", type=Path, help="同一常驻模型顺便生成固定台词")
    f = sub.add_parser("prepare", help="预先生成点播表情、摸头和唤醒台词")
    f.add_argument("--output", type=Path, default=CLIPS)
    e = sub.add_parser("extract", help="从原版 C3/N10 导出固定音色及精简合成底座")
    e.add_argument("--output", type=Path, required=True, help="新的精简包目录，不覆盖原包")
    w = sub.add_parser("worker", help=argparse.SUPPRESS)
    w.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    cfg = read_config(args.config)
    env = offline_env(cfg["threads"])
    if cfg["backend"] in ("kokoro", "native") and os.path.abspath(sys.executable) != str(cfg["python"]):
        exe = str(cfg["python"])
        os.execve(exe, [exe, "-B", str(Path(__file__).resolve()), *sys.argv[1:]], {**os.environ, **env})
    os.environ.update(env)
    out = args.output.resolve()
    if args.command == "extract":
        if cfg["backend"] != "native" or (cfg["pack"] / "compact.json").is_file():
            raise ValueError("提取需要原始 native C3/N10 音色包")
        from malecns_lab.exhibit.speech_compact import extract
        with redirect_stdout(sys.stderr):
            record = extract(cfg, out)
        return announce(record)
    out.mkdir(parents=True, exist_ok=True)
    with redirect_stdout(sys.stderr):
        if args.command == "worker":
            return worker(cfg, out)
        engine, record = load(cfg)
        if args.command == "prepare":
            record["cues"] = prepare(engine, out, record["voice"])
        else:
            record["utterances"] = []
            for idx, t in enumerate(args.text or ["你好，我是 X。", "如果光靠想就能开赛车，你敢在弯道上想别的事吗？"]):
                if not t.strip() or len(t) > 200:
                    raise ValueError("每条测速台词须为 1 到 200 字")
                row = {"text": t, **render(engine, t, out / f"line-{idx+1}.wav")}
                record["utterances"].append(row)
                print(json.dumps(row, ensure_ascii=False), file=sys.stderr, flush=True)
            if args.prepare_cues:
                record["cues"] = prepare(engine, args.prepare_cues.resolve(), record["voice"])
        (out / "result.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        announce(record)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError) as exc:
        sys.exit(str(exc))
