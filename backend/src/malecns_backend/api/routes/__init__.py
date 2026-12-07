"""The HTTP contract: exact paths and the token audience for each write."""
from dataclasses import dataclass
from typing import Callable

from . import control, guide, media, projection, state


@dataclass(frozen=True)
class Command:
    handle: Callable
    display_token: bool = False


READS = {
    "/api/projection": projection.view,
    "/api/state": state.snapshot,
    "/api/events": state.events,
    "/api/frame.png": media.simulation_frame,
    "/api/arena": media.arena,
    "/api/camera.jpg": media.robot_camera,
}

COMMANDS = {
    "/api/operator-settings": Command(control.settings_unlock),
    "/api/arena/walking-mode": Command(control.walking_mode),
    "/api/arena/calibrate": Command(control.calibrate_origin),
    "/api/operation-mode": Command(control.operation_mode),
    "/api/operation-lease": Command(control.operation_lease),
    "/api/agent/operation-lease": Command(control.operation_lease, display_token=True),
    "/api/projection": Command(projection.publish, display_token=True),
    "/api/connect": Command(control.connect),
    "/api/start": Command(control.connect),  # Existing clients.
    "/api/cue": Command(control.cue),
    "/api/press": Command(control.press),
    "/api/renew": Command(control.renew),
    "/api/release": Command(control.release),
    "/api/stop": Command(control.stop),
    "/api/resume": Command(control.resume),
    "/api/speech-language": Command(media.speech_language),
    "/api/agent/speech-language": Command(media.speech_language, display_token=True),
    "/api/face": Command(media.expression),
    "/api/agent/connect": Command(control.display_connect, display_token=True),
    "/api/agent/voice": Command(guide.voice_input, display_token=True),
    "/api/agent/chat": Command(guide.chat, display_token=True),
    "/api/agent/history": Command(guide.history, display_token=True),
    "/api/agent/follow": Command(guide.follow, display_token=True),
    "/api/agent/reset": Command(guide.reset_context, display_token=True),
    "/api/agent/accept": Command(guide.accept, display_token=True),
    "/api/agent/dismiss": Command(guide.dismiss, display_token=True),
}
