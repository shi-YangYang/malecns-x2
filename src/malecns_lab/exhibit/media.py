"""Independent exhibit media lane. No motion messages, request queues or frame archives."""
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import stat
import threading
import time

from .pc2_wire import ident, paired, receive, send, site, tls

FACES = {"wink": "眨眨眼", "curious": "好奇探头", "starry": "星星眼", "hearts": "爱心泡泡"}
PC3_DIR = "/var/tmp/malecns-x2/faces"
CAMERA_TOPIC = "/aima/hal/sensor/rgbd_head_front/rgb_image/compressed"
MAX_JPEG = 1024 * 1024
FRESH = .85
VERSION = "malecns.media.v1"


class FrameCache:
    def __init__(self):
        self.lock = threading.Lock()
        self.stamp, self.received, self.data = 0, 0., None

    def put(self, data, stamp, now=None):
        if not stamp or not 4 <= len(data) <= MAX_JPEG: return
        with self.lock:
            if stamp <= self.stamp: return
            buf = bytes(data)
            if not (buf.startswith(b"\xff\xd8") and buf.endswith(b"\xff\xd9")): return
            self.stamp, self.received, self.data = stamp, time.monotonic() if now is None else now, buf

    def get(self):
        with self.lock:
            age = time.monotonic() - self.received
            if self.data and 0 <= age < FRESH: return self.data, age
            self.data = None
            return None, 0.


def local_socket(sid, create=False):
    if not ident(sid): raise ValueError("无效媒体场次")
    parent = Path("/tmp") / f"malecns-x2-media-{os.getuid()}"
    if create: parent.mkdir(mode=0o700, exist_ok=True)
    st = parent.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("媒体目录不属于当前用户")
    return str(parent / (sid + ".sock"))


def media_port(cfg):
    port = cfg.get("media_port", cfg["port"] + 1)
    if type(port) is not int or not 1024 <= port <= 65535 or port == cfg["port"]:
        raise ValueError("媒体端口必须与动作端口不同")
    return port


def remaining(due):
    t = due - time.monotonic()
    if t <= 0: raise TimeoutError("媒体请求已过期")
    return t


def serve_media(sock, backend):
    due = time.monotonic() + 2
    req = receive(sock, due)
    if req.get("protocol") != VERSION: raise ValueError("不是媒体请求")
    op = req.get("op")
    if op == "frame":
        frame, age = backend.frame()
        if frame and len(frame) <= MAX_JPEG and 0 <= age < FRESH:
            send(sock, {"size": len(frame), "age_ms": int(age * 1000)}, due)
            sock.settimeout(remaining(due)); sock.sendall(frame)
        else: send(sock, {"size": 0}, due)
    elif op == "face" and isinstance(req.get("face"), str) and req["face"] in FACES:
        send(sock, {"accepted": backend.play(req["face"]) is True}, due)
    else: raise ValueError("未知媒体请求")


class MediaClient:
    def __init__(self, configuration=None):
        self.configuration = configuration
        self.settings = None
        self.context = None
        self.init_lock = threading.Lock()
        self.gates = {k: threading.Lock() for k in ("frame", "face")}

    @contextmanager
    def connection(self, sid, due):
        if self.configuration:
            with self.init_lock:
                if self.context is None:
                    cfg = site(self.configuration)
                    self.context = tls(cfg, server=False)
                    self.settings = cfg
            cfg = self.settings
            with socket.create_connection((cfg["ip"], media_port(cfg)), timeout=remaining(due)) as raw:
                raw.settimeout(remaining(due))
                with self.context.wrap_socket(raw, server_hostname=cfg["server_name"]) as s:
                    paired(s, cfg)
                    yield s
        else:
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(remaining(due)); s.connect(local_socket(sid))
                yield s

    def request(self, sid, op, **kw):
        if not self.gates[op].acquire(blocking=False): return None
        try:
            started = time.monotonic()
            due = started + (.8 if op == "frame" else 1.8)
            with self.connection(sid, due) as s:
                send(s, {"protocol": VERSION, "op": op, **kw}, due)
                msg = receive(s, due)
                if op == "face": return msg.get("accepted") is True
                n, ms = msg.get("size"), msg.get("age_ms")
                if type(n) is not int or not 4 <= n <= MAX_JPEG or type(ms) is not int or not 0 <= ms < 1000*FRESH: return None
                data = bytearray()
                while len(data) < n:
                    s.settimeout(remaining(due))
                    part = s.recv(min(65536, n-len(data)))
                    if not part: return None
                    data.extend(part)
                budget = FRESH - ms/1000 - (time.monotonic()-started)
                if budget > 0 and data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
                    return bytes(data), int(budget*1000)
        except (OSError, EOFError, KeyError, ValueError):
            return None
        finally: self.gates[op].release()


def media_listener(stop, backend, *, sid=None, cfg=None, context=None):
    """Separate bounded workers: a slow screen service or JPEG must never block motion."""
    path = local_socket(sid, create=True) if sid else None
    slots = threading.BoundedSemaphore(4)
    def handle(raw):
        try:
            with raw:
                raw.settimeout(1)
                if cfg:
                    with context.wrap_socket(raw, server_side=True) as s:
                        paired(s, cfg); serve_media(s, backend)
                else: serve_media(raw, backend)
        except (EOFError, OSError, ValueError, RuntimeError): pass
        finally: slots.release()
    try:
        with socket.socket(socket.AF_UNIX if path else socket.AF_INET, socket.SOCK_STREAM) as server:
            if not path: server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(path or (cfg["ip"], media_port(cfg)))
            server.listen(4); server.settimeout(.25)
            while not stop.is_set():
                try: raw, _ = server.accept()
                except socket.timeout: continue
                if not slots.acquire(blocking=False): raw.close(); continue
                threading.Thread(target=handle, args=(raw,), daemon=True).start()
    finally:
        if path: Path(path).unlink(missing_ok=True)
