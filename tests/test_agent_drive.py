"""Scripted odometry and utterances only. No robot, cloud service or site configuration."""
import unittest
from threading import Event

from malecns_lab.exhibit.agent import VisitorAgent
from malecns_lab.exhibit.agent_drive import AgentDrive, quarter_turn_rate
from malecns_lab.exhibit.contract import MENU


class AgentMoves(unittest.TestCase):
    def test_direction_words_only_admit_one_bounded_target(self):
        agent=VisitorAgent("/nonexistent/fixture.env");agent.cloud=False
        for q,wanted in (("X，请转向右边。","right"),("X, turn left","left"),("艾克斯，请右转","right"),
                         ("X，让阿城右转",None),("X1右转",None),("X，别右转",None),("请往前走几步","forward"),("后退两步","backward"),("前进1米","forward"),
                         ("turn right 90 degrees","right"),("原地向左转九十度","left"),
                         ("挥挥手","wave"),("前进100米",None),("右转180度",None),
                         ("先后退再左转",None),("如果我让你右转九十度呢",None),("不要前进",None)):
            with self.subTest(q=q):self.assertEqual(agent.reply({"text":q},{"catalog":MENU}).get("suggest"),wanted)

    def test_explicit_spoken_command_uses_graph_without_waiting_for_cloud(self):
        from unittest.mock import patch
        agent=VisitorAgent("/nonexistent/fixture.env");agent.cloud=True
        with patch.object(agent,"_completion",side_effect=AssertionError("unexpected provider call")):
            answer=agent.reply({"text":"原地向左转 90 度"},{"catalog":MENU},microphone=True)
        self.assertEqual(answer["suggest"],"left")

    def test_turn_forms_bind_one_intent_even_with_the_cloud_enabled(self):
        from unittest.mock import patch
        agent=VisitorAgent("/nonexistent/fixture.env");agent.cloud=True
        with patch.object(agent,"_completion",side_effect=AssertionError("turn was sent to planner")):
            for text,cue in (("点点，请转向右边。","right"),("往左边转一下","left"),("向右旋转90度","right"),("往左拐","left"),("點點，請原地向右轉九十度","right"),
                             ("Pip, turn to the left","left")):
                for spoken in (False,True):
                    with self.subTest(text=text,spoken=spoken):
                        self.assertEqual(agent.reply({"text":text},{"catalog":MENU},microphone=spoken)["suggest"],cue)
        with patch.object(agent,"_completion",return_value="左转还是右转？") as writer:
            ask=agent.reply({"text":"帮我转个向"},{"catalog":MENU})
            writer.assert_called_once()
            self.assertIn("左转",ask["text"]);self.assertNotIn("suggest",ask)

    def job(self,cue):
        return AgentDrive("test","private",cue,109.,Event(),sent_at=100.)

    def sample(self,j,t,yaw=0,**other):
        return j.end_input(t,dict(t=t,request_id="test",yaw_deg=yaw,**other))

    def test_quarter_turn_is_signed_not_timed(self):
        for cue,sign in (("left",1),("right",-1)):
            j=self.job(cue)
            for i,y in enumerate((0,25,53,82,88)):
                self.assertEqual(self.sample(j,100+i*.22,sign*y),i==4)
            self.assertTrue(self.sample(self.job(cue),100.2,-20*sign))

    def test_autonomous_right_never_completes_on_peak_or_wrong_direction(self):
        from malecns_lab.exhibit.agent_drive import RIGHT_BRAKE_DEG, right_turn_result
        for angle in (-81., -89.999, 90., -96., None, float("nan")):
            self.assertNotEqual(right_turn_result(angle)[0],"completed")
        for angle in (-90.,-92.5,-95.):
            self.assertEqual(right_turn_result(angle)[:2],("completed","turn_target_reached"))
        job=self.job("right");job.autonomous=True
        for i,progress in enumerate((0.,81.,88.,90.,RIGHT_BRAKE_DEG)):
            self.assertEqual(self.sample(job,100+i*.2,-progress),i==4)

    def test_quarter_turn_coasts_and_corrects_only_measured_recoil(self):
        from math import radians
        from malecns_lab.exhibit.agent_drive import RightTurnServo
        for finish,expected in ((93.,None),(88.,0.)):
            servo=RightTurnServo()
            def tick(t,angle): return servo.command(t,-radians(angle),-.7)
            self.assertLess(tick(0.,81.),0.)
            self.assertEqual(tick(.5,93.),0.)
            self.assertEqual(tick(1.,92.9),0.)
            rate=tick(2.2,finish)
            if expected is None:
                self.assertIsNone(rate)
                self.assertEqual(servo.trims,0)
            else:
                self.assertLess(rate,0.)
                self.assertEqual(servo.trims,1)
        self.assertIsNone(tick(2.3,106.))
        self.assertIsNone(tick(2.3,-10.))

    def test_walk_timer_starts_on_gait_not_on_request(self):
        for cue in ("forward","backward"):
            j=self.job(cue)
            self.assertFalse(self.sample(j,100.3,gate="drive_start"))
            for i in range(9):
                self.assertEqual(self.sample(j,100.8+.25*i,gate="drive"),i==8)

    def test_missing_frozen_invalid_feedback_timeout_and_voice_link_loss(self):
        j=self.job("right")
        self.assertFalse(j.end_input(100.1,None));self.assertTrue(j.end_input(101.6,None))
        for f in (dict(t=100.,yaw_deg=1,request_id="old"),dict(t=100.,yaw_deg=float("nan"),request_id="test")):
            self.assertTrue(j.end_input(100.1,f))
        self.assertFalse(self.sample(j,100.1));self.assertTrue(j.end_input(100.8,dict(t=100.1,yaw_deg=0,request_id="test")))
        self.assertTrue(self.sample(j,106.1));j.disconnected.set()
        self.assertTrue(self.sample(j,100.3))

    def test_cold_start_requires_a_fresh_prepared_ack_then_keeps_normal_watchdog(self):
        j=self.job("right");j.prepare_required=True
        self.assertFalse(j.end_input(102.2,None));self.assertIsNone(j.armed_at)
        self.assertFalse(self.sample(j,102.4,gate="prepared"))
        self.assertEqual(j.armed_at,102.4)
        self.assertFalse(self.sample(j,102.55,-5))
        self.assertTrue(j.end_input(103.3,None))
        for f in (None,dict(t=104.6,request_id="test",gate="prepared",yaw_deg=0)):
            j=self.job("right");j.prepare_required=True
            self.assertTrue(j.end_input(104.6,f));self.assertIsNone(j.armed_at)
        for fields in (dict(gate="drive"),dict(gate="prepared",request_id="previous"),dict(gate="prepared",t=100.)):
            j=self.job("left");j.prepare_required=True
            f=dict(request_id="test",gate="prepared",t=102.,yaw_deg=0);f.update(fields)
            self.assertTrue(j.end_input(102.,f));self.assertIsNone(j.armed_at)

    def test_quarter_turn_brakes_only_in_requested_direction_and_never_exceeds_stick(self):
        import math
        for cue,sign in (("left",1),("right",-1)):
            rates=[quarter_turn_rate(cue,sign*.85,sign*math.radians(a)) for a in (0,65,84,95)]
            self.assertEqual(rates[0],sign*.85)
            self.assertTrue(all(0 < y*sign <= x*sign for x,y in zip(rates,rates[1:])))
            self.assertEqual(quarter_turn_rate(cue,sign*.1,0),sign*.1)
