"""Loopback-only dual-screen HTTP/SSE interface. Only the launcher selects the target."""
from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from pathlib import Path
import secrets
from urllib.parse import urlsplit, parse_qs

from .drive import DIRECTIONS
from .live import Unavailable

WEB=Path(__file__).with_name("web")
STATIC={"drive-pad.js":"text/javascript","app.js":"text/javascript","atlas.js":"text/javascript","atlas.json":"application/json",
        "fly-model.js":"text/javascript","brain-gl.js":"text/javascript",
        "atlas-explorer.js":"text/javascript","lens-map.js":"text/javascript",
        "atlas-guide.js":"text/javascript","neurite-view.js":"text/javascript","morphologies.json":"application/json",
        "pico.css":"text/css","exhibit.css":"text/css","control.html":"text/html","display.html":"text/html"}

class Server(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self, port, exhibit):
        self.app=exhibit
        self.token=secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1",port),Handler)

class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    def log_message(self,*args): pass

    def allowed_host(self):
        # No wildcard hosts: forwarded browser ports must match the server's port.
        port=self.server.server_port
        return self.headers.get("Host","") in (f"127.0.0.1:{port}",f"localhost:{port}")

    def reply(self, code, body=b"", mime="application/json"):
        if not isinstance(body,bytes): body=json.dumps(body,ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type",mime+"; charset=utf-8" if not mime.startswith("image/") else mime)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        try: self.wfile.write(body)
        except (BrokenPipeError,ConnectionResetError): pass

    def do_GET(self):
        if not self.allowed_host(): return self.reply(403,{"error":"无效主机"})
        url=urlsplit(self.path); app=self.server.app
        if url.path=="/api/state": return self.reply(200,{**app.snapshot(),"token":self.server.token})
        if url.path=="/api/frame.png":
            frame=app.camera()
            return self.reply(200,frame,"image/png") if frame else self.reply(503,{"error":"没有可用画面"})
        if url.path=="/api/events":
            try: cursor=int(self.headers.get("Last-Event-ID") or parse_qs(url.query).get("since",["0"])[0])
            except ValueError: return self.reply(400,{"error":"无效事件编号"})
            self.send_response(200); self.send_header("Content-Type","text/event-stream; charset=utf-8")
            self.send_header("Cache-Control","no-store"); self.send_header("Connection","close"); self.end_headers()
            self.close_connection=True
            try:
                self.wfile.write(b"retry: 800\n\n"); self.wfile.flush()
                while not app.closing.is_set():
                    rows=app.events_after(cursor)
                    for row in rows:
                        cursor=row["seq"]
                        self.wfile.write(f"id: {cursor}\ndata: {json.dumps(row,ensure_ascii=False)}\n\n".encode())
                    if not rows: self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
            except (BrokenPipeError,ConnectionResetError,OSError): pass
            return
        page={"/":"control.html","/control":"control.html","/display":"display.html"}.get(url.path)
        if not page and url.path.startswith("/static/"): page=url.path[len("/static/"):]
        if page not in STATIC or not (WEB/page).is_file(): return self.reply(404,{"error":"未找到"})
        return self.reply(200,(WEB/page).read_bytes(),STATIC[page])

    def do_POST(self):
        if (not self.allowed_host() or self.headers.get("Origin")!="http://"+self.headers.get("Host","")
                or not hmac.compare_digest(self.headers.get("X-Exhibit-Token",""),self.server.token)):
            self.close_connection=True
            return self.reply(403,{"error":"请求不来自本机控制屏"})
        try:
            length=int(self.headers.get("Content-Length","-1"))
            if self.headers.get_content_type()!="application/json" or not 0<length<=4096: raise ValueError("请求格式不符")
            body=json.loads(self.rfile.read(length))
            if not isinstance(body,dict): raise ValueError("请求格式不符")
            app=self.server.app
            if self.path in ("/api/cue","/api/press","/api/renew","/api/release"):
                rid,key=body.get("id"),body.get("grip")
                if not isinstance(rid,str) or not re.fullmatch("[a-f0-9]{32}",rid): raise ValueError("无效编号")
                if self.path!="/api/cue" and (not isinstance(key,str) or not re.fullmatch("[a-f0-9]{32}",key)):
                    raise ValueError("无效的按键")
                if self.path=="/api/renew": return self.reply(200,{"live":app.renew_drive(rid,key,body.get("seq"))})
                if self.path=="/api/release": return self.reply(200,{"matched":app.release_drive(rid,key)})
                cue=body.get("cue")
                if not isinstance(cue,str) or (cue in DIRECTIONS)!=(self.path=="/api/press"):
                    raise ValueError("方向键需要按住")
                fresh=app.submit(cue,rid,grip=key if self.path=="/api/press" else None)
                return self.reply(202 if fresh else 200,{"request_id":rid,"new":fresh})
            if self.path=="/api/stop": return self.reply(200,{"request_id":app.stop()})
            if self.path=="/api/resume": app.resume(); return self.reply(200,{"ok":True})
            if self.path=="/api/start": return self.reply(202,{"session":app.start_target()})
            return self.reply(404,{"error":"未找到"})
        except Unavailable as e: return self.reply(409,{"error":str(e)})
        except (ValueError,TypeError): return self.reply(400,{"error":"无效的控制请求"})
