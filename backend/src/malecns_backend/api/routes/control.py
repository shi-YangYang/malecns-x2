"""Validate control-panel commands before handing them to the existing session."""
import re

from malecns_lab.exhibit.drive import DIRECTIONS


def _identifier(body, field, message):
    value = body.get(field)
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise ValueError(message)
    return value


def _submit(server, body, *, held):
    rid = _identifier(body, "id", "无效编号")
    grip = _identifier(body, "grip", "无效的按键") if held else None
    cue = body.get("cue")
    if not isinstance(cue, str) or (cue in DIRECTIONS) != held:
        raise ValueError("方向键需要按住")
    suggestion = body.get("suggestion")
    if suggestion is not None:
        _identifier(body, "suggestion", "无效的建议")
    fresh = server.app.submit_from_panel(
        body.get("session"), cue, rid, grip=grip, previous=body.get("previous"),
        **({"suggestion": suggestion} if suggestion else {}),
    )
    return (202 if fresh else 200), {"request_id": rid, "new": fresh}


def cue(server, body):
    return _submit(server, body, held=False)


def press(server, body):
    return _submit(server, body, held=True)


def renew(server, body):
    rid = _identifier(body, "id", "无效编号")
    grip = _identifier(body, "grip", "无效的按键")
    return 200, {"live": server.app.renew_drive(rid, grip, body.get("seq"))}


def release(server, body):
    rid = _identifier(body, "id", "无效编号")
    grip = _identifier(body, "grip", "无效的按键")
    return 200, {"matched": server.app.release_drive(rid, grip, body.get("cause"))}


def stop(server, body):
    return 200, {"request_id": server.app.stop()}


def resume(server, body):
    server.app.resume()
    return 200, {"ok": True}


def connect(server, body):
    return 202, server.app.ensure_target()
