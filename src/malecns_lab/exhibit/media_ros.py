"""Lazy AimDK camera and head-screen adapter. Isolated ROS context, no motor clients."""
from contextlib import contextmanager
import re
import secrets
import sys
import threading
import time

from .speech import CUES, cue_text
from .media import CAMERA_TOPIC, FACES, FRESH, PC3_DIR, FrameCache, media_listener


def receive_compressed(cache, msg, ros_now):
    # Measure the sensor timestamp in its ROS clock, carry only *age* across hosts.
    stamp = msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec
    lag = (ros_now - stamp) / 1e9
    if 0 <= lag < FRESH:
        cache.put(msg.data, stamp, time.monotonic()-lag)


class RosMedia:
    def __init__(self, stop, *, voice_enabled=False, wireless=False):
        from .voice.lane import BoardAudio
        self.audio = BoardAudio() if voice_enabled else None
        self.owns_touch = wireless or voice_enabled
        self.touch_events = (self.audio or BoardAudio()) if self.owns_touch else None
        self.stop, self.cache = stop, FrameCache()
        self.lock, self.playing = threading.Lock(), threading.Lock()
        self.thread = self.ros = None
        self.touch_guard = threading.Lock()
        self.touch_owner, self.touch_blocked_until, self.touch_busy_until = None, 0., 0.
        self.language = "zh"
        self.encoder = None
        if wireless:
            try:
                import cv2, numpy as np
                def pack(jpeg):
                    frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
                    if frame is None: return jpeg
                    h,w = frame.shape[:2]
                    if w > 960:
                        frame = cv2.resize(frame, (960,max(1,round(h*960/w))), interpolation=cv2.INTER_AREA)
                    ok, data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 64])
                    return data.tobytes() if ok and data.size < len(jpeg) else jpeg
                self.encoder = pack
            except ImportError: pass
        self.thought_request = None
        self.tts = None
        self.tts_lock = threading.Lock()
        self.retry_at = self.last_view = 0.

    def wake(self):
        with self.lock:
            if self.stop.is_set(): return
            if not (self.thread and self.thread.is_alive()) and time.monotonic() >= self.retry_at:
                self.retry_at = time.monotonic() + 8
                self.thread = threading.Thread(target=self.run, daemon=True)
                self.thread.start()

    def frame(self):
        self.last_view = time.monotonic()
        self.wake()
        jpeg, age = self.cache.get()
        if not jpeg or not self.encoder or len(jpeg) < 48*1024: return jpeg, age
        start = time.monotonic()
        try: jpeg = self.encoder(jpeg)
        except Exception: pass  # An optional JPEG codec must not take down the camera.
        return jpeg, age + time.monotonic() - start

    def run(self):
        ctx = node = executor = audio = touch = None
        audio_retry = 0.
        try:
            import rclpy
            from rclpy.context import Context
            from rclpy.node import Node
            from rclpy.executors import SingleThreadedExecutor
            from rclpy.signals import SignalHandlerOptions
            from rclpy.qos import qos_profile_sensor_data
            ctx = Context(); rclpy.init(args=[], context=ctx, signal_handler_options=SignalHandlerOptions.NO)
            node = Node("malecns_exhibit_media", context=ctx)
            executor = SingleThreadedExecutor(context=ctx); executor.add_node(node)
            try:
                from sensor_msgs.msg import CompressedImage
            except ImportError: CompressedImage = None
            clients = []
            try:
                from aimdk_msgs.srv import PlayVideo
                for name in ("/face_ui_proxy/play_video", "/aimdk_5Fmsgs/srv/PlayVideo"):
                    clients.append(node.create_client(PlayVideo, name))
            except ImportError: PlayVideo = None  # Camera and expression capability are independent.
            try:
                from aimdk_msgs.srv import PlayTts
                self.tts = (node, PlayTts, node.create_client(PlayTts, "/aimdk_5Fmsgs/srv/PlayTts"))
            except ImportError: pass
            if self.audio:
                try:
                    from aimdk_msgs.msg import PlayStateChange
                    # X2 HAL publishes BEST_EFFORT. A default reliable reader
                    # never matches it; use volatile samples (no old start/end).
                    node.create_subscription(PlayStateChange, "/aima/hal/audio/play_state",
                        lambda m:self.audio.playback_state(m.pkg_name,m.state.value), qos_profile_sensor_data)
                except ImportError: pass  # Duration guard also works without HAL events.
            self.ros = node, PlayVideo, clients
            if self.owns_touch:
                from .voice.aimdk import HeadTouch
                try: touch=HeadTouch(node,self.touch_events,qos_profile_sensor_data,self._head_touch)
                except ImportError: pass  # Missing touch schema must not disable other media.
            sub = None
            def on_image(msg):
                receive_compressed(self.cache, msg, node.get_clock().now().nanoseconds)
            while not self.stop.is_set() and ctx.ok():
                if self.owns_touch:self._tick_thinking()
                viewing = time.monotonic()-self.last_view < 2.5 and self.last_view > 0
                if viewing and sub is None and CompressedImage is not None:
                    sub = node.create_subscription(CompressedImage, CAMERA_TOPIC, on_image, qos_profile_sensor_data)
                elif not viewing and sub is not None:
                    node.destroy_subscription(sub); sub = None; self.cache.get()
                if self.audio is not None:
                    if audio is None and time.monotonic()>=audio_retry:
                        from .voice.aimdk import AimAudio
                        try: audio=AimAudio(node,self.audio,qos_profile_sensor_data)
                        except ImportError: audio_retry=time.monotonic()+10
                    if audio:audio.sync_capture()
                executor.spin_once(timeout_sec=.05)
        except Exception as exc:
            print(f"媒体接口未就绪：{exc}", file=sys.stderr, flush=True)
        finally:
            self.ros = self.tts = self.thought_request = None
            if touch:touch.close()
            if audio:audio.close()
            if executor: executor.shutdown()
            if node: node.destroy_node()
            if ctx and ctx.ok(): ctx.shutdown()

    def set_language(self, language):
        if language not in ("zh","en"): raise ValueError("unsupported speech language")
        self.language = language
        return True

    def speak_cue(self, face, language=None):
        return face in FACES and self.speak(cue_text(face, language or self.language))

    def speak(self, text):
        """Submit once to the system voice, off the ROS executor. ACK is not playback completion."""
        binding = self.tts
        if not binding or self.stop.is_set() or not self.tts_lock.acquire(blocking=False):
            return False
        try:
            node, typ, client = binding
            if not client.service_is_ready(): return False
            req = typ.Request()
            req.header.header.stamp = node.get_clock().now().to_msg()
            speech = req.tts_req
            speech.text, speech.domain, speech.trace_id = text, "malecns_pip", secrets.token_hex(16)
            speech.priority_level.value, speech.priority_weight, speech.is_interrupted = 6, 0, False
            # Some firmware returns 0 ms. Guard capture on uncertain ACKs as well;
            # never feed the robot's own reply back into recognition or replay it.
            units = re.findall(r"[A-Za-z0-9]+|[^\x00-\x7f\s]", text)
            fallback = 1.2 + .45*len(units)
            is_wake=text==CUES['wake']
            fence=self.audio.begin_speech(fallback+.55,wake=is_wake) if self.audio else None
            future = client.call_async(req)
            done = threading.Event(); future.add_done_callback(lambda _: done.set())
            if not done.wait(.55):
                client.remove_pending_request(future)
                return False
            result = future.result().tts_resp
            if result.is_success is not True:return False
            duration = result.estimated_duration / 1000 if result.estimated_duration else fallback
            if self.audio:
                # Some builds omit the echoed request identifiers. Only the fixed
                # wake cue has a measured guard for this case; it still needs a
                # fresh, exclusive physical TTS start/end. Never trust ACK alone.
                identity=(result.domain,result.trace_id)
                matching=(identity==(speech.domain,speech.trace_id) or
                          (is_wake and result.text in ('',text) and
                           result.domain in ('',speech.domain) and not result.trace_id))
                self.audio.confirm_speech(fence,duration+.55,matching)
            return True
        except Exception:
            return False
        finally:
            self.tts_lock.release()

    def _tick_thinking(self):
        # A missing film or unavailable head service must not interrupt camera or microphone.
        try:
            if self.thought_request:
                client,future,deadline=self.thought_request
                if not future.done():
                    if time.monotonic()<deadline:return
                    client.remove_pending_request(future)
                self.thought_request=None
            if self.audio is None:return
            if self.audio.take_listen_face():
                self._submit_face("voice_listen")
            else:
                self.audio.show_thinking_if_due(lambda:self._submit_face("thinking"))
        except Exception:
            self.thought_request=None

    def touch_gate(self, owner, block):
        # Paired host only. An old owner's release cannot clear a newer owner's lease.
        with self.touch_guard:
            now=time.monotonic()
            if block and (self.touch_busy_until>now or self.touch_blocked_until>now and self.touch_owner!=owner):
                return False
            if not block and self.touch_owner!=owner: return False
            self.touch_owner=owner if block else None
            self.touch_blocked_until=now+10. if block else 0.
            return True

    def _head_touch(self):
        with self.touch_guard:
            if time.monotonic() < self.touch_blocked_until: return
            self.touch_busy_until=time.monotonic()+3.

        # Local sensor edge: play one silent smile and one existing line, even
        # with the chat closed. Never wait for TTS on the ROS executor.
        try: self._submit_face("head_touch")
        except (OSError,RuntimeError,ValueError): pass  # Speech is independent of a missing screen.
        finally:
            threading.Thread(target=self.speak,args=(cue_text("head_touch", self.language),),daemon=True).start()

    def _submit_face(self, face):
        request=self._start_video(face)
        if request:self.thought_request=(*request,time.monotonic()+.85)

    def _start_video(self, face):
        """Enqueue one known silent video without waiting on the ROS executor."""
        if face not in (*FACES,"thinking","voice_listen","head_touch") or not self.ros or self.stop.is_set():return None
        node,typ,clients=self.ros
        client=next((c for c in clients if c.service_is_ready()),None)
        if not client:return None
        req=typ.Request()
        req.header.header.stamp=node.get_clock().now().to_msg()
        req.video_path=f"{PC3_DIR}/{face}.mp4"
        req.mode,req.priority=1,1
        return client,client.call_async(req)

    def play(self, face):
        if face not in FACES or not self.playing.acquire(blocking=False): return False
        try:
            self.wake()
            if self.audio:self.audio.suppress_thinking(3.)
            request=self._start_video(face)
            if not request:return False
            client,future=request
            done = threading.Event(); future.add_done_callback(lambda _: done.set())
            if not done.wait(.85):
                client.remove_pending_request(future); return False
            response = future.result()
            return response is not None and response.success is True
        except Exception:
            return False
        finally: self.playing.release()


@contextmanager
def media_lane(**options):
    stop = threading.Event()
    backend = RosMedia(stop, wireless=bool(options.get("cfg")), voice_enabled=(options.get("cfg") or {}).get("voice_enabled") is True)
    if backend.owns_touch:backend.wake()
    def listen():
        try: media_listener(stop, backend, **options)
        except (OSError, ValueError) as exc:
            print(f"媒体通道未启动：{exc}", file=sys.stderr, flush=True)
    worker = threading.Thread(target=listen, daemon=True); worker.start()
    try: yield
    finally: stop.set(); worker.join(timeout=1)
