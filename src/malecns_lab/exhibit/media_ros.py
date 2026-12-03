"""Lazy AimDK camera and head-screen adapter. Isolated ROS context, no motor clients."""
from contextlib import contextmanager
import sys
import threading
import time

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
        self.stop, self.cache = stop, FrameCache()
        self.lock, self.playing = threading.Lock(), threading.Lock()
        self.thread = self.ros = None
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
        self.audio_file = None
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
        ctx = node = executor = audio = None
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
                from aimdk_msgs.srv import PlayAudioFile
                self.audio_file = (node, PlayAudioFile, node.create_client(PlayAudioFile, "/aimdk_5Fmsgs/srv/PlayAudioFile"))
            except ImportError: pass
            self.ros = node, PlayVideo, clients
            sub = None
            def on_image(msg):
                receive_compressed(self.cache, msg, node.get_clock().now().nanoseconds)
            while not self.stop.is_set() and ctx.ok():
                if self.audio is not None:self._tick_thinking()
                viewing = time.monotonic()-self.last_view < 2.5 and self.last_view > 0
                if viewing and sub is None and CompressedImage is not None:
                    sub = node.create_subscription(CompressedImage, CAMERA_TOPIC, on_image, qos_profile_sensor_data)
                elif not viewing and sub is not None:
                    node.destroy_subscription(sub); sub = None; self.cache.get()
                if self.audio is not None:
                    if self.audio.active and audio is None and time.monotonic()>=audio_retry:
                        from .voice.aimdk import AimAudio
                        try: audio=AimAudio(node,self.audio,qos_profile_sensor_data)
                        except ImportError: audio_retry=time.monotonic()+10
                executor.spin_once(timeout_sec=.05)
        except Exception as exc:
            print(f"媒体接口未就绪：{exc}", file=sys.stderr, flush=True)
        finally:
            self.ros = self.audio_file = self.thought_request = None
            if audio:audio.close()
            if executor: executor.shutdown()
            if node: node.destroy_node()
            if ctx and ctx.ok(): ctx.shutdown()

    def speak_cue(self, face):
        """Play one installed PC3 WAV after video admission, without opening a mic."""
        binding = self.audio_file
        if face not in FACES or not binding or self.stop.is_set(): return False
        try:
            node, typ, client = binding
            if not client.service_is_ready(): return False
            req = typ.Request()
            req.file.pkg_name, req.file.file_name = "malecns_face", face + ".wav"
            req.file.file_path = PC3_DIR + "/cues/"
            req.file.priority, req.file.priority_weight = 6, 0
            req.request.header.stamp = node.get_clock().now().to_msg()
            future = client.call_async(req)
            done = threading.Event(); future.add_done_callback(lambda _: done.set())
            if not done.wait(.65):
                client.remove_pending_request(future); return False
            # AimDK spells this field "reponse". It acknowledges the file request.
            return future.result().reponse.status.value == 1
        except Exception:
            return False

    def _tick_thinking(self):
        # A missing film or unavailable head service must not interrupt camera or microphone.
        try:
            if self.thought_request:
                client,future,deadline=self.thought_request
                if not future.done():
                    if time.monotonic()<deadline:return
                    client.remove_pending_request(future)
                self.thought_request=None
            self.audio.show_thinking_if_due(self._submit_thinking)
        except Exception:
            self.thought_request=None

    def _submit_thinking(self):
        request=self._start_video("thinking")
        if request:self.thought_request=(*request,time.monotonic()+.85)

    def _start_video(self, face):
        """Enqueue one known silent video without waiting on the ROS executor."""
        if face not in (*FACES,"thinking") or not self.ros or self.stop.is_set():return None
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
    if backend.audio is not None:backend.wake()
    def listen():
        try: media_listener(stop, backend, **options)
        except (OSError, ValueError) as exc:
            print(f"媒体通道未启动：{exc}", file=sys.stderr, flush=True)
    worker = threading.Thread(target=listen, daemon=True); worker.start()
    try: yield
    finally: stop.set(); worker.join(timeout=1)
