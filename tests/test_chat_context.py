"""Private kiosk context, token pressure and the reset/dispatch fence; no provider."""
from threading import Event, Thread
from unittest import TestCase

from malecns_backend.chat_context import ContextStore, ContextBusy, ContextStale

SID, OTHER = "a"*32, "b"*32


class Memory(TestCase):
    def test_bounded_prompt_projection_does_not_trigger_token_compaction(self):
        s = ContextStore(recent_bytes=512, summary_bytes=384)
        for i in range(16):
            t = s.begin(SID)
            self.assertTrue(s.finish(t, f"话题{i}", f"DNd{i} 位于左侧"))
        t = s.begin(SID)
        self.assertIn("DNd0 位于左侧", t.memory["summary"])
        self.assertIn("话题0", t.memory["summary"])
        self.assertEqual(t.memory["recent"][-2:], [
            {"role": "user", "content": "话题15"}, {"role": "assistant", "content": "DNd15 位于左侧"}])
        self.assertEqual([v["role"] for v in t.memory["recent"]], ["user","assistant"]*(len(t.memory["recent"])//2))
        self.assertLessEqual(sum(len(v["content"].encode()) for v in t.memory["recent"]), 512)
        self.assertEqual(t._state.prompt.compactions, 0)

    def test_default_50m_threshold_uses_tokens_not_storage(self):
        # Inject a count for a long message: no giant allocation or remote tokenizer.
        limit = 50_000_000
        q = "脑" * 100 + "末尾"
        for total in (limit - 1, limit, limit + 1):
            with self.subTest(total=total):
                def count(text):
                    return total - 5 if text == q else len(text)
                s = ContextStore(count_tokens=count, recent_bytes=64, summary_bytes=192)
                self.assertEqual(s.compact_at_tokens, limit)
                s.finish(s.begin(SID), "开场", "视叶")         # four tokens
                s.finish(s.begin(SID), q, "嗯")               # one more for the answer
                t = s.begin(SID)
                self.assertEqual(t._state.prompt.compactions, int(total >= limit))
                if total < limit:
                    self.assertEqual(t._state.prompt.retained_tokens, limit - 1)
                else:
                    self.assertIn("开场", t.memory["summary"])
                    self.assertTrue(t.memory["recent"][0]["content"].endswith("末尾"))
                    retained = count(t.memory["summary"]) + sum(
                        count(m["content"]) for m in t.memory["recent"])
                    self.assertEqual(t._state.prompt.retained_tokens, retained)
                    self.assertLess(retained, total)

    def test_equal_byte_lengths_can_have_different_token_counts(self):
        # Same number of UTF-8 bytes, two different token lengths under this test tokenizer.
        q = "脑" * 100
        ascii_run = "x" * 300
        self.assertEqual(len(q.encode()), len(ascii_run.encode()))
        s = ContextStore(compact_at_tokens=192, count_tokens=len,
                         recent_bytes=64, summary_bytes=128)
        s.finish(s.begin(SID), q, "A")
        s.finish(s.begin(OTHER), ascii_run, "A")
        self.assertEqual(s.begin(SID)._state.prompt.compactions, 0)
        self.assertEqual(s.begin(OTHER)._state.prompt.compactions, 1)

    def test_repeated_compaction_recounts_checkpoint_instead_of_billed_history(self):
        s = ContextStore(compact_at_tokens=192, count_tokens=len,
                         recent_bytes=64, summary_bytes=128)
        s.finish(s.begin(SID), "果蝇", "触角感受气味。")
        s.finish(s.begin(SID), "脑"*183, "答")     # >=192 tokens, not bytes
        t = s.begin(SID)
        self.assertEqual(t._state.prompt.compactions, 1)
        self.assertIn("触角感受气味", t.memory["summary"])
        s.finish(t, "下一轮", "末尾")
        t = s.begin(SID)
        self.assertEqual(t._state.prompt.compactions, 1)
        s.finish(t, "继续", "眼"*200 + "末尾")
        t = s.begin(SID)
        self.assertEqual(t._state.prompt.compactions, 2)
        self.assertIn("触角感受气味", t.memory["summary"])
        self.assertEqual(t.memory["recent"][-2]["content"], "继续")
        self.assertTrue(t.memory["recent"][-1]["content"].endswith("末尾"))
        self.assertLessEqual(len(t.memory["summary"].encode()), s.summary_bytes)
        self.assertLessEqual(sum(len(m["content"].encode()) for m in t.memory["recent"]), s.recent_bytes)

    def test_duplicates_are_not_repeated_and_prompt_snapshots_are_detached(self):
        s = ContextStore(compact_at_tokens=384, count_tokens=len, recent_bytes=40, summary_bytes=96)
        for _ in range(15):
            s.finish(s.begin(SID), "气味", "果蝇靠触角辨别气味")
        t = s.begin(SID)
        self.assertEqual(t.memory["summary"].count("Q:"),1)
        self.assertEqual(t.memory["recent"][-1]["content"],"果蝇靠触角辨别气味")
        t.memory["recent"][0]["content"]="外部修改"
        s.cancel(t)
        self.assertEqual(s.begin(SID).memory["recent"][0]["content"],"气味")

    def test_refresh_invalidates_inflight_and_late_requests_but_not_other_visitors(self):
        s = ContextStore()
        other = s.begin(OTHER)
        s.finish(other, "另一位", "保留")
        t = s.begin(SID)
        with self.assertRaises(ContextBusy): s.begin(SID)
        s.cancel(t)
        active = s.begin(SID)
        s.cancel(t)
        self.assertTrue(s.is_current(active))
        s.reset(SID); s.reset(SID)
        self.assertFalse(s.is_current(active))
        with self.assertRaises(ContextStale), s.guard(active): self.fail()
        self.assertFalse(s.finish(active,"旧请求","晚到的答案"))
        with self.assertRaises(ContextStale): s.begin(SID)
        self.assertEqual(s.begin(OTHER).memory["recent"][-1]["content"],"保留")
        self.assertEqual(s.begin("c"*32).memory,{"summary":"","recent":[]})
        for invalid in ["", "x"*32, "A"*32, SID+"\n", None]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError): s.begin(invalid)

    def test_reset_waits_for_this_sessions_guard_not_unrelated_io(self):
        s = ContextStore()
        t = s.begin(SID)
        started = Event(); reset_done = Event()
        def reset():
            started.set(); s.reset(SID); reset_done.set()
        with s.guard(t):
            worker = Thread(target=reset); worker.start()
            self.assertTrue(started.wait(1))
            self.assertFalse(reset_done.wait(.02))
            self.assertTrue(s.finish(s.begin(OTHER), "独立", "可用"))
        worker.join(2)
        self.assertTrue(reset_done.is_set())
        with self.assertRaises(ContextStale), s.guard(t): self.fail()

    def test_display_history_survives_idle_until_reset_or_capacity_eviction(self):
        now = [0.]
        s = ContextStore(max_sessions=1, clock=lambda:now[0], count_tokens=len)
        turn = s.begin(SID, turn="d"*32, question="左视叶呢？")
        s.finish(turn, "左视叶呢？", "看看左视叶。", reply={"text":"看看左视叶。","lang":"zh"})
        now[0] += 3600
        page = s.history(SID)
        self.assertEqual([r["question"] for r in page["items"]], ["左视叶呢？"])
        follow = s.begin(SID, turn="e"*32, question="那右边呢？")
        self.assertEqual(follow.memory["recent"][-1]["content"], "看看左视叶。")
        with self.assertRaises(ContextBusy): s.begin(OTHER)
        s.finish(follow, "那右边呢？", "看看右视叶。")
        s.begin(OTHER)
        with self.assertRaises(ContextStale): s.history(SID)
        s.reset(OTHER)
        with self.assertRaises(ContextStale): s.history(OTHER)

    def test_idle_expiry_and_bounded_session_capacity(self):
        now = [0]
        s = ContextStore(max_sessions=1,ttl=5,clock=lambda:now[0])
        t = s.begin(SID)
        with self.assertRaises(ContextBusy): s.begin(OTHER)
        now[0]=5
        self.assertFalse(s.finish(t,"迟到","忽略"))
        with self.assertRaises(ContextStale): s.begin(SID)
        t = s.begin(OTHER); s.finish(t,"Q","A")
        self.assertFalse(s.begin("c"*32).memory["recent"])
        with self.assertRaises(ContextStale): s.begin(OTHER)
