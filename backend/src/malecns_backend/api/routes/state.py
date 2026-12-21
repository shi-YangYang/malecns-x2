"""Snapshot and SSE event feed used by both screens."""
import json


def screen_snapshot(server):
    if guard := getattr(server, "autonomy", None):
        with guard.lock:
            state = {**server.app.snapshot(), "operation":guard.state()}
    else:
        state = server.app.snapshot()
    if meter := getattr(server, "energy", None):
        state = {**state, "energy": meter.value}
    if getattr(server, "voice", None) and server.app.mode == "dev":
        return {**state, "voice_preview": True}
    return state


def snapshot(handler, query):
    server = handler.server
    if query.get("view")==["wall"]:
        return handler.reply(200,{**screen_snapshot(server),"cloud_chat":False})
    key = server.chat_token if query.get("view") == ["display"] else server.token
    return handler.reply(200, {**screen_snapshot(server), "token": key, "cloud_chat": server.agent.cloud})


def events(handler, query):
    try:
        cursor = int(handler.headers.get("Last-Event-ID") or query.get("since", ["0"])[0])
    except ValueError:
        return handler.reply(400, {"error": "无效事件编号"})

    synced = query.get("sync") == ["1"]
    app = handler.server.app
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.close_connection = True
    dev_screen = app.mode == "dev" and query.get("view") == ["control"]
    real_panel = synced and app.mode == "real" and query.get("view") == ["control"]
    meter = getattr(handler.server, "energy", None) if synced and query.get("view") != ["control"] else None
    reconcile = False
    if dev_screen:
        app.dev_screen(True)
    try:
        handler.wfile.write(b"retry: 800\n\n")
        if synced:
            state = screen_snapshot(handler.server)
            cursor = state["seq"]
            last_energy = state.get("energy")
            payload = json.dumps({"kind":"snapshot", "seq":cursor, "data":state}, ensure_ascii=False)
            handler.wfile.write(f"id: {cursor}\ndata: {payload}\n\n".encode())
        handler.wfile.flush()
        while not app.closing.is_set():
            rows = app.events_after(cursor)
            # A missed final link event leaves no later sequence gap for the panel
            # to detect. Replace just the next idle heartbeat with a full snapshot.
            if not rows and reconcile:
                state = screen_snapshot(handler.server)
                if state["seq"] == cursor:  # Never advance past a concurrently published input.
                    rows = [{"kind": "snapshot", "seq": cursor, "data": state}]
                    reconcile = False
            for row in rows:
                if real_panel and row["kind"] == "system" and (
                        "target_status" in row["data"] or "arena_tracking" in row["data"] or "available_dances" in row["data"]):
                    reconcile = True
                cursor = row["seq"]
                payload = json.dumps(row, ensure_ascii=False)
                handler.wfile.write(f"id: {cursor}\ndata: {payload}\n\n".encode())
            # Mood belongs to the screens, not the numbered robot journal.
            # Heartbeats carry it during idle time and alongside a busy stream.
            if meter and (value := meter.value) != last_energy:
                payload = json.dumps({"kind": "heartbeat", "energy": value})
                handler.wfile.write(f"data: {payload}\n\n".encode())
                last_energy = value
            elif not rows:
                handler.wfile.write(b'data: {"kind":"heartbeat"}\n\n' if synced else b": heartbeat\n\n")
            handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        if dev_screen:
            app.dev_screen(False)
