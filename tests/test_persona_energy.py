"""Exhibit mood is shared, not part of control admission or wire permissions."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from malecns_backend.api.routes.state import screen_snapshot
from malecns_backend.api.server import Server
from malecns_lab.exhibit.free_planner import plan
from malecns_lab.exhibit.live import LiveExhibit
from malecns_lab.exhibit.persona_energy import PersonaEnergy
from malecns_lab.exhibit.voice.lane import BoardAudio
from pip_provider_fixture import provider, tool, words


def mood_snapshot(call):
    prompt = call["messages"][0]["content"]
    return next(json.loads(line) for line in prompt.splitlines() if line.startswith('{"pose":'))


class Energy(TestCase):
    def test_rest_idle_activity_and_caps_are_time_based(self):
        now = 0.
        meter = PersonaEnergy(clock=lambda: now)
        self.assertEqual(meter.value, 70)
        meter.question("你好")
        meter.question("脑机赛车")
        self.assertEqual(meter.value, 89)
        meter.head_touch()
        self.assertEqual(meter.mood()["level"], "能量充沛")
        self.assertEqual(meter.value, 100)
        meter.performance(dance=True)
        meter.performance()
        meter.walking(first=True)
        for _ in range(100):
            meter.walking(first=False)
        self.assertEqual(meter.value, 83)
        now = 4
        meter.walking(first=False)
        self.assertEqual(meter.value, 81)
        now = 20
        self.assertEqual(meter.value, 82)
        now = 400
        self.assertEqual((meter.value,meter.mood()["level"]), (100,"能量充沛"))
        for _ in range(9):
            meter.performance(dance=True)
        self.assertEqual((meter.value,meter.mood()["level"]), (0,"极度虚弱"))
        now += 22
        self.assertEqual(meter.value, 2)
        for _ in range(4):
            meter.head_touch()
        self.assertEqual((meter.value,meter.mood()["level"]), (50,"正常"))
        now += 16
        self.assertEqual(meter.value, 51)
        now += 86400
        self.assertEqual(meter.value, 100)

    def test_chat_voice_free_mode_and_screens_share_one_meter(self):
        with TemporaryDirectory() as tmp:
            with patch.object(Thread, "start"):
                app = LiveExhibit("unused","unused","unused",Path(tmp)/"run",auto_start=False)
            with app.journal, provider([words("你好。"), tool("wait",seconds=3), words("Racing!"),
                                        words("Ready.")]) as (_,calls), Server(0,app,agent_env="/nonexistent/test.env") as s:
                self.assertIs(s.agent.energy, app.energy)
                self.assertEqual(screen_snapshot(s)["energy"], 70)
                s.agent.reply({"text":"你好","energy":0},app.snapshot())
                plan(s.agent, {"language":"zh"}, {"wait":None})
                s.agent.reply({"text":"Tell me about racing"},app.snapshot(),microphone=True,read_only=True)
                plan(s.agent, {"language":"en","topic_fact":"race"}, {"narrate":None})
                self.assertEqual([mood_snapshot(c)["energy"]["value"] for c in calls],[77,77,89,89])
                self.assertEqual(screen_snapshot(s)["energy"], 89)
                self.assertEqual(app.seq, 0)
                self.assertFalse(app.active)

    def test_same_choices_at_zero_and_full_power(self):
        with provider([tool("move",cue="forward"),tool("move",cue="forward")]) as (agent,calls):
            for _ in range(6): agent.energy.performance(dance=True)
            for value in (0,100):
                if value:
                    for _ in range(9): agent.energy.head_touch()
                self.assertEqual(plan(agent, {"language":"zh"}, {"move":["forward"],"wait":None}), ("move","forward"))
                state = mood_snapshot(calls[-1])
                self.assertEqual(state["energy"]["value"], value)
                self.assertEqual(set(state["tools"]), {"wait","move"})
                self.assertEqual(agent.energy.value,value)

    def test_touch_edge_is_once_only_and_never_grants_audio(self):
        board = BoardAudio()
        with board.lease():
            board.touch(2)
            board.touch(2)
            first, second = [board.step(None,b"") for _ in range(2)]
            self.assertIs(first[0]["head_touch"], True)
            self.assertNotIn("head_touch", second[0])
            self.assertEqual(first[1]+second[1], b"")
            self.assertIsNone(board.current_capture())
        with board.lease():
            self.assertNotIn("head_touch", board.step(None,b"")[0])
