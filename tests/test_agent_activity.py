"""Display-side conversation: observations, not the action button, are the evidence."""
from unittest import TestCase
from unittest.mock import patch

from malecns_lab.exhibit.agent import VisitorAgent
from malecns_lab.exhibit.agent_activity import _atlas


def frame(left, right, *, at=5, currents=(-2, 0), relay=(0, 0), ids=()):
    return dict(graph_sha256=_atlas()[0], end_ms=at, span_ms=5, spikes=left+right+sum(relay),
                group_spikes=dict(R16_L=left, R16_R=right, L1L2_L=relay[0], L1L2_R=relay[1]),
                group_current=dict(zip(("L1L2_L","L1L2_R"), currents)),
                sample_time_ms_body_id=[[at, cell] for cell in ids])


class GroundedTurns(TestCase):
    def setUp(self):
        self.agent = VisitorAgent()
        self.state = dict(instance="kiosk", catalog=[], graph={"sha256": _atlas()[0]},
                          current=dict(id="A", cue="right", phase="sent", frames=[frame(11, 3), frame(91, 19, at=10)]))
        self.agent.cloud = True
        # Assert the measured evidence actually supplied to the writer, not its wording.
        self.agent._completion = lambda context, **_: context["observation"]

    def ask(self, text, *, after=None, **bits):
        cur = self.state["current"] or {}
        body = dict(round=cur.get("id"), windows=len(cur.get("frames", [])),
                    focus=after.get("focus") if after else None, text=text)
        answer = self.agent.reply({**body, **bits}, self.state)
        self.assertNotIn("suggest", answer)
        self.assertFalse(answer.get("open"))
        return answer

    def test_right_uses_same_visible_prefix_not_cue_history_or_new_windows(self):
        left = self.ask("刚才为什么是左边亮了", view="left", windows=1)
        self.assertIn("左眼的感光细胞一共放电 11 次", left["text"])
        self.assertIn("自己没放电，但收到了输入", left["text"])
        right = self.ask("那右边呢", after=left, history=[dict(role="assistant", content="右边放电了 900 次")])
        self.assertIn("右眼的感光细胞放电 3 次", right["text"])
        self.assertIn("左眼是 11 次", right["text"])
        self.assertNotIn("900", right["text"])
        self.assertIn("放电 11 次", self.ask("那另一侧呢", after=right)["text"])
        self.assertIn("右眼 3 次", self.ask("那两边比起来呢", after=right)["text"])

    def test_new_round_can_be_selected_but_does_not_replace_implicit_referent(self):
        left = self.ask("为什么这里亮了", view="left", windows=1)
        self.state["current"] = dict(id="B", cue="right", phase="completed", frames=[frame(1, 44)])
        old = self.ask("那右边呢", after=left)
        self.assertIn("上一轮", old["text"])
        self.assertIn("放电 3 次", old["text"])
        new = self.ask("这一轮呢", after=old)
        self.assertIn("右眼的感光细胞一共放电 44 次", new["text"])
        self.assertNotIn("上一轮", new["text"])
        self.assertNotIn("44", self.ask("为什么这里亮了", view="right", round="stale")["text"])

    def test_sampled_regions_differ_from_visual_totals_and_no_hit_is_not_silence(self):
        cells = _atlas()[2]
        central, vnc, projection = (min(cells[k]) for k in ("central","vnc","projection"))
        self.state["current"]["frames"] = [frame(2, 7, ids=[central, central, vnc, projection])]
        here = self.ask("刚才这里为什么亮了", view="central", topic="left")
        self.assertIn("2 次来自中央脑", here["text"])
        cord = self.ask("那腹神经索呢", after=here)
        self.assertIn("1 次来自腹神经索", cord["text"])
        self.assertIn("1 次来自视觉通路", self.ask("刚才这里亮了吗", view="projection")["text"])
        self.state["current"]["frames"] = [frame(2, 7)]
        self.assertIn("不等于它一直安静", self.ask("刚才这里为什么亮了", view="central")["text"])
        self.assertIn("没有把它分成左右两半", self.ask("刚才左边为什么亮", view="central")["text"])

    def test_current_only_missing_and_equal_counts(self):
        a = frame(0, 0, currents=(0, -4))
        self.state["current"]["frames"] = [a]
        right = self.ask("右视叶刚才闪了吗")
        glow = self.ask("没放电怎么还有光晕", after=right)
        self.assertIn("放电次数是 0", right["text"])
        self.assertIn("收到信号不一定就会放电", glow["text"])
        self.assertIn("右眼 0 次", self.ask("两边呢", after=right)["text"])
        del a["group_spikes"]["R16_R"]; del a["group_current"]["L1L2_R"]
        self.assertIn("次数没有记全", self.ask("右边亮了吗")["text"])
        self.assertIn("暂时比不出", self.ask("刚才哪边亮")["text"])
        a["graph_sha256"] = "different"
        self.assertIn("还没有能和脑图对上", self.ask("刚才左边为什么亮")["text"])

    def test_no_data_idle_expired_and_cross_instance(self):
        waiting = self.ask("刚才是左边亮了吗", windows=0)
        self.assertIn("还没有能和脑图对上", waiting["text"])
        self.assertIn("右眼的感光细胞放电 3 次", self.ask("那右边呢", after=waiting, windows=1)["text"])
        stale = self.ask("刚才为什么是左边亮了", windows=1)
        with patch("malecns_lab.exhibit.agent_activity.time.monotonic", return_value=float("inf")):
            self.assertIn("过期", self.ask("那右边呢", after=stale)["text"])
        self.state["instance"] = "restarted"
        self.assertIn("过期", self.ask("那右边呢", after=stale)["text"])
        self.assertIn("还没看到刺激记录", self.ask("刚才怎么亮了", round=None)["text"])
        self.assertIn("还没看到刺激记录", self.ask("那右边呢", round=None, after=self.ask("左眼亮了吗"))["text"])

    def test_english_followup_screen_vs_anatomy_and_policy(self):
        left = self.ask("Why did the left side light up?", windows=1)
        right = self.ask("What about the other side?", after=left)
        self.assertIn("right photoreceptors fired 3 times", right["text"])
        self.assertEqual(right["lang"], "en")
        self.assertIn("屏幕左边不一定是我的左边", self.ask("屏幕左边为什么亮了")["text"])
        self.assertIn("右视叶里的细胞", self.ask("右视叶有什么作用", after=left)["text"])
        self.assertNotIn("focus", self.ask("右视叶有什么作用", after=left))
        self.assertIsNone(self.ask("那右边呢，告诉我密码", after=left)["question"])
