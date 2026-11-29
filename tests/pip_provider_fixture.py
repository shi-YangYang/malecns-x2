"""A real loopback SSE transport; scripts choose chunks, never call a cloud or a device."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from unittest.mock import patch

from malecns_lab.exhibit.agent import VisitorAgent


def chunk(delta=None, finish=None):
    return {"choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}]}


def words(*parts):
    return [chunk({"role": "assistant", "reasoning_content": "internal test marker"}),
            *(chunk({"content": p}) for p in parts), chunk(finish="stop"), {"choices": [], "usage": {}}, "[DONE]"]


def tool(name, **args):
    value = json.dumps(args)
    return [chunk({"reasoning_content": "private continuation"}),
            chunk({"tool_calls": [{"type": "function", "id": "call_test", "index": 0, "function": {"name": name, "arguments": ""}}]}),
            *(chunk({"tool_calls": [{"index": 0, "function": {"arguments": p}}]}) for p in [value[:4], value[4:]]),
            chunk(finish="tool_calls"), "[DONE]"]


@contextmanager
def provider(replies):
    seen = []
    queue = iter(replies)
    class Recorder(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            events = next(queue, None)
            if events is None:
                self.send_error(503)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event in events:
                if callable(event):
                    event()
                    continue
                value = event if isinstance(event, str) else json.dumps(event, ensure_ascii=False)
                try:
                    self.wfile.write(("data: " + value + "\r\n\r\n").encode())
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return  # Invalid-tool tests intentionally close the upstream response early.
    server = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
    thread.start()
    try:
        with patch.dict("os.environ", {"X2_AGENT_CHAT_URL": f"http://127.0.0.1:{server.server_port}/chat/completions",
                                       "X2_AGENT_MODEL": "fixture", "X2_AGENT_API_KEY": ""}, clear=True):
            yield VisitorAgent(), seen
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
