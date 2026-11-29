"""Loopback-only dual-screen HTTP/SSE interface. Only the launcher selects the target."""
from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from pathlib import Path
import secrets
import time
from urllib.parse import urlsplit, parse_qs

from .drive import DIRECTIONS
from .agent import VisitorAgent, action_name, confirmation
from .agent_policy import choose
from .live import Unavailable
from .media import FACES

WEB=Path(__file__).with_name("web")
STATIC={"drive-pad.js":"text/javascript","app.js":"text/javascript","atlas.js":"text/javascript","atlas.json":"application/json",
        "fly-model.js":"text/javascript","brain-gl.js":"text/javascript",
        "atlas-explorer.js":"text/javascript","lens-map.js":"text/javascript",
        "atlas-guide.js":"text/javascript","neurite-view.js":"text/javascript","morphologies.json":"application/json",
        "pico.css":"text/css","exhibit.css":"text/css","control.html":"text/html","display.html":"text/html"}

STATIC.update({f"faces/{key}.{ext}":mime for key in FACES for ext,mime in (("mp4","video/mp4"),("png","image/png"))})
STATIC["cockpit.js"]="text/javascript"
STATIC["agent-chat.js"]="text/javascript"
STATIC["agent-confirm.js"]="text/javascript"

class Server(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self, port, exhibit, *, agent_env=None):
        self.app=exhibit
        self.agent=VisitorAgent(agent_env)
        self.token=secrets.token_urlsafe(32)
        self.chat_token=secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1",port),Handler)

class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    def log_message(self,*args): pass

    def allowed_host(self):
        # No wildcard hosts: forwarded browser ports must match the server's port.
        port=self.server.server_port
        return self.headers.get("Host","") in (f"127.0.0.1:{port}",f"localhost:{port}")

    def reply(self, code, body=b"", mime="application/json", headers=None):
        if not isinstance(body,bytes): body=json.dumps(body,ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type",mime+"; charset=utf-8" if not mime.startswith(("image/", "video/")) else mime)
        self.send_header("Content-Length",str(len(body)))
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data: blob:; media-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        try: self.wfile.write(body)
        except (BrokenPipeError,ConnectionResetError): pass

    def do_GET(self):
        if not self.allowed_host(): return self.reply(403,{"error":"无效主机"})
        url=urlsplit(self.path); app=self.server.app
        if url.path=="/api/state":
            chat_view=parse_qs(url.query).get("view")==["display"]
            key=self.server.chat_token if chat_view else self.server.token
            return self.reply(200,{**app.snapshot(),"token":key,"cloud_chat":self.server.agent.cloud})
        if url.path=="/api/frame.png":
            frame=app.camera()
            return self.reply(200,frame,"image/png") if frame else self.reply(503,{"error":"没有可用画面"})
        if url.path=="/api/camera.jpg":
            start=time.monotonic()
            frame=app.real_camera(parse_qs(url.query).get("session",[""])[0])
            return (self.reply(200,frame[0],"image/jpeg",{"X-Frame-Ttl-Ms":str(frame[1]),
                        "X-Frame-Work-Ms":str(int((time.monotonic()-start)*1000))})
                    if frame else self.reply(503,{"error":"暂无实时画面"}))
        if url.path=="/api/events":
            try: cursor=int(self.headers.get("Last-Event-ID") or parse_qs(url.query).get("since",["0"])[0])
            except ValueError: return self.reply(400,{"error":"无效事件编号"})
            self.send_response(200); self.send_header("Content-Type","text/event-stream; charset=utf-8")
            self.send_header("Cache-Control","no-store"); self.send_header("Connection","close"); self.end_headers()
            self.close_connection=True
            dev_screen=app.mode=="dev" and parse_qs(url.query).get("view")==["control"]
            if dev_screen: app.dev_screen(True)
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
            finally:
                if dev_screen: app.dev_screen(False)
            return
        page={"/":"control.html","/control":"control.html","/display":"display.html"}.get(url.path)
        if not page and url.path.startswith("/static/"): page=url.path[len("/static/"):]
        if page not in STATIC or not (WEB/page).is_file(): return self.reply(404,{"error":"未找到"})
        data=(WEB/page).read_bytes()
        if STATIC[page]=="video/mp4":
            bounds=self.headers.get("Range")
            headers={"Accept-Ranges":"bytes"}
            if bounds:
                m=re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})",bounds)
                n=len(data)
                if not m or not any(m.groups()): return self.reply(416,b"","video/mp4",{"Content-Range":f"bytes */{n}"})
                a,b=m.groups(); lo=int(a) if a else max(0,n-int(b)); hi=min(n-1,int(b)) if a and b else n-1
                if lo>hi: return self.reply(416,b"","video/mp4",{"Content-Range":f"bytes */{n}"})
                headers["Content-Range"]=f"bytes {lo}-{hi}/{n}"
                return self.reply(206,data[lo:hi+1],"video/mp4",headers)
            return self.reply(200,data,"video/mp4",headers)
        return self.reply(200,data,STATIC[page])

    def do_POST(self):
        key=self.server.chat_token if self.path=="/api/agent/chat" else self.server.token
        if (not self.allowed_host() or self.headers.get("Origin")!="http://"+self.headers.get("Host","")
                or not hmac.compare_digest(self.headers.get("X-Exhibit-Token",""),key)):
            self.close_connection=True
            return self.reply(403,{"error":"请求不来自本机控制屏"})
        try:
            length=int(self.headers.get("Content-Length","-1"))
            if self.headers.get_content_type()!="application/json" or not 0<length<=4096: raise ValueError("请求格式不符")
            body=json.loads(self.rfile.read(length))
            if not isinstance(body,dict): raise ValueError("请求格式不符")
            app=self.server.app
            if self.path=="/api/agent/chat":
                state=app.snapshot()
                answer=self.server.agent.reply(body,state)
                lang=answer["lang"]
                if "suggest" in answer or "face" in answer:
                    cue=answer.pop("suggest",None);face=answer.pop("face",None)
                    try:
                        app.claim_agent_turn(body.get("turn"),state["seq"])
                        if face:
                            result=app.agent_expression(face,state["session"],state["seq"])
                            if result["status"]=="preview":
                                answer["text"]=choose(lang,"已把表情预览发到控制屏。","I sent the expression preview to the control screen.")
                            else:
                                answer["text"]=choose(lang,"头屏已接收这次表情请求。","The head display accepted the expression request.")
                        elif app.mode=="real":
                            app.offer_suggestion(cue,state["seq"])
                            answer["text"]=confirmation(cue,lang,True)
                        else:
                            app.simulate_agent_action(cue,state["seq"]);label=action_name(cue,lang)
                            answer["text"]=choose(lang,f"已请仿真里的 X2 试试「{label}」，看控制屏上的反馈吧。",
                                                  f"I asked the simulated X2 to try “{label}”. Watch the control screen for feedback.")
                    except Unavailable:
                        answer["text"]=(confirmation(cue,lang,False) if cue else choose(lang,"这次没有收到头屏确认。","There was no confirmation from the head display."))
                return self.reply(200,answer)
            if self.path=="/api/agent/dismiss":
                return self.reply(200,{"dismissed":app.dismiss_suggestion(body.get("id"))})
            if self.path=="/api/face": return self.reply(200,app.expression(body.get("face"),body.get("session")))
            if self.path in ("/api/cue","/api/press","/api/renew","/api/release"):
                rid,key=body.get("id"),body.get("grip")
                if not isinstance(rid,str) or not re.fullmatch("[a-f0-9]{32}",rid): raise ValueError("无效编号")
                if self.path!="/api/cue" and (not isinstance(key,str) or not re.fullmatch("[a-f0-9]{32}",key)):
                    raise ValueError("无效的按键")
                if self.path=="/api/renew": return self.reply(200,{"live":app.renew_drive(rid,key,body.get("seq"))})
                if self.path=="/api/release": return self.reply(200,{"matched":app.release_drive(rid,key,body.get("cause"))})
                cue=body.get("cue")
                if not isinstance(cue,str) or (cue in DIRECTIONS)!=(self.path=="/api/press"):
                    raise ValueError("方向键需要按住")
                suggestion=body.get("suggestion")
                if suggestion is not None and (not isinstance(suggestion,str) or not re.fullmatch("[a-f0-9]{32}",suggestion)):
                    raise ValueError("无效的建议")
                fresh=app.submit_from_panel(body.get("session"),cue,rid,grip=key if self.path=="/api/press" else None,
                                            previous=body.get("previous"),**({"suggestion":suggestion} if suggestion else {}))
                return self.reply(202 if fresh else 200,{"request_id":rid,"new":fresh})
            if self.path=="/api/stop": return self.reply(200,{"request_id":app.stop()})
            if self.path=="/api/resume": app.resume(); return self.reply(200,{"ok":True})
            if self.path in ("/api/connect","/api/start"): return self.reply(202,app.ensure_target())
            return self.reply(404,{"error":"未找到"})
        except Unavailable as e: return self.reply(409,{"error":str(e)})
        except (ValueError,TypeError): return self.reply(400,{"error":"无效的控制请求"})
