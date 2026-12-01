"""Loopback chat-session contract. The provider and robot are test doubles."""
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from threading import Event, Thread
from unittest import TestCase
from unittest.mock import Mock

from malecns_backend.api.server import Server


@contextmanager
def kiosk(*, chat_db=None):
    state = {"seq": 1, "session": "robot-session"}
    server = Server(0, Mock(mode="real", snapshot=Mock(return_value=state)),
                    agent_env="/nonexistent/malecns.env", chat_db=chat_db)
    server.agent = Mock()
    worker = Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
    worker.start()

    def post(route, payload, *, key=None, stream=False):
        host = f"127.0.0.1:{server.server_port}"
        conn = HTTPConnection(host, timeout=5)
        conn.request("POST", "/api/agent/" + route, json.dumps(payload), {
            "Origin": "http://" + host, "Content-Type": "application/json",
            "Accept": "application/x-ndjson" if stream else "application/json",
            "X-Exhibit-Token": key or server.chat_token,
        })
        try:
            response = conn.getresponse()
            raw = response.read()
            result = [json.loads(line) for line in raw.splitlines()] if stream else json.loads(raw)
            return response.status, result
        finally:
            conn.close()

    try:
        yield server, post
    finally:
        server.shutdown(); worker.join(); server.server_close()


class ChatSessionAPI(TestCase):
    def test_private_context_reset_and_token_audience(self):
        with kiosk() as (s, post):
            s.agent.reply.return_value = {"lang": "zh", "text": "左视叶处理视觉信号。"}
            original = {"session": "a"*32, "text": "果蝇的左视叶有什么作用？"}
            post("chat", original)
            post("chat", {**original, "text": "那右边呢？"})
            recent = s.agent.reply.call_args.kwargs["memory"]["recent"]
            self.assertEqual([m["content"] for m in recent], [original["text"], s.agent.reply.return_value["text"]])
            other = {**original, "session": "b"*32}
            post("chat", other)
            self.assertEqual(s.agent.reply.call_args.kwargs["memory"]["recent"], [])
            self.assertEqual(post("reset", original, key=s.token)[0], 403)
            self.assertEqual(post("reset", {"session": None})[0], 400)
            self.assertEqual(post("reset", {"session": original["session"]}), (200, {"reset": True}))
            self.assertEqual(post("chat", original)[0], 409)
            post("chat", other)
            self.assertEqual(s.agent.reply.call_args.kwargs["memory"]["recent"][0]["content"], other["text"])
            post("chat", {**original, "session": "c"*32})
            self.assertEqual(s.agent.reply.call_args.kwargs["memory"], {"summary": "", "recent": []})

    def test_reset_while_provider_is_working_prevents_late_effect_and_reply(self):
        with kiosk() as (s, post):
            entered, release = Event(), Event()
            def late(body, state, *, on_text, memory):
                entered.set()
                if not release.wait(4):
                    raise AssertionError("provider not released")
                return {"lang":"zh", "text":"", "suggest":"forward"}

            s.agent.reply.side_effect = late
            body = {"session": "f"*32, "text": "让机器人前进", "turn":"d"*32}
            replies = []
            visitor = Thread(target=lambda: replies.append(post("chat", body, stream=True)))
            visitor.start()
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(post("chat", body)[0], 409)
                self.assertEqual(post("reset", {"session": body["session"]})[0], 200)
            finally:
                release.set(); visitor.join(5)
            self.assertEqual(replies[0][1][-1], {"type":"error", "code":"context_reset"})
            s.app.claim_agent_turn.assert_not_called()
            s.app.offer_suggestion.assert_not_called()
