"""Durability at the private HTTP boundary and transactional storage failures."""
from contextlib import closing
import sqlite3
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from malecns_backend.chat_context import ContextStore
from test_chat_session_api import kiosk


SID, OTHER, TURN = "a"*32, "b"*32, "1"*32


class DurableChat(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "chat" / "pip.sqlite3"

    def test_server_restart_recovers_transcript_and_followup_without_replaying_then_reset_erases_both(self):
        first = {"session": SID, "turn": TURN, "text": "左视叶是什么？", "resumable": True}
        answer = {"text": "我的左视叶处理视觉信号。", "lang": "zh", "open": "left"}
        with kiosk(chat_db=self.db) as (s, post):
            s.agent.reply.return_value = answer.copy()
            frames = post("chat", first, stream=True)[1]
            self.assertEqual(frames[-1]["reply"]["history_seq"], 1)
            post("chat", {"session": OTHER, "text": "什么是复眼？"})
        self.assertEqual(stat.S_IMODE(self.db.stat().st_mode), 0o600)

        with kiosk(chat_db=self.db) as (s, post):
            page = post("history", {"session": SID})[1]
            self.assertEqual([r["question"] for r in page["items"]], [first["text"]])
            self.assertIsNone(page["active"])
            restored = post("follow", first, stream=True)[1][-1]["reply"]
            self.assertNotIn("open", restored)
            self.assertEqual(post("chat", first, stream=True)[1][-1]["code"], "chat_busy")
            s.agent.reply.assert_not_called()
            s.app.claim_agent_turn.assert_not_called()

            s.agent.reply.return_value = {"text": "右视叶也处理视觉信号。", "lang": "zh"}
            second = {**first, "text": "那右边呢？", "turn": "2"*32}
            self.assertEqual(post("chat", second, stream=True)[1][-1]["reply"]["history_seq"], 2)
            self.assertEqual([m["content"] for m in s.agent.reply.call_args.kwargs["memory"]["recent"]],
                             [first["text"], answer["text"]])
            self.assertEqual(post("reset", {"session": SID})[0], 200)

        with kiosk(chat_db=self.db) as (s, post):
            self.assertEqual(post("history", {"session": SID})[0], 409)
            self.assertEqual(post("chat", first, stream=True)[1][-1]["code"], "context_reset")
            self.assertEqual([r["question"] for r in post("history", {"session": OTHER})[1]["items"]],
                             ["什么是复眼？"])
            s.agent.reply.assert_not_called()

    def test_eviction_and_prompt_compaction_preserve_indexed_transcript(self):
        now = [0.]
        def open_store():
            return ContextStore(db_path=self.db, ttl=5, clock=lambda: now[0], max_sessions=1,
                                compact_at_tokens=150, recent_bytes=64, count_tokens=len)
        store = open_store()
        for i in range(33):
            store.finish(store.begin(SID), f"问题{i}", "右视叶"*8)
        prompt = store.begin(SID)
        self.assertGreater(prompt._state.prompt.compactions, 0)
        self.assertTrue(prompt.memory["summary"])
        store.cancel(prompt)
        store.finish(store.begin(OTHER), "其他", "回答")  # cache pressure
        now[0] += 400
        self.assertEqual([r["seq"] for r in store.history(SID)["items"]], list(range(18,34)))
        restored = open_store()
        self.assertEqual(restored.begin(SID).memory, prompt.memory)
        self.assertEqual([r["seq"] for r in restored.history(SID,before=18)["items"]], list(range(2,18)))
        self.assertEqual(restored.history(SID, before=2)["items"][0]["question"], "问题0")
        self.assertEqual(restored.history(SID, after=17)["items"], store.history(SID)["items"])

    def test_filtered_inflight_and_voice_text_are_not_archived(self):
        store = ContextStore(db_path=self.db, count_tokens=len)
        store.finish(store.begin(SID), "公开的问题", "公开的回答")
        store.finish(store.begin(SID), "私密问题", "已拦截", remember=False)
        active = store.begin(SID, turn=TURN, question="未完成的问题")
        active.live.publish("delta", {"text": "尚未生成完"})
        store.finish(store.begin(OTHER, transient=True), "语音问题", "语音回答")
        reopened = ContextStore(db_path=self.db)
        page = reopened.history(SID)
        self.assertIsNone(page["active"])
        self.assertEqual([r["question"] for r in page["items"]], ["公开的问题"])
        self.assertFalse(reopened.history(OTHER)["present"])

    def test_failed_turn_insert_rolls_back_prompt_and_cursor(self):
        store = ContextStore(db_path=self.db, count_tokens=len)
        store.finish(store.begin(SID), "第一题", "第一答")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TRIGGER fail BEFORE INSERT ON chat_turn BEGIN SELECT RAISE(ABORT,'test'); END")
        t = store.begin(SID)
        with self.assertRaises(sqlite3.IntegrityError):
            store.finish(t, "不应记住", "未写入")
        store.cancel(t)
        self.assertEqual(len(store.history(SID)["items"]), 1)
        self.assertEqual(store.begin(SID).memory, t.memory)
        reopened = ContextStore(db_path=self.db)
        self.assertEqual(reopened.begin(SID).memory, t.memory)
