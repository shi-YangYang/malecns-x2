"""Snapshot and SSE event feed used by both screens."""
import json


def snapshot(handler, query):
    server = handler.server
    key = server.chat_token if query.get("view") == ["display"] else server.token
    return handler.reply(200, {**server.app.snapshot(), "token": key, "cloud_chat": server.agent.cloud})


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
    if dev_screen:
        app.dev_screen(True)
    try:
        handler.wfile.write(b"retry: 800\n\n")
        if synced:
            state = app.snapshot()
            cursor = state["seq"]
            payload = json.dumps({"kind":"snapshot", "seq":cursor, "data":state}, ensure_ascii=False)
            handler.wfile.write(f"id: {cursor}\ndata: {payload}\n\n".encode())
        handler.wfile.flush()
        while not app.closing.is_set():
            rows = app.events_after(cursor)
            for row in rows:
                cursor = row["seq"]
                payload = json.dumps(row, ensure_ascii=False)
                handler.wfile.write(f"id: {cursor}\ndata: {payload}\n\n".encode())
            if not rows:
                handler.wfile.write(b'data: {"kind":"heartbeat"}\n\n' if synced else b": heartbeat\n\n")
            handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        if dev_screen:
            app.dev_screen(False)
