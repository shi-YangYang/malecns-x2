"""Real chat routing and provider wire format, without hardware or an external model."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from malecns_backend.api.routes import guide
from malecns_lab.exhibit.agent_receipts import body_event
from malecns_lab.exhibit.contract import MENU
from pip_provider_fixture import provider, words


class EventContext(unittest.TestCase):
    def test_text_and_voice_use_only_relevant_receipt(self):
        questions = [
            ("刚才前进了多远，能详细说说吗", "r", "movement"),
            ("果蝇的触角怎么闻到香蕉", "r", None),
            ("Why did fruit flies move toward bananas?", "r", None),
            ("刚才挥手的回执是什么意思", "r", None),  # wrong type
            ("刚才前进了多远，能详细说说吗", "another", None),
            ("刚才挥手的回执是什么意思", "r", "gesture"),
        ]
        with provider([words("Fixture.") for _ in questions]) as (agent, seen):
            app = Mock()
            server = SimpleNamespace(agent=agent, app=app)
            for text, rid, expected in questions:
                cue = "wave" if expected == "gesture" else "forward"
                event = body_event(cue, "accepted" if cue == "wave" else "completed", {"forward_m":.625})
                app.snapshot.return_value = dict(current=dict(id="r",cue=cue), catalog=MENU, session="device",
                                                 messages=[dict(request_id="r",robot_event=event)])
                _, answer = guide.chat(server, dict(text=text, round=rid, robot_event={"fake":"FORGED"}),
                                       spoken=object() if cue=="wave" else None)
                self.assertEqual(answer["text"], "Fixture.")
                system, user = seen[-1]["messages"]
                self.assertEqual(system["role"], "system")
                self.assertIn("左右各 3 米", system["content"])
                self.assertNotIn("FORGED", system["content"])
                self.assertNotIn("observation", json.loads(user["content"]))
                chunks=system["content"].split("本轮机身回执：")
                self.assertEqual(len(chunks), 2 if expected else 1)
                if expected:
                    self.assertEqual(json.loads(chunks[1]), event)
            app.arena_frame.assert_not_called()

    def test_position_question_reads_only_matching_fresh_frame(self):
        pose = dict(forward_m=0, left_m=-.56, yaw_deg=7, ttl_ms=300)
        with provider([words("模型答复") for _ in range(3)]) as (agent, seen):
            app = Mock()
            app.snapshot.side_effect = lambda: dict(session="live",current=None,catalog=MENU)
            server = SimpleNamespace(agent=agent,app=app)
            for sid, ttl, expected in [("live",300,"-0.56"), ("old",300,"No fresh"), ("live",0,"No fresh")]:
                app.arena_frame.return_value = dict(session=sid,pose={**pose,"ttl_ms":ttl})
                reply = guide.chat(server, dict(text="X，你现在在哪？",visitor_position=pose))[1]
                self.assertEqual(reply["text"],"模型答复")
                self.assertIn(expected,json.loads(seen[-1]["messages"][1]["content"])["observation"])
            self.assertEqual(app.arena_frame.call_count,3)
            self.assertEqual(len(seen),3)

    def test_no_physical_annotation_before_evidence(self):
        for phase in ("stimulus","decoded","sent","not_started","failed","released","cancelled","neutral"):
            for cue in ("forward","wave"):
                self.assertIsNone(body_event(cue, phase, {}))
        self.assertIsNone(body_event("idle","completed",{}))
        self.assertEqual(body_event("left","released",dict(measured=True,yaw_deg=88))["yaw_deg"],88)
        self.assertIsNone(body_event("right","stopped",dict(stopped=True)))
        self.assertEqual(body_event("right","stopped",{},movement_seen=True)["kind"],"movement")
        self.assertEqual(body_event("wave","accepted",dict(forward_m=5)),
                         dict(kind="gesture",cue="wave",status="accepted",label="右手挥手"))
