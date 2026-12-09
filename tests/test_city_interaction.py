"""City resolution, location follow-ups and audience hooks; no live robot or cloud model."""
import json
import unittest
from datetime import datetime,timezone
from urllib.parse import urlparse,parse_qs
from unittest.mock import patch,Mock
from test_free_agent import fixture,Stage,enable,provider,words,MENU
from malecns_backend.free_mode import FreeMode
from malecns_lab.exhibit import free_planner
from malecns_lab.exhibit.visitor_interactions import QUIZ
from malecns_lab.exhibit.world_tools import WorldTools,FORECAST,WEATHER

def row(name,lat,lon,zone,code):
    return dict(name=name,latitude=lat,longitude=lon,timezone=zone,country_code=code,feature_code="PPLA",population=100000)

class Cities(unittest.TestCase):
    def test_city_calendar_cache_and_explicit_failure(self):
        now=datetime(2026,12,8,1,tzinfo=timezone.utc).timestamp()
        calls=[]
        def read(url):
            q=parse_qs(urlparse(url).query);calls.append(q)
            if "name" in q:
                cities={"上海":[row("上海",31.2,121.5,"Asia/Shanghai","CN")],
                        "New York":[row("New York",40.71,-74,"America/New_York","US")],
                        "York":[row("New York",40.71,-74,"America/New_York","US")],
                        "Port":[row("Port",1,1,"Europe/London","GB"),row("Port",5,5,"America/New_York","US")]}
                return json.dumps({"results":cities.get(q["name"][0],[])})
            day=q["start_date"][0]
            self.assertEqual(q["start_date"],q["end_date"])
            return json.dumps(dict(timezone=q["timezone"][0],daily=dict(time=[day],temperature_2m_min=[20],
                                   temperature_2m_max=[23],precipitation_probability_max=[5])))
        with patch("time.time",return_value=now):
            w=WorldTools({},read=read)
            a=w.lookup(FORECAST,city="上海",date="明天");b=w.lookup(FORECAST,"en",city="New York",date="tomorrow")
            self.assertEqual((a["time"],b["time"]),("2026-12-09","2026-12-08"))
            self.assertEqual(b["city_en"],"New York");self.assertEqual(a["venue"],"上海")
            self.assertEqual(w.lookup(FORECAST,city="上海市",date="2026-12-09"),a)
            self.assertEqual(w.lookup(FORECAST,city="New York",date="tomorrow"),b)
            forecast_calls=[v for v in calls if "latitude" in v]
            self.assertEqual([v["latitude"][0] for v in forecast_calls],["31.2","40.71"])
            for city,reason in (("泡泡城","city_not_found"),("York","city_not_found"),("Port","ambiguous_city")):
                failed=w.lookup(WEATHER,city=city)
                self.assertFalse(failed["available"]);self.assertEqual(failed["reason"],reason)
                self.assertEqual(city,failed["requested_city"]);self.assertNotIn("guidance",failed)
            self.assertEqual(len([v for v in calls if "latitude" in v]),2)
        failed=WorldTools({},read=Mock(side_effect=TimeoutError)).lookup(WEATHER,city="杭州")
        self.assertEqual(failed["reason"],"city_lookup_unavailable")
        self.assertEqual(free_planner.decision({"name":WEATHER,"args":{"city":"上海"}},{WEATHER:None})[1],{"city":"上海"})

    def test_read_only_chat_carries_or_switches_city_not_questions(self):
        with provider([words("answer")]*4) as (agent,seen):
            agent.world.lookup=Mock(return_value={"available":False,"reason":"city_not_found","kind":WEATHER})
            recent=[]
            for q,args in (("请问上海明天会下雨吗",{"city":"上海","date":"明天"}),("那后天呢",{"city":"上海","date":"后天"}),
                           ("那泡泡市呢",{"city":"泡泡市","date":"后天"}),("现在北京天气怎么样",{"city":"北京"})):
                answer=agent.reply({"text":q,"language":"zh"},{"catalog":MENU},memory={"summary":"","recent":recent},read_only=True)
                self.assertEqual(answer["text"],"answer");self.assertNotIn("suggest",answer)
                agent.world.lookup.assert_called_with(FORECAST if "date" in args else WEATHER,"zh",**args)
                recent.extend([dict(role="user",content=q),dict(role="assistant",content="answer")])

    def test_invitation_at_eight_seconds_yields_to_visitors_and_shared_quiz(self):
        now=[100.];stage=Stage();server=fixture()
        f=FreeMode(server,stage=stage,clock=lambda:now[0])
        with patch.object(f,"watch",lambda *_:None),patch.object(f,"run",lambda *_:None):
            rev=enable(f)["revision"]
        self.addCleanup(f.close)
        now[0]+=8
        f.planner=Mock(side_effect=[(QUIZ,{"card":"heading","choice":"ask"}),("share","追踪朝向的环状活动藏在哪？")])
        with f.admission(rev,visitor=True,priority=True):
            f.turn(rev);f.planner.assert_not_called()
        stage.data["idle"]=False;f.turn(rev);f.planner.assert_not_called()
        stage.data["idle"]=True;f.turn(rev)
        self.assertEqual(f.planner.call_count,2)
        self.assertIn("朝向",f.caption);self.assertEqual(f.state()["quiz_card"],"heading")
        self.assertEqual(f.discovery_after-now[0],22)
        self.assertFalse(stage.calls)
