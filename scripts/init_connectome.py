"""Fetch the pinned flat-connectome release and build the original neural graph."""
import argparse
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

from malecns_lab.brain.reference import build_reference, load_reference

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets/malecns-v1"
SOURCE_ID = "873a58e99f5347f8bd5d3bee76e718bdccb340a67f070dc4f837f02262b41342"
GRAPH_SHA = "af12b8dc8775f828740221f92c870d76450266759bca6f1540ff5e27002ac156"
PREFIX = "https://storage.googleapis.com/flyem-male-cns/v1.0/connectome-data/flat-connectome/"
EVIDENCE = (
    "identity_findings.txt", "identity_reconciliation.json", "official_neuron_ids_v1.csv",
    "all_annotated_identity_decisions.csv", "traced_without_superclass.csv", "neurons_without_traced_status.csv",
)


def valid(path, item):
    if not path.is_file() or path.stat().st_size != item["size"]:
        return False
    digest = hashlib.md5()
    with path.open("rb") as stream:
        while block := stream.read(8 * 1024**2):
            digest.update(block)
    return base64.b64encode(digest.digest()).decode() == item["md5Hash"]


def fetch(raw, item):
    name = Path(item["name"]).name
    if item["url"] != f"{PREFIX}{name}?generation={item['generation']}":
        raise ValueError(f"非固定版本的官方对象：{name}")
    final = raw / name
    if final.exists():
        if not valid(final, item):
            raise ValueError(f"已有文件损坏，保留原件。请移走后重试：{final}")
        print(f"已校验 {name}", flush=True)
        return
    part = raw / (name + ".part")
    if not part.exists() or part.stat().st_size < item["size"]:
        print(f"下载 {name} ({item['size']:,} bytes)", flush=True)
        progress = "--progress-bar" if sys.stderr.isatty() else "--silent"
        subprocess.run(["curl", "--fail", "--location", "--show-error", progress,
                        "--retry", "3", "--connect-timeout", "20", "--speed-limit", "1", "--speed-time", "90", "--continue-at", "-",
                        "--output", str(part), item["url"]], check=True)
    if not valid(part, item):
        # Never promote a truncated or checksum-mismatched download.
        if part.exists() and part.stat().st_size >= item["size"]:
            part.unlink()
        raise ValueError(f"下载未通过长度 / MD5 校验，请重试：{name}")
    part.replace(final)


def check_model(path):
    graph = load_reference(path)
    if (graph.meta["source_id"], graph.meta["graph_sha256"], graph.n, graph.n_connections, graph.n_synapses) != (
        SOURCE_ID, GRAPH_SHA, 166700, 25582938, 124177617
    ):
        raise ValueError(f"参考图与原项目身份不一致：source_id={graph.meta['source_id']}，"
                         f"graph_sha256={graph.meta['graph_sha256']}，nodes={graph.n}，edges={graph.n_connections}")
    return graph


def bytes_to_download(raw, item):
    path = raw / Path(item["name"]).name
    if path.exists():
        return 0  # fetch() checks the existing file instead of overwriting it.
    partial = path.with_suffix(path.suffix + ".part")
    return max(0, item["size"] - (partial.stat().st_size if partial.exists() else 0))


def prepare(data):
    raw = data / "malecns_v1"
    raw.mkdir(exist_ok=True)
    pinned = (ASSETS / "upstream-manifest.json").read_bytes()
    manifest = json.loads(pinned)
    # Allow room for the raw-endpoint audit and temporary files during graph assembly.
    outstanding = sum(bytes_to_download(raw, item) for item in manifest["files"])
    dest = data / "malecns_v2"
    if shutil.disk_usage(data).free < outstanding + (0 if dest.exists() else 6 * 1024**3):
        raise OSError("磁盘空间不足，请用 --data-dir 选择空间充足的文件系统")
    for item in manifest["files"]:
        fetch(raw, item)
    # Preserve the historical object metadata used in the model's source identity.
    m = raw / "download_manifest.json"
    if m.exists() and m.read_bytes() != pinned:
        raise ValueError(f"已有下载清单与固定版本不同：{m}")
    if not m.exists():
        tmp = raw / "download_manifest.json.part"
        tmp.write_bytes(pinned)
        tmp.replace(m)

    asset = dest / "full_reference.npz"
    if dest.exists():
        check_model(asset)
    else:
        with tempfile.TemporaryDirectory(prefix=".build-malecns-", dir=data) as scratch:
            stage = Path(scratch) / "reference"
            evidence = Path(scratch) / "identity"
            evidence.mkdir()
            with zipfile.ZipFile(ASSETS / "identity-evidence.zip") as archive:
                for name in EVIDENCE:
                    with archive.open(name) as src, (evidence / name).open("xb") as dst:
                        shutil.copyfileobj(src, dst)
            print("正在从完整权重表构建神经元参考图……", flush=True)
            build_reference(raw, evidence, stage, verbose=False)
            check_model(stage / "full_reference.npz")
            report = stage / "build_report.json"
            meta = json.loads(report.read_text())
            meta["asset"] = str(asset)
            report.write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
            stage.rename(dest)
    print(f"完整参考图就绪：{asset}\n166,700 个神经元，25,582,938 条连接，124,177,617 个突触。", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data", help="原始数据与生成结果的父目录")
    data = parser.parse_args().data_dir.expanduser().resolve()
    data.mkdir(exist_ok=True, parents=True)
    with (data / ".malecns-init.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit(f"已有初始化进程正在使用 {data}")
        prepare(data)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"初始化未完成：{exc}")
