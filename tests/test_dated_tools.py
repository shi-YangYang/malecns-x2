"""Dated public observations and interactive chat; no robot or external provider."""
from datetime import date
import json
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs,urlparse

from malecns_lab.exhibit import free_planner, world_dates
from malecns_lab.exhibit.agent_tools import schemas,valid_call
from malecns_lab.exhibit.visitor_interactions import QUIZ,COMPARE
from malecns_lab.exhibit.world_tools import FORECAST,WorldTools
from test_free_agent import provider, words, MENU
from malecns_lab.exhibit.visitor_interactions import interaction_call


class DatedTools(unittest.TestCase):
    def test_calendar_cache_and_venue_privacy(self):
        base=date(2026,12,8)
        def read(url):
            q=parse_qs(urlparse(url).query)
            day=q["start_date"][0]
            self.assertEqual(q["start_date"],q["end_date"])
            self.assertEqual((q["latitude"],q["longitude"],q["timezone"]),(["22.54"],["114.06"],["Asia/Shanghai"]))
            self.assertNotIn("address",q)
            return json.dumps({"timezone":"Asia/Shanghai","daily":{"time":[day],"temperature_2m_min":[18],
                "temperature_2m_max":[22],"precipitation_probability_max":[0]}}).encode()
        fetch=Mock(side_effect=read);w=WorldTools({"X2_VENUE_LATITUDE":"0"},read=fetch)
        with patch.object(world_dates,"today",return_value=base):
            for text,day in (("下周二","2026-12-15"),("this Friday","2026-12-11"),("12月20号","2026-12-20"),
                             ("December 20","2026-12-20"),("三天后","2026-12-11"),("后天","2026-12-10"),("2026-12-23","2026-12-23")):
                self.assertEqual(world_dates.resolve(text),day)
                item=w.lookup(FORECAST,"en",date=day)
                self.assertTrue(item["available"]);self.assertEqual(item["time"],day)
            self.assertEqual(fetch.call_count,5)
            for bad in ("2026-12-07","2026-12-24","2026-02-30"):
                self.assertFalse(w.lookup(FORECAST,date=bad)["available"])
            self.assertEqual(fetch.call_count,5)
            self.assertFalse(valid_call(FORECAST,{"date":"2026-12-11","url":"x"},schemas({})))

    def test_chat_quiz_grade_comparison_and_weather_followup(self):
        memory=lambda q:{"recent":[dict(role="user",content=q),dict(role="assistant",content="previous answer")],"summary":""}
        with provider([words("writer")]*6) as (agent,requests):
            def ask(q,mem=None,op=None):
                result=agent.reply({"text":q,"language":"zh"},{"catalog":MENU,"operation":op or {}},memory=mem,read_only=True)
                self.assertEqual(result["text"],"writer")
                self.assertFalse(requests[-1].get("tools"))
                return json.loads(requests[-1]["messages"][1]["content"])["observation"]
            start="来玩猜脑区"
            quiz=ask(start)
            self.assertEqual((quiz["kind"],quiz["round"]),(QUIZ,"ask"));self.assertTrue(quiz["clue"])
            self.assertTrue({"solution","question","guidance"}.isdisjoint(quiz))
            self.assertFalse(ask("是视叶",memory(start))["correct"])
            self.assertTrue(ask("腹神经索",memory(start))["correct"])
            self.assertTrue(ask("central brain",None,dict(mode="free",quiz_card="heading"))["correct"])
            cmp=ask("对比 L2 和 PFL2")
            self.assertEqual(cmp["kind"],COMPARE);self.assertGreater(cmp["first"]["count"],0)
            agent.world.lookup=Mock(return_value={"kind":FORECAST,"available":False})
            with patch.object(world_dates,"today",return_value=date(2026,12,8)):
                ask("那周日呢？",memory("明天天气怎么样？"))
                agent.world.lookup.assert_called_once_with(FORECAST,"zh",date="2026-12-13")

    def test_next_round_changes_card_and_uses_that_answer(self):
        memory=[{"role":"user","content":"玩猜脑区"},{"role":"assistant","content":"?"}]
        name,params=interaction_call("下一题",memory)
        self.assertEqual((name,params),(QUIZ,{"card":"vision","choice":"ask"}))
        memory.extend([{"role":"user","content":"下一题"},{"role":"assistant","content":"?"}])
        self.assertTrue(WorldTools({}).lookup(QUIZ,**interaction_call("视叶",memory)[1])["correct"])

    def test_autonomous_choices_cannot_grade_unsolicited_answers(self):
        offered={QUIZ:None,COMPARE:None,FORECAST:None}
        self.assertEqual(free_planner.decision({"name":FORECAST,"args":{"date":"2026-12-11"}},offered),(FORECAST,{"date":"2026-12-11"}))
        with self.assertRaises(free_planner.InvalidChoice):
            free_planner.decision({"name":QUIZ,"args":{"card":"legs","choice":"vnc"}},offered)
        self.assertEqual(WorldTools({}).lookup(COMPARE,first="not_in_sample",second="L2")["first"]["count"],0)
