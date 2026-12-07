"""Independent exhibit media lane. No motion messages, request queues or frame archives."""
from contextlib import contextmanager, ExitStack
from concurrent.futures import Future, TimeoutError as FutureTimeout
import os
from pathlib import Path
import socket
import stat
import threading
import time

from .face_catalog import FACES
from .pc2_wire import ident, paired, receive, send, site, tls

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
            # The X2 front camera can publish a fixed-size buffer: after JPEG
            # EOI the unused capacity is zero-filled. Only strip that padding.
            buf = bytes(data).rstrip(b"\x00")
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


def serve_media(sock, backend, *, receipt=None, frames_only=False):
    due = time.monotonic() + 2
    req = receive(sock, due)
    if req.get("protocol") != VERSION: raise ValueError("不是媒体请求")
    op = req.get("op")
    if op == "frame":
        keep = req.get("reuse") is True
        frame, age = backend.frame()
        if frame and len(frame) <= MAX_JPEG and 0 <= age < FRESH:
            send(sock, {"size": len(frame), "age_ms": int(age * 1000), "reuse": keep}, due)
            sock.settimeout(remaining(due)); sock.sendall(frame)
        else: send(sock, {"size": 0, "reuse": keep}, due)
        return keep
    elif frames_only: raise ValueError("图像连接只允许读取下一帧")
    elif op == "language" and req.get("language") in ("en","zh"):
        send(sock, {"accepted":backend.set_language(req["language"])}, due)
    elif op == "audio":
        send(sock, {"audio":False}, due)  # Legacy peers have no physical capture gate.
    elif op == "audio_gated":
        from .voice.lane import serve_audio
        if getattr(backend,"audio",None) is not None:backend.wake()
        return serve_audio(sock, getattr(backend,"audio",None), backend.stop, set_language=getattr(backend,"set_language",None),
                           speak=getattr(backend,"speak",None) if req.get("native_tts") is True else None)
    elif (op == "touch_gate" and set(req) == {"protocol","op","owner","block"}
          and ident(req["owner"]) and type(req["block"]) is bool):
        send(sock, {"accepted":backend.touch_gate(req["owner"],req["block"])}, due)
    elif op == "receipt" and receipt and ident(req.get("peer")) and ident(req.get("id")):
        send(sock, {"done": receipt(req["peer"], req["id"])}, due)
    elif op == "face" and isinstance(req.get("face"), str) and req["face"] in FACES:
        lang=req.get("language")
        if lang is not None and lang not in ("en","zh"): raise ValueError("unsupported speech language")
        accepted = backend.play(req["face"]) is True
        reply = {"accepted": accepted}
        if req.get("voice_receipt") is True:
            speak = getattr(backend, "speak_cue", None)
            reply["speech_accepted"] = bool(accepted and speak and (speak(req["face"],lang) if lang else speak(req["face"])))
        send(sock, reply, due)
    else: raise ValueError("未知媒体请求")


class MediaClient:
    def __init__(self, configuration=None):
        self.configuration = configuration
        self.settings = None
        self.context = None
        self.init_lock = threading.Lock()
        self.gates = {k: threading.Lock() for k in ("frame", "face", "receipt", "touch_gate", "language")}
        self.stream = None
        self.pull_lock = threading.Lock()
        self.pending_frame = None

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
                raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                raw.settimeout(remaining(due))
                with self.context.wrap_socket(raw, server_hostname=cfg["server_name"]) as s:
                    paired(s, cfg)
                    yield s
        else:
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(remaining(due)); s.connect(local_socket(sid))
                yield s

    def request(self, sid, op, **kw):
        if op != "frame": return self._request_one(sid, op, **kw)
        # Concurrent tabs share just the current capture, not a retained image
        # or a second camera connection. Never share across exhibit sessions.
        with self.pull_lock:
            pull = self.pending_frame
            owner = pull is None
            if owner:
                pull = self.pending_frame = (sid, Future())
            elif pull[0] != sid: return None
        promise = pull[1]
        if owner:
            result = None
            try:
                frame = self._request_one(sid, op, **kw)
                if frame: result = (frame[0], time.monotonic() + frame[1] / 1000)
            finally:
                with self.pull_lock:
                    promise.set_result(result)
                    self.pending_frame = None
        try: result = promise.result(timeout=.8)
        except FutureTimeout: return None
        if result:
            left = int((result[1] - time.monotonic()) * 1000)
            if left > 0: return result[0], left
        return None

    def _request_one(self, sid, op, **kw):
        if not self.gates[op].acquire(blocking=False): return None
        stack = ExitStack()
        try:
            started = time.monotonic()
            due = started + (.8 if op in ("frame","receipt") else 1.8)
            reuse = bool(self.configuration) and op=="frame"
            sock = None
            if reuse and self.stream:
                old,used,conn,owner = self.stream
                self.stream = None
                if old==sid and started-used < 1.: sock,stack = conn,owner
                else: owner.close()
            if sock is None: sock=stack.enter_context(self.connection(sid,due))
            sent=time.monotonic()  # setup happened before this frame was sampled
            send(sock, {"protocol":VERSION,"op":op,**({"reuse":True} if reuse else {}),**kw}, due)
            msg=receive(sock,due)
            if op=="face": return msg if kw.get("voice_receipt") else msg.get("accepted") is True
            if op=="receipt": return msg.get("done")
            if op in ("touch_gate","language"): return msg.get("accepted") is True
            n,ms=msg.get("size"),msg.get("age_ms")
            if type(n) is not int or not 0<=n<=MAX_JPEG: return None
            data=bytearray()
            if n:
                if n<4 or type(ms) is not int or not 0<=ms<1000*FRESH: return None
                while len(data)<n:
                    sock.settimeout(remaining(due));part=sock.recv(min(65536,n-len(data)))
                    if not part: return None
                    data.extend(part)
                if not (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9")): return None
            # Only a complete, framed camera response can reuse this socket.
            if reuse and msg.get("reuse") is True:
                self.stream=(sid,time.monotonic(),sock,stack.pop_all())
            if n:
                budget=int(1000*(FRESH-(time.monotonic()-sent)))-ms
                if budget>0: return bytes(data),budget
        except (OSError, EOFError, KeyError, ValueError): return None
        finally:
            stack.close()
            self.gates[op].release()

    def close(self):
        with self.gates["frame"]:
            if self.stream:
                self.stream[3].close()
                self.stream=None


def media_listener(stop, backend, *, sid=None, cfg=None, context=None, receipt=None):
    """Separate bounded workers: a slow screen service or JPEG must never block motion."""
    path = local_socket(sid, create=True) if sid else None
    slots = threading.BoundedSemaphore(4)
    def handle(raw):
        try:
            with raw:
                raw.settimeout(1)
                if cfg:
                    raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    with context.wrap_socket(raw, server_side=True) as s:
                        paired(s, cfg)
                        keep=serve_media(s,backend,receipt=receipt)
                        while keep and not stop.is_set(): keep=serve_media(s,backend,frames_only=True)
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
