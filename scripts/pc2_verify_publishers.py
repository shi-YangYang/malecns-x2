#!/usr/bin/env python3
"""Host-side PC2 witness: one fixed, host-key-pinned, read-only SSH command on SOC0."""
import argparse
import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from malecns_lab.exhibit.boot_identity import BOOT_FILE, TTL, boottime, enrollment, parse_proof
from malecns_lab.exhibit.mc_profile import PROFILE

PEER = "10.0.1.40"
CONF = Path.home() / ".config/malecns-x2/witness"
PUBLIC = CONF / "public"


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def local_ids():
    def val(path):
        v = Path(path).read_text().strip()
        if len(v) < 5: raise ValueError("PC2 缺少硬件身份")
        return v
    return digest(val("/agibot/protected/sn")), digest(val("/etc/machine-id") + ":" + val("/agibot/protected/board_sn"))


def host_key():
    fields = (CONF/"known_hosts").read_text().strip().split()
    if len(fields) != 3 or fields[:2] != [PEER, "ssh-ed25519"]:
        raise ValueError("SOC0 主机公钥未登记")
    return hashlib.sha256(base64.b64decode(fields[2], validate=True)).digest()


@contextlib.contextmanager
def connection():
    cmd = ["/usr/bin/ssh", "-F", "/dev/null", "-T", "-b", "10.0.1.41",
           "-i", str(CONF/"identity"), "-o", "ConnectTimeout=4", "-o", "BatchMode=yes",
           "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none", "-o", "ForwardAgent=no",
           "-o", "ClearAllForwardings=yes", "-o", "ControlMaster=no", "-o", "ControlPath=none",
           "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no",
           "-o", "HostKeyAlgorithms=ssh-ed25519", "-o", "GlobalKnownHostsFile=/dev/null",
           "-o", "UserKnownHostsFile="+str(CONF/"known_hosts"), "-o", "ServerAliveInterval=3",
           "-o", "ServerAliveCountMax=2", "run@"+PEER, "malecns-read-writers"]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
    try:
        yield proc
    finally:
        proc.stdin.close()
        proc.terminate()
        try: proc.wait(timeout=2)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        proc.stdout.close()


def challenge(proc, timeout=3):
    nonce = secrets.token_hex(16)
    start = boottime()
    proc.stdin.write((nonce + "\n").encode())
    buf = b""
    while len(buf) < 4096:
        left = start + timeout - boottime()
        if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
            raise TimeoutError("运控板应答超时")
        part = os.read(proc.stdout.fileno(), 4096-len(buf))
        if not part: raise EOFError("运控板未返回本次证据")
        buf += part
        if b"\n" in buf: break
    if not buf.endswith(b"\n") or buf.count(b"\n") != 1: raise ValueError("无效的运控板应答")
    answer = json.loads(buf)
    if not isinstance(answer, dict) or answer.get("nonce") != nonce: raise ValueError("过期应答")
    proof = answer.get("proof")
    parse_proof(proof)
    return start, proof


def stable(proof):
    robot, pc2 = local_ids()
    if robot != proof["robot"]: raise ValueError("SOC0 与 PC2 不属于同一台机器人")
    return dict(profile=PROFILE, firmware=proof["firmware"], robot=robot, pc2=pc2,
                board=proof["board"], build=proof["build"], host_key=host_key().hex())


def publish(path, value, *, exclusive=False):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(value, f, separators=(",", ":")); f.flush()
            if exclusive: os.fsync(f.fileno())
            if exclusive: os.link(temp, path)  # No clobber, including concurrent commissioning.
            else: os.replace(temp, path)
        finally: temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enroll", metavar="SHA256:FINGERPRINT", help="only during supervised commissioning")
    args = parser.parse_args()
    os.umask(0o077)
    if args.enroll:
        key = "SHA256:"+base64.b64encode(host_key()).decode().rstrip("=")
        if args.enroll != key: raise SystemExit("与现场核对的 SOC0 公钥不符")
        with connection() as proc: _, proof = challenge(proc, timeout=8)
        pin = stable(proof)
        PUBLIC.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not (PUBLIC/"enrollment.json").exists(): publish(PUBLIC/"enrollment.json", pin, exclusive=True)
        if enrollment(PUBLIC) != pin: raise SystemExit("已有不同的登记，未覆盖")
        print("已核对两块板的机器人序列号、SOC0 身份、运控版本和原厂发布记录。未发动作。")
        return

    pin = enrollment(PUBLIC)
    runtime = Path(os.environ["XDG_RUNTIME_DIR"]) / "malecns-writer-proof"
    runtime.mkdir(mode=0o700, exist_ok=True)
    receipt = runtime / "current.json"
    boot = BOOT_FILE.read_text().strip()
    receipt.unlink(missing_ok=True)
    last = None
    def status(value):
        nonlocal last
        if value != last: print(value, flush=True); last = value
    try:
        while True:
            try:
                if host_key().hex() != pin["host_key"]: raise ValueError("SOC0 主机公钥已变化")
                with connection() as proc:
                    stream = secrets.token_hex(16)
                    while True:
                        start, proof = challenge(proc)
                        if stable(proof) != pin: raise ValueError("机器人、运控板或版本不符")
                        publish(receipt, dict(pc2_boot=boot, stream=stream, expires=start+TTL, proof=proof))
                        status("已核验本次原厂运控记录："+proof["mc"]["name"])
                        time.sleep(2)
            except (OSError, EOFError, ValueError, KeyError, TypeError) as e:
                receipt.unlink(missing_ok=True)
                status("等待核验："+str(e)); time.sleep(3)
    finally:
        receipt.unlink(missing_ok=True)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    main()
