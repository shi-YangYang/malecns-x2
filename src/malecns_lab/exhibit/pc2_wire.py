"""Private, paired TCP link. One PC2 challenge authorizes at most one timely reply."""
from contextlib import contextmanager
import fcntl
import hashlib
import hmac
import ipaddress
import json
from pathlib import Path
import re
import secrets
import ssl
import struct
import time

PROTOCOL = "malecns.pc2.v1"
ROUND = .40              # Absolute deadline; partial reads do not restart it.
LINK_WINDOW = 1.15       # Status/receipts only after ROUND. Below the independent 1.5s SDK watchdog.
MAX_HOLD = .50           # PC2 monotonic seconds, independent of 9000p's clock.
POLL = .045
MAX_FRAME = 8192


def ident(value, length=32):
    return isinstance(value,str) and re.fullmatch(f"[0-9a-f]{{{length}}}",value) is not None


def site(path):
    path=Path(path).resolve()
    cfg=json.loads(path.read_text())
    ip=ipaddress.IPv4Address(cfg["ip"])
    if (ip.is_unspecified or ip.is_multicast or ip.is_reserved or type(cfg["port"]) is not int
            or not 1024<=cfg["port"]<=65535 or not ident(cfg["peer_sha256"],64)):
        raise ValueError("需要明确的配对地址、端口和对端证书指纹")
    cfg["ip"]=str(ip)
    for k in ("ca","cert","key","state_dir"):
        if k in cfg: cfg[k]=(path.parent/cfg[k]).resolve()
    return cfg


def tls(cfg, *, server):
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_3
    ctx.verify_mode=ssl.CERT_REQUIRED
    if Path(cfg["key"]).stat().st_mode & 0o077: raise ValueError("无线私钥需仅对本用户可读")
    ctx.load_verify_locations(cafile=str(cfg["ca"]))
    ctx.load_cert_chain(str(cfg["cert"]),str(cfg["key"]))
    return ctx


def paired(sock, cfg):
    cert=sock.getpeercert(binary_form=True)
    if not cert or not hmac.compare_digest(hashlib.sha256(cert).hexdigest(),cfg["peer_sha256"]):
        raise ssl.SSLError("无线对端不是已配对的设备")


def _remaining(deadline):
    left=deadline-time.monotonic()
    if left<=0: raise TimeoutError("无线应答已过期")
    return left


def receive(sock,deadline,*,cutoff=None,on_cutoff=None):
    def left():
        nonlocal cutoff
        if cutoff is not None and time.monotonic() >= cutoff:
            cutoff=None
            on_cutoff()
        return _remaining(deadline) if cutoff is None else max(.000001,min(_remaining(deadline),cutoff-time.monotonic()))
    def exact(n):
        data=bytearray()
        while len(data)<n:
            sock.settimeout(left())
            try: part=sock.recv(n-len(data))
            except TimeoutError:
                if cutoff is None: raise
                continue  # keep any partial header/body, without resetting either deadline
            if not part: raise EOFError("无线连接已断开")
            data.extend(part)
        return data
    n,=struct.unpack("!I",exact(4))
    if not 1<=n<=MAX_FRAME: raise ValueError("无效的无线消息长度")
    msg=json.loads(exact(n))
    left()
    if not isinstance(msg,dict): raise ValueError("无效的无线消息")
    return msg


def send(sock,msg,deadline):
    data=json.dumps(msg,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
    if len(data)>MAX_FRAME: raise ValueError("无线消息过长")
    sock.settimeout(_remaining(deadline));sock.sendall(struct.pack("!I",len(data))+data)


@contextmanager
def tx_lock(root):
    # The network supervisor and the SDK process fence revocation vs. final publish.
    with (root/"tx.lock").open("a+b") as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        yield


def exchange(sock,board):
    while True:
        frame=board.snapshot()
        nonce=secrets.token_hex(16);issued=time.monotonic();due=issued+ROUND
        send(sock,{"protocol":PROTOCOL,"session":board.sid,"nonce":nonce,**frame},due)
        reply=receive(sock,issued+LINK_WINDOW,cutoff=due,on_cutoff=board.revoke_late)
        if (reply.pop("session",None)!=board.sid or reply.pop("nonce",None)!=nonce
                or reply.pop("protocol",None)!=PROTOCOL):
            raise ValueError("拒绝旧连接或旧回合的消息")
        board.apply(reply,issued,allow_status_grace=True)
        time.sleep(POLL)
