"""Loopback-only HTTP transport for the exhibit's version-compatible API."""
from contextlib import nullcontext
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import sqlite3
from urllib.parse import parse_qs, urlsplit

from malecns_lab.exhibit.agent import VisitorAgent
from malecns_lab.exhibit.agent_receipts import position
from malecns_lab.exhibit.agent_config import settings
from malecns_lab.exhibit.agent_provider import ProviderError, VisitorGone
from malecns_lab.exhibit.live import Unavailable
from malecns_lab.exhibit.persona_energy import PersonaEnergy

from ..chat_context import ContextBusy, ContextStale, ContextStore
from ..chat_history import TurnFailure
from ..free_mode import FreeMode, OwnershipConflict
from ..frontend_assets import FrontendAssets
from .routes import COMMANDS, READS
from .routes.projection import WallView


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, exhibit, *, agent_env=None, chat_db=None):
        self.app = exhibit
        self.mode_pin = settings(agent_env, keys=("X2_MODE_PIN",))["X2_MODE_PIN"]
        # Production attaches LiveExhibit after binding the port; tests and
        # embedded users may supply an already running exhibit.
        meter = getattr(exhibit, "energy", None)
        self.energy = meter if isinstance(meter, PersonaEnergy) else PersonaEnergy()
        self.agent = VisitorAgent(agent_env, read_position=self._agent_position, energy=self.energy)
        self.chat_contexts = ContextStore(db_path=chat_db)
        self.assets = FrontendAssets()
        self.wall = WallView()
        self.autonomy = FreeMode(self)
        self.token = secrets.token_urlsafe(32)
        self.chat_token = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", port), Handler)

    def _agent_position(self):
        # serve() binds the socket before attaching LiveExhibit. Resolve the current
        # app/session per inference; arena_frame independently checks identity and TTL.
        app = self.app
        state = getattr(app, "state", None)
        if not isinstance(state, dict):
            return None
        return position(app, state.get("session"))

    def server_close(self):
        self.autonomy.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle_one_request(self):
        # A keep-alive socket can disappear while waiting for the next request line.
        self.raw_requestline = b""
        try:
            super().handle_one_request()
        except ConnectionResetError:
            if self.raw_requestline:
                raise  # A request had started; keep route and upstream errors visible.
            self.close_connection = True

    def log_message(self, *args):
        pass

    def allowed_host(self):
        port = self.server.server_port
        return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def reply(self, code, body=b"", mime="application/json", headers=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime if mime.startswith(("image/", "video/")) else mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data: blob:; media-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if not self.allowed_host():
            return self.reply(403, {"error": "无效主机"})
        url = urlsplit(self.path)
        read = READS.get(url.path)
        if read is not None:
            return read(self, parse_qs(url.query))
        return self.server.assets.serve(self, url.path)

    def chat_stream(self, command, body, **scope):
        # One fetch per visitor question; never broadcast via the shared motion SSE.
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store, no-transform")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        keep_text = self.path == "/api/agent/chat" and body.get("resumable") is True
        detached = False

        def emit(kind, **fields):
            nonlocal detached
            effect_check = kind == "status" and fields.get("state") == "working"
            if detached:
                if effect_check:
                    raise VisitorGone()
                return
            line = json.dumps({"type": kind, **fields}, ensure_ascii=False, separators=(",", ":"))
            try:
                self.wfile.write((line + "\n").encode())
                self.wfile.flush()
            except OSError:
                if not keep_text or effect_check:
                    raise VisitorGone() from None
                detached = True  # A private text answer outlives its original HTTP reader.

        try:
            try:
                _, answer = command.handle(self.server, body, emit=emit, **scope)
            except sqlite3.Error:
                emit("error", code="chat_error")
            except TurnFailure as exc:
                emit("error", code=exc.code)
            except ProviderError as exc:
                emit("error", code=exc.code, status=exc.status)
            except ContextStale:
                emit("error", code="context_reset")
            except ContextBusy:
                emit("error", code="chat_busy")
            except (ValueError, TypeError, Unavailable):
                emit("error", code="invalid_turn")
            else:
                emit("done", reply=answer)
        except VisitorGone:
            pass

    def do_POST(self):
        command = COMMANDS.get(self.path)
        key = self.server.chat_token if command and command.display_token else self.server.token
        if (not self.allowed_host() or self.headers.get("Origin") != "http://" + self.headers.get("Host", "")
                or not hmac.compare_digest(self.headers.get("X-Exhibit-Token", ""), key)):
            self.close_connection = True
            return self.reply(403, {"error": "请求不来自本机控制屏"})
        try:
            length = int(self.headers.get("Content-Length", "-1"))
            chat = self.path == "/api/agent/chat"
            # Transport envelope, not a per-question character or model output budget.
            if self.headers.get_content_type() != "application/json" or not 0 < length <= (768 * 1024 if self.path == "/api/projection" else 256 * 1024 if chat else 4096):
                self.close_connection = True
                raise ValueError("请求格式不符")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("请求格式不符")
            if command is None:
                return self.reply(404, {"error": "未找到"})
            # Atomic admission spans asynchronous model work and effects, not just validation of the packet.
            free = self.server.autonomy
            mic = self.path == "/api/agent/voice"
            passive = self.path in ("/api/speech-language", "/api/agent/speech-language", "/api/operator-settings", "/api/operation-mode", "/api/agent/history",
                                    "/api/agent/follow", "/api/stop", "/api/release") or (
                mic and body.get("op") in ("status","cancel","stop"))
            guard = nullcontext() if passive else free.admission(
                self.headers.get("X-Operation-Revision"),
                visitor=chat or mic or self.path in ("/api/agent/reset", "/api/projection"),
                priority=chat or (mic and body.get("op") == "prepare"))
            with guard as read_only:
                scope = {"admitted_read_only":read_only} if chat else {"read_only":True} if mic and read_only else {}
                if (chat or self.path == "/api/agent/follow") and "application/x-ndjson" in self.headers.get("Accept", "").split(","):
                    return self.chat_stream(command, body, **scope)
                code, data = command.handle(self.server, body, **scope)
            return self.reply(code, data)
        except sqlite3.Error:
            return self.reply(503, {"error": "聊天记录暂时不可用，请稍后重试"})
        except (ContextBusy, ContextStale):
            return self.reply(409, {"error": "对话已更新或仍有回复在进行"})
        except OwnershipConflict as exc:
            return self.reply(409, {"code":"mode_changed", "error": str(exc)})
        except Unavailable as exc:
            return self.reply(409, {"error": str(exc)})
        except (ValueError, TypeError):
            return self.reply(400, {"error": "无效的控制请求"})
