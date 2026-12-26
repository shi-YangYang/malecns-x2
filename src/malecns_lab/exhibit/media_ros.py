"""Lazy AimDK camera and head-screen adapter. Isolated ROS context, no motor clients."""
from contextlib import contextmanager
import re
import secrets
import sys
import threading
import time

from .speech import CUES, cue_text
from .media import BACKUP_CAMERA_TOPIC, CAMERA_TOPIC, FACES, FRESH, PC3_DIR, FrameCache, media_listener


def receive_compressed(cache, msg, ros_now):
    # Measure the sensor timestamp in its ROS clock, carry only *age* across hosts.
    stamp = msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec
    lag = (ros_now - stamp) / 1e9
    if 0 <= lag < FRESH:
        cache.put(msg.data, stamp, time.monotonic()-lag)


class FrontCameras:
    """Always listen for the interaction camera while viewing. Use RGB-D color only for outages."""
    def __init__(self):
        self._reset()

    def _reset(self):
        self.primary, self.backup = FrameCache(), FrameCache()
        self.sub = self.backup_sub = None
        self.started = self.recovered = None

    def sync(self, node, image_type, qos, viewing):
        if not viewing:
            if self.sub is not None:
                node.destroy_subscription(self.sub)
                if self.backup_sub is not None:
                    node.destroy_subscription(self.backup_sub)
                self._reset()
            return

        def subscribe(topic, cache):
            def receive(msg):
                receive_compressed(cache, msg, node.get_clock().now().nanoseconds)
            return node.create_subscription(image_type, topic, receive, qos)

        now = time.monotonic()
        if self.sub is None:
            self.sub = subscribe(CAMERA_TOPIC, self.primary)
            self.started = now

        # A discovered publisher can be silent. Decide from actual recent frames.
        jpeg, age = self.primary.get()
        if not jpeg or age > FRESH / 2:
            self.recovered = None
            if self.backup_sub is None and now - self.started >= FRESH:
                self.backup_sub = subscribe(BACKUP_CAMERA_TOPIC, self.backup)
        elif self.backup_sub is not None:
            # Show the first good primary frame immediately, but don't churn the
            # backup subscription if only one frame arrives and the feed stalls.
            if self.recovered is None:
                self.recovered = now
            elif now - self.recovered >= FRESH:
                node.destroy_subscription(self.backup_sub)
                self.backup_sub = None
                self.backup = FrameCache()

    def latest(self):
        jpeg, age = self.primary.get()
        if jpeg:
            return jpeg, age, False
        jpeg, age = self.backup.get()
        return jpeg, age, True


def encode_frame(jpeg, *, backup=False):
    import cv2
    import numpy as np
    # The interaction feed is 2688 × 1944. Decode it at half size. The backup
    # is 1280 × 720 and mounted 180° apart; normalize before the shared UI mirror.
    flag = cv2.IMREAD_COLOR if backup else cv2.IMREAD_REDUCED_COLOR_2
    frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), flag)
    if frame is None:
        return None
    h, w = frame.shape[:2]
    if w > 960:
        frame = cv2.resize(frame, (960, max(1, round(h * 960 / w))), interpolation=cv2.INTER_AREA)
    if backup:
        frame = cv2.rotate(frame, cv2.ROTATE_180)
    ok, data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 64])
    if ok and (backup or data.size < len(jpeg)):
        return data.tobytes()
    return None if backup else jpeg


class RosMedia:
    def __init__(self, stop, *, voice_enabled=False, wireless=False):
        from .voice.lane import BoardAudio
        self.audio = BoardAudio() if voice_enabled else None
        self.owns_touch = wireless or voice_enabled
        self.touch_events = (self.audio or BoardAudio()) if self.owns_touch else None
        self.stop, self.cameras = stop, FrontCameras()
        self.lock, self.playing = threading.Lock(), threading.Lock()
        self.thread = self.ros = None
        self.language = "zh"
        self.wireless = wireless
        self.encoder = encode_frame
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
        jpeg, age, backup = self.cameras.latest()
        if not jpeg or (not backup and (not self.wireless or len(jpeg) < 48 * 1024)):
            return jpeg, age
        start = time.monotonic()
        try:
            jpeg = self.encoder(jpeg, backup=backup)
        except Exception:
            # Only the primary JPEG is already in display orientation.
            if backup:
                return None, 0.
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
            self.cameras = FrontCameras()
            while not self.stop.is_set() and ctx.ok():
                if self.owns_touch:self._tick_thinking()
                viewing = time.monotonic()-self.last_view < 2.5 and self.last_view > 0
                if CompressedImage is not None:
                    self.cameras.sync(node, CompressedImage, qos_profile_sensor_data, viewing)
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

    def narrate(self, text):
        return self.speak(text, expressive=True)

    def speak(self, text, *, expressive=False):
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
            fence=self.audio.begin_speech(fallback+.55,wake=is_wake,expressive=expressive and not is_wake) if self.audio else None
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
            elif not self.audio.show_speaking_if_due(self._submit_face):
                self.audio.show_thinking_if_due(self._submit_face)
        except Exception:
            self.thought_request=None

    def _head_touch(self):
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
