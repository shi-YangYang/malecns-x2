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
        **({"walk_ticket":body["walk_ticket"]} if held and "walk_ticket" in body else {}),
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


def _pin_error(server, body):
    if not re.fullmatch(r"[0-9]{4}", server.mode_pin):
        return 503, {"error": "模式密码未配置，请联系工作人员"}
    pin = body.get("pin")
    if not isinstance(pin, str) or not re.fullmatch(r"[0-9]{4}", pin) or not hmac.compare_digest(pin, server.mode_pin):
        return 403, {"error": "模式密码不正确"}
    return None


def settings_unlock(server, body):
    if set(body) != {"pin"}:
        raise ValueError("无效的设置请求")
    if failure := _pin_error(server, body):
        return failure
    ticket = getattr(server.app, "walk_ticket", None)
    return 200, {"unlocked": True, **({"walk_ticket":ticket} if isinstance(ticket,str) else {})}


def walking_mode(server, body):
    if failure := _pin_error(server, body):
        return failure
    if set(body)!={"pin","session","revision","walking_revision","mode","confirmed"} or body["confirmed"] is not True:
        raise ValueError("需要明确确认行走模式")
    guard=server.autonomy
    with guard.lock:
        if guard.mode!="manual" or guard.rev!=body["revision"]:
            return 409, {"error":"连接或模式已更新，请重新进入设置"}
        return 200, server.app.set_walking_mode(body["session"],body["walking_revision"],body["mode"])


def calibrate_origin(server, body):
    if failure := _pin_error(server, body):
        return failure
    if set(body) != {"pin", "session", "revision", "confirmed"} or body["confirmed"] is not True:
        raise ValueError("需要明确确认标定")
    # HTTP admission owns this manual revision until the receiver answers.
    guard = server.autonomy
    with guard.lock:
        if guard.mode != "manual" or body["revision"] != guard.rev:
            return 409, {"error": "连接或模式已更新，请重新进入设置"}
    server.app.calibrate_origin(body["session"])
    return 200, {"calibrated": True}


def operation_mode(server, body):
    if failure := _pin_error(server, body):
        return failure
    request = {k: v for k, v in body.items() if k != "pin"}
    select = server.autonomy.select_profile if "profile" in request else server.autonomy.switch
    return 200, select(request)


def operation_lease(server, body):
    return 200, server.autonomy.lease(body)
