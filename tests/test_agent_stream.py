"""Read the first visible bytes through both HTTP hops before letting the provider finish."""
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from threading import Event, Thread
from unittest import TestCase
from unittest.mock import Mock

from malecns_lab.exhibit.contract import MENU
from malecns_lab.exhibit.http import Server

from pip_provider_fixture import chunk, provider, tool, words


@contextmanager
def exhibit(events,*more):
    with provider([events,*more]) as (agent, seen):
        state = {"catalog": MENU, "current": None, "seq": 1, "session": "offline"}
        server = Server(0, Mock(mode="real", snapshot=Mock(return_value=state)))
        server.agent = agent
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        clients = []
        def post(question, key=None):
            host = f"127.0.0.1:{server.server_port}"
            c = HTTPConnection(host, timeout=4)
            clients.append(c)
            c.request("POST", "/api/agent/chat", json.dumps({"text": question, "turn": "a"*32}), {
                "Content-Type": "application/json", "Origin": "http://"+host,
                "Accept": "application/x-ndjson", "X-Exhibit-Token": key or server.chat_token})
            return c.getresponse()
        try:
            yield server, seen, post
        finally:
            for c in clients: c.close()
            server.shutdown(); thread.join(); server.server_close()


class GuideStream(TestCase):
    def test_first_delta_precedes_finish_and_long_text_is_intact(self):
        gate = Event()
        tail = "完整。" * 5000  # More than the former 650-character and 32-KiB ceilings.
        events = words("触角", tail)
        expired = Event()
        def await_reader():
            if not gate.wait(3): expired.set()
        events.insert(2, await_reader)
        with exhibit(events) as (server, seen, post):
            self.assertEqual(post("Fruit fly?", server.token).status, 403)
            self.assertEqual(len(seen), 0)
            r = post("果蝇怎么闻到气味？" + "想了解触角。" * 50)
            self.assertEqual(r.getheader("Content-Type"), "application/x-ndjson; charset=utf-8")
            self.assertEqual(json.loads(r.readline()), {"type":"status","state":"thinking"})
            try:
                self.assertEqual(json.loads(r.readline()), {"type":"delta","text":"触角"})
            finally:
                gate.set()
            self.assertFalse(expired.is_set(), "first text was buffered until provider finish")
            rest = [json.loads(line) for line in r]
            self.assertEqual([f["type"] for f in rest], ["delta","done"])
            self.assertEqual(rest[1]["reply"]["text"], "触角" + tail)
            self.assertNotIn("internal test marker", str(rest))
            self.assertEqual(len(seen), 1)
            self.assertIs(seen[0]["stream"], True); self.assertEqual(seen[0]["reasoning_effort"], "low")

    def test_incomplete_stream_never_finishes_or_dispatches_an_effect(self):
        for question, events, endcode in [
            ("果蝇怎么闻到气味？", [chunk({"content":"尚未完成"})], "incomplete_stream"),
            ("让机器人前进", tool("request_motion",cue="forward")[:-1], "incomplete_stream"),
            ("什么是突触？", [chunk({"reasoning_content":"invisible"}), chunk(finish="length")], "unfinished_length"),
            ("什么是脑图？", [{"error":{"code":"InvalidParameter","message":"not for visitors"}}], "InvalidParameter"),
        ]:
            with self.subTest(code=endcode), exhibit(events) as (server, seen, post):
                frames = [json.loads(line) for line in post(question)]
                self.assertEqual(frames[-1]["type"],"error")
                self.assertEqual(frames[-1]["code"],endcode)
                self.assertNotIn("done", [f["type"] for f in frames])
                self.assertNotIn("invisible", str(frames))
                self.assertNotIn("not for visitors",str(frames))
                server.app.claim_agent_turn.assert_not_called()
                server.app.offer_suggestion.assert_not_called()

    def test_motion_only_offers_one_confirmation_after_complete_tool(self):
        events = tool("request_motion",cue="forward")
        events.insert(0,chunk({"content":"I already moved."}))
        with exhibit(events,words("请在弹窗中确认。")) as (server, seen, post):
            frames=[json.loads(line) for line in post("让机器人前进")]
            self.assertEqual([f["type"] for f in frames], ["status","status","delta","done"])
            self.assertEqual(60,frames[-1]["reply"]["receipt"]["expires_in_seconds"])
            self.assertEqual("请在弹窗中确认。",frames[-1]["reply"]["text"]);self.assertNotIn("tools",seen[-1])
            self.assertNotIn("I already moved.",str(frames))
            server.app.offer_suggestion.assert_called_once_with("forward",1)
            server.app.simulate_agent_action.assert_not_called()
