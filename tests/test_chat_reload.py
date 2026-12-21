"""Private recovery API: a reload is a reader, not a second model call or tool invocation."""
import json
from threading import Event, Thread
from unittest import TestCase, main

from malecns_backend.chat_context import ContextStore, ContextStale
from test_chat_session_api import kiosk

SID, TURN = "a"*32, "1"*32


class Reload(TestCase):
    def test_history_private_paging_compaction_and_idle(self):
        with kiosk() as (s, post):
            s.agent.reply.return_value = {"text":"触角感受气味。", "lang":"zh", "open":"left", "topic":"left"}
            self.assertEqual(post("history", {"session":SID}, key=s.token)[0], 403)
            self.assertEqual(post("follow", {"session":SID, "turn":TURN}, key=s.token, stream=True)[0], 403)
            for i in range(43):
                self.assertEqual(post("chat", {"session":SID, "text":f"气味问题{i}"})[0], 200)
            def page(**kw):
                status, p = post("history", {"session":SID, **kw})
                self.assertEqual(status, 200)
                return p
            latest = page()
            self.assertEqual([r["seq"] for r in latest["items"]], list(range(28,44)))
            self.assertTrue(latest["older"]); self.assertFalse(latest["newer"])
            middle = page(before=28); first = page(before=12)
            self.assertEqual([r["seq"] for r in first["items"]+middle["items"]+latest["items"]], list(range(1,44)))
            self.assertFalse(first["older"]); self.assertTrue(middle["newer"])
            self.assertEqual(page(after=27)["items"], latest["items"])
            self.assertNotIn("open", latest["items"][0]["reply"])
            self.assertEqual(post("history", {"session":"b"*32})[1]["items"], [])
            self.assertEqual(post("history", {"session":SID,"before":True})[0], 400)
            self.assertEqual(post("history", {"session":SID,"before":2,"after":3})[0], 400)
            self.assertEqual(s.agent.reply.call_count, 43)
            self.assertEqual(post("reset", {"session":SID})[0], 200)
            self.assertEqual(post("history", {"session":SID})[0], 409)

        clock=[0.]
        store=ContextStore(compact_at_tokens=160, count_tokens=len, recent_bytes=48, ttl=3, clock=lambda:clock[0])
        for i in range(16):
            self.assertTrue(store.finish(store.begin(SID), f"q{i}", "答"*12))
        keep=store.history(SID)["items"]
        self.assertGreater(keep[0]["seq"], 1); self.assertEqual(keep[-1]["seq"], 16)
        self.assertEqual(store.history(SID, before=keep[0]["seq"])["items"], [])
        clock[0]=2; store.history(SID)  # A passive read does not prolong the visitor's retention.
        clock[0]=4
        with self.assertRaises(ContextStale): store.history(SID)

    def test_follow_reads_same_turn_without_reexecuting(self):
        with kiosk() as (s, post):
            entered, release = Event(), Event()
            def answer(body, state, *, on_text, memory):
                on_text("已经到达的半句"); entered.set()
                if not release.wait(5): raise AssertionError("test timeout")
                return {"text":"已经到达的半句，接上结尾。","lang":"zh","open":"left","topic":"left"}
            s.agent.reply.side_effect=answer
            body={"session":SID,"turn":TURN,"text":"带我看看左视叶","resumable":True}
            output=[]
            def start(): output.append(post("chat",body,stream=True))
            t=Thread(target=start); t.start()
            try:
                self.assertTrue(entered.wait(3))
                status, snap=post("history",{"session":SID})
                self.assertEqual(status,200)
                self.assertEqual(snap["active"]["turn"],TURN)
                self.assertEqual((snap["active"]["state"],snap["active"]["partial"],snap["active"]["offset"]),
                                 ("streaming","已经到达的半句",1))
                self.assertFalse(snap["items"])
                self.assertEqual(post("chat",body,stream=True)[1][-1]["code"],"chat_busy")
                self.assertEqual(post("follow",{"session":"c"*32,"turn":TURN},stream=True)[1][-1]["code"],"turn_gone")
            finally:
                release.set(); t.join(5)
            after=post("history",{"session":SID})[1]
            self.assertIsNone(after["active"]); self.assertEqual(len(after["items"]),1)
            # Completion in the gap between the snapshot and the follow request.
            seen=post("follow",{"session":SID,"turn":TURN},stream=True)[1]
            self.assertEqual(seen[-1]["reply"]["text"],output[0][1][-1]["reply"]["text"])
            self.assertNotIn("open",seen[-1]["reply"]); self.assertEqual(s.agent.reply.call_count,1)
            s.app.claim_agent_turn.assert_not_called()

    def test_late_follower_reads_completed_turn_after_next_turn_starts(self):
        store=ContextStore(count_tokens=len)
        first=store.begin(SID,turn=TURN,question="first")
        store.finish(first,"first","answer",reply={"text":"answer","open":"left","lang":"en"})
        second=store.begin(SID,turn="2"*32,question="another")
        self.assertEqual(store.follow(SID,TURN,lambda *a,**kw: self.fail("no new events")),
                         {"text":"answer","lang":"en","history_seq":1})
        self.assertTrue(store.is_current(second))
        store.reset(SID)
        with self.assertRaises(ContextStale): store.follow(SID,TURN,lambda *_: None)

    def test_delayed_duplicate_of_a_retained_turn_does_not_invoke_agent_again(self):
        with kiosk() as (s,post):
            s.agent.reply.return_value={"text":"果蝇用触角感受气味。","lang":"zh"}
            a={"session":SID,"turn":TURN,"text":"果蝇怎么闻？","resumable":True}
            for req in (a, {**a,"turn":"3"*32}, a):
                frames=post("chat",req,stream=True)[1]
            self.assertEqual(s.agent.reply.call_count,2)
            self.assertEqual(frames[-1],{"type":"error","code":"chat_busy"})
            self.assertEqual(len(post("history",{"session":SID})[1]["items"]),2)

    def test_snapshot_does_not_retain_private_text_or_partial_failure(self):
        with kiosk() as (s,post):
            from malecns_lab.exhibit.agent_provider import ProviderError
            body={"session":SID,"turn":TURN,"text":"My password is a secret","resumable":True}
            s.agent.reply.return_value={"text":"我们看看脑图吧。", "lang":"zh"}
            post("chat",body,stream=True)
            p=post("history",{"session":SID})[1]
            self.assertEqual((p["active"],p["items"]),(None,[]))
            def fail(*args,on_text,**kwargs):
                on_text("unfinished private text"); raise ProviderError("timeout")
            s.agent.reply.side_effect=fail
            body.update(turn="2"*32,text="看看脑图")
            post("chat",body,stream=True)
            p=post("history", {"session":SID})[1]
            self.assertEqual((p["active"],p["items"]),(None,[]))
            self.assertNotIn("private", json.dumps(p))
            self.assertEqual(post("follow",body,stream=True)[1][-1]["code"], "timeout")

    def test_replaying_a_completed_action_is_read_only(self):
        with kiosk() as (s,post):
            s.agent.reply.return_value = {"text":"","lang":"zh","suggest":"forward"}
            s.agent.describe.return_value={"text":"已提交。"}
            body={"session":SID,"turn":TURN,"text":"让机器人前进","resumable":True}
            status, frames=post("chat",body,stream=True)
            self.assertEqual((status,frames[-1]["type"]), (200,"done"))
            for _ in range(2):
                self.assertEqual(post("history",{"session":SID})[1]["items"][0]["turn"],TURN)
                reply=post("follow",body,stream=True)[1][-1]["reply"]
                self.assertNotIn("suggest",reply); self.assertEqual("已提交。",reply["text"])
            self.assertEqual(s.agent.reply.call_count,1)
            s.app.execute_agent.assert_called_once_with("forward",1,spoken=None)
            s.app.simulate_agent_action.assert_not_called()

    def test_thinking_is_not_idle_but_reset_still_revokes_the_reader_and_owner(self):
        clock=[0.]
        store=ContextStore(ttl=3,clock=lambda:clock[0],count_tokens=len)
        ticket=store.begin(SID,turn=TURN,question="一段慢回复")
        clock[0]=9
        self.assertEqual(store.history(SID)["active"]["state"],"thinking")
        store.reset(SID)
        self.assertFalse(store.finish(ticket,"一段慢回复","迟到的回复",reply={"text":"迟到的回复"}))
        with self.assertRaises(ContextStale): store.history(SID)

    def test_an_oversized_turn_gets_its_own_page_without_truncation(self):
        from malecns_backend.chat_history import History, PAGE_BYTES
        h=History(); size=PAGE_BYTES+1
        for i,text in enumerate(("short","x"*size,"last")): h.append(str(i),"Q",{"text":text})
        self.assertEqual([x["seq"] for x in h.page()["items"]],[3])
        mid=h.page(before=3)
        self.assertEqual([x["seq"] for x in mid["items"]],[2])
        self.assertEqual(len(mid["items"][0]["reply"]["text"]),size)
        self.assertEqual(h.page(after=1)["items"],mid["items"])

if __name__ == "__main__":
    main()
