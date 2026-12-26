"""Real local HTTP, Unix sockets and pinned TLS. Only camera samples and AimDK are doubles."""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
import uuid

from malecns_lab.exhibit.http import Server
from malecns_lab.exhibit.live import LiveExhibit, Unavailable
from malecns_lab.exhibit.media import BACKUP_CAMERA_TOPIC, CAMERA_TOPIC, FACES, FRESH, FrameCache, MediaClient, PC3_DIR, local_socket, media_listener
from malecns_lab.exhibit.media_ros import RosMedia, receive_compressed
from malecns_lab.exhibit.pc2_wire import site, tls
from malecns_lab.exhibit.pc2_board import closed_receipt

ROOT=Path(__file__).resolve().parents[1]
JPEG=(ROOT/"tests/fixtures/media-chart.jpg").read_bytes()


class CameraAndScreen:
    def __init__(self):
        self.cache=FrameCache(); self.calls=[]; self.speech=[]
        self.head=RosMedia(threading.Event())
        self.head.wake=lambda:None
        class Video:
            @classmethod
            def Request(cls): return NS(header=NS(header=NS(stamp=None)))
        clock=NS(now=lambda:NS(to_msg=lambda:"ros-stamp"))
        self.head.ros=NS(get_clock=lambda:clock), Video, [NS(service_is_ready=lambda:True,call_async=self.request)]
    def request(self,req):
        self.calls.append((req.video_path,req.mode,req.priority))
        f=Future();f.set_result(NS(success=True));return f
    def frame(self): return self.cache.get()
    def play(self,key): return self.head.play(key)
    def speak_cue(self,key,language=None): self.speech.append(key);return True


@contextmanager
def local_http(app):
    with Server(0,app) as srv:
        t=threading.Thread(target=srv.serve_forever,kwargs={"poll_interval":.03});t.start()
        def http(method,path,data=None,headers=None,authorize=True):
            c=HTTPConnection("127.0.0.1",srv.server_port,timeout=3)
            try:
                h={"Content-Type":"application/json",**(headers or {})}
                if authorize:h.update(Origin=f"http://127.0.0.1:{srv.server_port}",**{"X-Exhibit-Token":srv.token})
                c.request(method,path,body=None if data is None else json.dumps(data),headers=h)
                r=c.getresponse();return r.status,dict(r.getheaders()),r.read()
            finally:c.close()
        try:yield http
        finally:srv.shutdown();t.join()


def media_app(sid,media,root):
    app=object.__new__(LiveExhibit)
    app.cv=threading.Condition();app.media=media;app.mode="real"
    app.speech_language="zh";app.speech_language_lock=threading.Lock();app.active=app.change=None;app._event=Mock()
    app.state={"session":sid,"sim":"ready","halted":False,"brain":"ready"}
    app.closing=threading.Event();app.proc=NS(poll=lambda:None);app.simroot=Path(root)
    app._robot_status=lambda *_:("ready",None,False)
    return app


class MediaTests(unittest.TestCase):
    def test_interaction_camera_fallback_recovery_and_disposal(self):
        # Independent sensor clocks: a later backup stamp must not block primary recovery.
        media = RosMedia(threading.Event(), wireless=True)
        media.wake = Mock()
        media.encoder = Mock(side_effect=lambda jpeg, *, backup: b"rotated" if backup else jpeg)
        cameras, live = media.cameras, {}
        node = Mock()
        def subscribe(_, topic, callback, qos):
            self.assertNotIn(topic, live)
            live[topic] = callback
            return topic
        node.create_subscription.side_effect = subscribe
        node.destroy_subscription.side_effect = live.pop
        def frame(topic, stamp):
            node.get_clock.return_value.now.return_value.nanoseconds = stamp * 10**9
            live[topic](NS(data=JPEG, header=NS(stamp=NS(sec=stamp, nanosec=0))))

        with patch("time.monotonic") as clock:
            def step(seconds, viewing=True):
                clock.return_value = seconds
                cameras.sync(node, object, None, viewing)
            step(1)
            self.assertEqual(set(live), {CAMERA_TOPIC})
            step(2)
            self.assertEqual(set(live), {CAMERA_TOPIC, BACKUP_CAMERA_TOPIC})
            frame(BACKUP_CAMERA_TOPIC, 50)
            self.assertEqual(media.frame()[0], b"rotated")
            frame(CAMERA_TOPIC, 10)
            self.assertEqual(media.frame()[0], JPEG)
            step(2.1)
            self.assertIn(BACKUP_CAMERA_TOPIC, live)  # a single sample is not stable
            step(3)
            self.assertIsNone(media.frame()[0])  # both stale
            frame(BACKUP_CAMERA_TOPIC, 51)
            self.assertEqual(media.frame()[0], b"rotated")
            for i in range(6):
                frame(CAMERA_TOPIC, 11 + i)
                step(3.1 + i * .22)
            self.assertEqual(set(live), {CAMERA_TOPIC})
            self.assertEqual(media.frame()[0], JPEG)
            step(5.5)
            frame(BACKUP_CAMERA_TOPIC, 52)
            self.assertEqual(media.frame()[0], b"rotated")
            step(5.6, viewing=False)
            self.assertFalse(live)
            self.assertIsNone(media.frame()[0])

    def test_backup_never_sends_an_upside_down_frame_on_codec_failure(self):
        media = RosMedia(threading.Event(), wireless=True)
        media.wake = Mock()
        media.cameras.backup.put(JPEG, 1)
        media.encoder = Mock(side_effect=ValueError("decode failed"))
        self.assertIsNone(media.frame()[0])
        media.encoder.assert_called_once_with(JPEG, backup=True)

    def test_overlapping_screens_share_one_fresh_capture_in_the_same_session(self):
        client=MediaClient()
        entered,joined,release=(threading.Event() for _ in range(3))
        class ObservedFuture(Future):
            def result(self,*args,**kw):
                if not self.done(): joined.set()
                return super().result(*args,**kw)
        def frame(*args):
            entered.set(); self.assertTrue(release.wait(2))
            return JPEG,320
        with patch("malecns_lab.exhibit.media.Future",ObservedFuture), \
             patch.object(client,"_request_one",side_effect=frame) as upstream, ThreadPoolExecutor(2) as pool:
            first=pool.submit(client.request,"session-A","frame")
            self.assertTrue(entered.wait(1))
            self.assertIsNone(client.request("session-B","frame"))
            second=pool.submit(client.request,"session-A","frame")
            try: self.assertTrue(joined.wait(1))
            finally: release.set()
            for job in (first,second):
                data,ttl=job.result(1);self.assertEqual(data,JPEG);self.assertTrue(0<ttl<=320)
            self.assertEqual(upstream.call_count,1);self.assertIsNone(client.pending_frame)

    def test_sensor_timestamp_controls_freshness_not_tcp_arrival(self):
        stamp=NS(sec=7,nanosec=0)
        msg=NS(data=JPEG+b"\x00"*17000,header=NS(stamp=stamp))
        cache=FrameCache()
        for malformed in (JPEG[:-2]+b"\x00"*8, JPEG+b"junk\x00"):
            cache.put(malformed,1);self.assertIsNone(cache.get()[0])
        for invalid in (6_999_999_999,8_000_000_000):
            receive_compressed(cache,msg,invalid);self.assertIsNone(cache.get()[0])
        receive_compressed(cache,msg,7_600_000_000)
        data,age=cache.get();self.assertEqual(data,JPEG);self.assertGreaterEqual(age,.6)
        receive_compressed(cache,msg,7_010_000_000)
        self.assertGreaterEqual(cache.get()[1],age)

    def test_wired_live_and_paired_tls_are_the_same_media_contract(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);sid=uuid.uuid4().hex
            with socket.socket() as reserve:
                reserve.bind(("127.0.0.1",0));port=reserve.getsockname()[1]
            (root/"graph.json").write_text(json.dumps({"graph_sha256":"a"*64}))
            subprocess.run([sys.executable,str(ROOT/"scripts/pair_pc2.py"),"--out",str(root/"pair"),"--ip","127.0.0.1",
                        "--media-port",str(port),"--pc2-state-dir","/unused","--build-report",str(root/"graph.json")],
                        check=True,capture_output=True)
            pair=root/"pair"/"9000p"/"site.json"; board=site(root/"pair"/"pc2"/"site.json")
            for config in (None,pair):
                with self.subTest(transport="paired" if config else "wired"):
                    backend=CameraAndScreen();stop=threading.Event();client=MediaClient(config)
                    opts={"cfg":board,"context":tls(board,server=True),"receipt":lambda p,r:closed_receipt(root,p,r)} if config else {"sid":sid}
                    app=media_app(sid,client,root)
                    th=threading.Thread(target=media_listener,args=(stop,backend),kwargs=opts);th.start()
                    try:
                        backend.cache.put(JPEG,1)
                        until=time.monotonic()+1
                        while client.request(sid,"frame") is None and time.monotonic()<until: time.sleep(.01)
                        with local_http(app) as http:
                            path="/api/camera.jpg?session="+sid
                            app.state["sim"]="waiting"   # camera is read-only even when motion isn't ready
                            code,headers,data=http("GET",path)
                            self.assertEqual((code,headers.get("Content-Type"),data),(200,"image/jpeg",JPEG))
                            self.assertTrue(0<int(headers["X-Frame-Ttl-Ms"])<=FRESH*1000)
                            self.assertGreaterEqual(int(headers["X-Frame-Work-Ms"]),0)
                            if config:
                                sock=client.stream[2]
                                self.assertEqual(http("GET",path)[0],200);self.assertIs(client.stream[2],sock)
                            self.assertEqual(http("GET",path+"0")[0],503)
                            b={"face":"hearts","session":sid}
                            self.assertEqual(http("POST","/api/face",b,authorize=False)[0],403)
                            self.assertEqual(http("POST","/api/face",{**b,"face":"../other.mp4"})[0],400)
                            self.assertEqual(json.loads(http("POST","/api/face",b)[2]),{"status":"accepted","speech_accepted":True})
                            self.assertEqual(backend.calls,[(f"{PC3_DIR}/hearts.mp4",1,1)])
                            self.assertEqual(backend.speech,["hearts"])
                            app.state["halted"]=True
                            self.assertEqual(http("POST","/api/face",b)[0],409)
                            backend.cache.put(JPEG,2,time.monotonic()-2)
                            backend.cache.put(JPEG,2)  # duplicate is not a new picture
                            self.assertEqual(http("GET",path)[0],503)
                            backend.cache.put(JPEG,3)
                            self.assertEqual(http("GET",path)[2],JPEG)
                            if config:
                                peer=uuid.uuid4().hex;rid=uuid.uuid4().hex
                                state=root/("interactive-pc2-"+peer)/("robot-"+peer)
                                req=state/"requests"/rid;req.mkdir(parents=True)
                                done={"session":peer,"request_id":rid,"target":"real","phase":"stopped","stopped":True,"message":"已停稳","end":"release"}
                                (req/"done.json").write_text(json.dumps(done))
                                self.assertIsNone(client.request(sid,"receipt",peer=peer,id=rid))
                                (state/"wire-closed.json").write_text(json.dumps({"session":peer,"request_id":rid}))
                                self.assertEqual(client.request(sid,"receipt",peer=peer,id=rid),done)
                                self.assertIsNone(client.request(sid,"receipt",peer=peer,id=uuid.uuid4().hex))
                                host_case=root/"host-case";host_case.mkdir()
                                (root/"failure.json").write_text("{}")
                                app.proc=None;app.pc2_client=config;app.press_pc2=peer;app._finish=Mock()
                                app._await_feedback(rid,host_case,root,"right")
                                app._finish.assert_called_once_with(rid,"stopped","已停稳",stopped=True,end="release",receipt_recovered=True)
                                self.assertEqual(json.loads((host_case/"done.json").read_text())["session"],sid)
                                settings=json.loads(config.read_text());settings["peer_sha256"]="0"*64
                                wrong=config.with_name("wrong.json");wrong.write_text(json.dumps(settings))
                                self.assertIsNone(MediaClient(wrong).request(sid,"face",face="wink"))
                            self.assertEqual(len(backend.calls),1)
                    finally: client.close();stop.set();th.join(2)
                    self.assertIsNone(app.real_camera(sid))
                    if not config: self.assertFalse(Path(local_socket(sid)).exists())

    def test_local_preview_clip_ranges_and_real_negative_receipt(self):
        app=media_app(None,None,".");app.mode="dev"
        with local_http(app) as http:
            for key in FACES:
                with app.cv, patch("time.monotonic",return_value=float("inf")):app._expire_face()
                response=http("POST","/api/face",{"face":key})
                self.assertEqual(json.loads(response[2]),{"status":"preview"})
                status,h,b=http("GET",f"/static/faces/{key}.mp4",headers={"Range":"bytes=4-7"})
                self.assertEqual((status,h["Content-Type"],b),(206,"video/mp4",b"ftyp"))
                self.assertEqual(http("GET",f"/static/faces/{key}.png")[2][:8],b"\x89PNG\r\n\x1a\n")
            self.assertEqual(http("GET","/static/faces/private.mp4")[0],404)
            self.assertEqual(http("GET","/static/faces/wink.mp4",headers={"Range":"bytes=99999999-"})[0],416)
        with tempfile.TemporaryDirectory() as d:
            sid=uuid.uuid4().hex
            app=media_app(sid,Mock(request=Mock(return_value=False)),d)
            with self.assertRaises(Unavailable):app.expression("curious",sid)
            def change(*_a,**_k):
                app.state["session"]=uuid.uuid4().hex
                return JPEG,400
            app.media.request=change
            self.assertIsNone(app.real_camera(sid))

    def test_wireless_ready_keeps_pause_visible_and_faces_require_real_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            sid=uuid.uuid4().hex
            media=Mock()
            app=media_app(sid,media,d)
            app.pc2_client=True; app.active=None; app._event=Mock()
            app.state["halted"]=True
            with app.cv:
                app._sim_status("ready",wireless_connected=True)
            status=app._event.call_args.kwargs
            self.assertTrue(status["wireless_connected"])
            self.assertTrue(status["halted"])
            with local_http(app) as http:
                def face(session):
                    status,_,body=http("POST","/api/face",{"face":"starry","session":session})
                    return status,json.loads(body)
                self.assertEqual(face(sid),(409,{"error":"需现场确认，表情没有发送。"}))
                media.request.assert_not_called()
                app.resume()
                app._event.assert_called_with("system",halted=False)
                self.assertEqual(face("old")[0],409)
                app.state["sim"]="waiting"
                media.request.assert_not_called()
                for receipt in (False,None,True,{"accepted":True,"speech_accepted":False},{"accepted":True,"speech_accepted":True}):
                    with app.cv, patch("time.monotonic",return_value=float("inf")):app._expire_face()
                    media.request.reset_mock(); media.request.return_value=receipt
                    result=face(sid)
                    expected=(200,{"status":"accepted","speech_accepted":isinstance(receipt,dict) and receipt["speech_accepted"]}) if receipt else (409,{"error":"没收到播放回执，请先看一下机器人头屏。"})
                    self.assertEqual(result,expected)
                    media.request.assert_called_once_with(sid,"face",face="starry",voice_receipt=True,language="zh")

    def test_node_uses_ack_not_future_presence_and_never_retries(self):
        backend=CameraAndScreen();node,typ,clients=backend.head.ros;c=clients[0]
        for result in (False,None):
            c.call_async=Mock()
            f=Future()
            if result is not None:f.set_result(NS(success=result))
            c.call_async.return_value=f;c.remove_pending_request=Mock()
            self.assertFalse(backend.play("wink"));self.assertEqual(c.call_async.call_count,1)
            self.assertEqual(c.remove_pending_request.called,result is None)


if __name__=="__main__":unittest.main()
