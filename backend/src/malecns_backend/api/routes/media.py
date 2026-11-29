"""Simulation frame, physical camera and head-display expression endpoints."""
import time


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
    return 200, server.app.expression(body.get("face"), body.get("session"))
