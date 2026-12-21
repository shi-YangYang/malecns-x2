"""Compose the two-screen server with the selected execution adapter."""
from datetime import datetime
import os
import signal
import threading
import uuid

from malecns_lab.exhibit.live import LiveExhibit

from .api.server import Server
from .local_voice import development_narrator


def serve(options, root):
    name = "interactive-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    output = (options.output or options.state_dir / name).resolve()
    # Bind before starting the execution worker: a second process cannot acquire it.
    server = Server(options.port, None, agent_env=root / ".env",
                    chat_db=options.state_dir / "chat" / "pip.sqlite3")
    try:
        if options.mode == "dev":
            launcher = root / "scripts/live_sim/start.sh"
        elif options.pc2_client:
            launcher = root / "scripts/pc2_client.py"
        else:
            launcher = root / "scripts/real_x2.py"
        app = LiveExhibit(
            options.reference.resolve(), options.sim_prefix.resolve(), launcher, output, options.idle_seconds,
            energy=server.energy, mode=options.mode, ros_python=options.ros_python, environment=options.environment,
            auto_start=options.environment != "production", pc2_client=options.pc2_client,
        )
        server.app = app
        from .spoken_runtime import SpokenRuntime
        server.voice = None
        speech = None
        config = os.environ.get("X2_SPOKEN_CONFIG")
        if config:
            try: speech = SpokenRuntime(server, root, config)
            except (OSError, ValueError, KeyError) as exc:
                # Voice is optional: a missing local audio bundle does not disable control.
                print(f"语音未启动：{exc}", flush=True)
        else:
            server.voice = development_narrator(root, options.mode)
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
        base = f"http://127.0.0.1:{server.server_port}"
        target = "MuJoCo" if options.mode == "dev" else "X2 实机"
        print(f"{options.environment} · {target}\n触摸板：{base}/display\n壁挂大屏：{base}/wall\n{output}", flush=True)
        try:
            server.serve_forever(poll_interval=.2)
        finally:
            server.autonomy.close()
            if speech:
                speech.close()
            elif server.voice:
                server.voice.close()
            app.close()
    finally:
        server.server_close()
