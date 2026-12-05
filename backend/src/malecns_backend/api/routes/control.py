"""Validate control-panel commands before handing them to the existing session."""
import hmac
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
    if "suggestion" in body:
        raise ValueError("请在当前控制屏确认建议")
    fresh = server.app.submit_from_panel(
        body.get("session"), cue, rid, grip=grip, previous=body.get("previous"),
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
    guard = server.autonomy
    with guard.lock:
        guard.close()
        return 200, {"request_id": server.app.stop()}


def resume(server, body):
    server.app.resume()
    return 200, {"ok": True}


def connect(server, body):
    return 202, server.app.ensure_target()


def display_connect(server, body):
    """Open only the shared production link. Display credentials cannot submit or accept a move."""
    if body or (server.app.environment, server.app.mode) != ("production", "real"):
        raise ValueError("仅限展台连接，不接受动作参数")
    link = server.app.ensure_target()
    return 202, {"status": link["status"], "retry_after_ms": link["retry_after_ms"]}


def operation_mode(server, body):
    # Authorize explicit panel requests only; handset takeover and automatic release never use this route.
    if not re.fullmatch(r"[0-9]{4}", server.mode_pin):
        return 503, {"error": "模式密码未配置，请联系工作人员"}
    pin = body.get("pin")
    if not isinstance(pin, str) or not re.fullmatch(r"[0-9]{4}", pin) or not hmac.compare_digest(pin, server.mode_pin):
        return 403, {"error": "模式密码不正确"}
    return 200, server.autonomy.switch({k: v for k, v in body.items() if k != "pin"})


def operation_lease(server, body):
    return 200, server.autonomy.lease(body)
