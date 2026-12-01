#!/usr/bin/env python3
"""Install Pip's pinned Release pack; normal exhibit startup never downloads models."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "assets/voice"
RUNTIME = "sherpa-onnx==2.0.3"


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def verify_pack(directory, files, *, locally_built=False):
    for name, expected in files.items():
        p = directory / name
        # Locally reproduced packs predate the notice added to the Release archive.
        if locally_built and name == "PIP-NOTICE.txt" and not p.exists():
            continue
        if p.is_symlink() or not p.is_file() or sha256(p) != expected:
            raise ValueError(f"语音包文件校验失败：{p}")


def fetch(lock, path):
    req = Request(lock["url"], headers={"User-Agent": "malecns-x2-voice-setup/1"})
    with urlopen(req, timeout=60) as response, path.open("xb") as out:
        size = 0
        for chunk in iter(lambda: response.read(1024 * 1024), b""):
            size += len(chunk)
            if size > lock["size"]:
                raise ValueError("下载超过锁定大小")
            out.write(chunk)


def install_model(directory, lock, archive=None):
    dest = directory / lock["pack"]
    if dest.is_symlink():
        raise ValueError(f"模型目录是符号链接：{dest}")
    if dest.exists():
        verify_pack(dest, lock["files"], locally_built=True)
        return dest
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".pip-install-", dir=directory) as temp:
        scratch = Path(temp)
        if archive is None:
            archive = scratch / "model.zip"
            print("下载点点 B 版语音模型…", flush=True)
            fetch(lock, archive)
        if archive.stat().st_size != lock["size"] or sha256(archive) != lock["sha256"]:
            raise ValueError("模型压缩包大小或 SHA-256 不匹配")
        stage = scratch / "model"
        stage.mkdir()
        with zipfile.ZipFile(archive) as z:
            expected = {lock["pack"] + "/" + n for n in lock["files"]}
            if sorted(z.namelist()) != sorted(expected):
                raise ValueError("模型压缩包目录不匹配")
            for name in lock["files"]:
                with z.open(lock["pack"] + "/" + name) as src, (stage / name).open("xb") as out:
                    shutil.copyfileobj(src, out)
        verify_pack(stage, lock["files"])
        stage.rename(dest)
    return dest


def setup_runtime(directory, python):
    venv = directory / "kokoro-venv"
    exe = venv / "bin/python"
    if not exe.is_file():
        if venv.exists():
            raise ValueError(f"语音环境不完整，请先移开 {venv}")
        subprocess.run([python, "-m", "venv", str(venv)], check=True)
    probe = "import sherpa_onnx,numpy; from importlib.metadata import version; assert version('sherpa-onnx')=='2.0.3'"
    if subprocess.run([str(exe), "-c", probe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        subprocess.run([str(exe), "-m", "pip", "install", RUNTIME, "numpy"], check=True)
        subprocess.run([str(exe), "-c", probe], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="用已下载的 ZIP，不在线下载模型")
    parser.add_argument("--model-only", action="store_true", help="只安装模型，不安装依赖或改配置")
    parser.add_argument("--voice-dir", type=Path, default=ROOT / "data/voice")
    parser.add_argument("--python", default=shutil.which("python3.12") or sys.executable,
                        help="创建首次语音环境时使用的 Python，推荐 3.12")
    args = parser.parse_args()
    directory = args.voice_dir.expanduser().resolve()
    lock = json.loads((ASSETS / "pip-release.json").read_text())
    model = install_model(directory, lock, args.archive)
    print(f"模型已就绪：{model}", flush=True)
    if args.model_only:
        return
    setup_runtime(directory, args.python)
    cfg = directory / "local.json"
    try:
        with cfg.open("x", encoding="utf-8") as f:
            f.write((ASSETS / "kokoro.example.json").read_text())
    except FileExistsError:
        current = json.loads(cfg.read_text())
        if current.get("backend") != "kokoro" or current.get("pack") != lock["pack"]:
            print(f"已保留原语音设置。要切到 B 版，请备份 {cfg} 后使用 assets/voice/kokoro.example.json。")
            return
    print("B 版已配置。开发机可运行：X2_VOICE_PREVIEW=1 npm run dev")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        sys.exit(f"语音安装失败：{error}")
