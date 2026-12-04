"""Simulation frame, physical camera and head-display expression endpoints."""
import time


def arena(handler, query):
    return handler.reply(200, handler.server.app.arena_frame(query.get("session", [""])[0]))


def simulation_frame(handler, query):
    frame = handler.server.app.camera()
    if frame:
        return handler.reply(200, frame, "image/png")
    return handler.reply(503, {"error": "没有可用画面"})


def robot_camera(handler, query):
    start = time.monotonic()
    frame = handler.server.app.real_camera(query.get("session", [""])[0])
    if not frame:
        return handler.reply(503, {"error": "暂无实时画面"})
    return handler.reply(200, frame[0], "image/jpeg", {
        "X-Frame-Ttl-Ms": str(frame[1]),
        "X-Frame-Work-Ms": str(int((time.monotonic() - start) * 1000)),
    })


def expression(server, body):
    if body.get("preview_only") is True and server.app.mode != "dev":
        return 409, {"error": "此请求只用于本机表情预览"}
    face = body.get("face")
    result = server.app.expression(face, body.get("session"))
    voice = getattr(server, "voice", None)
    if voice and result["status"] == "preview":
        voice.cue(voice.begin(), face)
    return 200, result
