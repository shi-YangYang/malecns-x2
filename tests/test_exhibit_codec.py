import unittest
from unittest.mock import Mock

from malecns_lab.exhibit.codec import observe_action, symbols_for


class TemporalReadout(unittest.TestCase):
    def run_word(self, cue, votes, windows=([1., 0.], [1., 0.])):
        brain, readout = Mock(), Mock()
        brain.observe.return_value = (windows, [{"spikes": 7}])
        readout.templates = [[1., 0.], [0., 2.]]
        readout.classify.side_effect = [
            (a if a == b else "idle", {"window_votes": [a, b]}) for a, b in votes
        ]
        result = observe_action(brain, readout, cue)
        self.assertEqual([c.args[0] for c in brain.observe.call_args_list], list(symbols_for(cue)))
        for call in readout.classify.call_args_list:
            self.assertIs(call.args[0], windows)
        return result

    def test_reconstruction_uses_measured_not_requested_laterality(self):
        # Ask for the right handshake but feed measured LEFT handshake windows.
        outcome, info, trace = self.run_word("preset_1003_2",
            [(s, s) for s in symbols_for("preset_1003_1")])
        self.assertEqual(outcome, "preset_1003_1")
        self.assertEqual(info["symbols"], ["forward", "left", "left"])
        self.assertEqual([r["segment"] for r in trace], [1, 2, 3])

    def test_reverse_requires_both_active_symbols(self):
        left, right = ("left", "left"), ("right", "right")
        self.assertEqual(self.run_word("backward", [left, right])[0], "backward")
        for other in (("idle", "idle"), left, ("left", "right")):
            with self.subTest(other=other):
                self.assertNotEqual(self.run_word("backward", [left, other])[0], "backward")

    def test_one_conflicting_window_rejects_the_word(self):
        outcome, info, _ = self.run_word("preset_1003_2", [
            ("forward", "forward"), ("left", "right"), ("right", "right")])
        self.assertIsNone(outcome)
        self.assertEqual(info["symbols"], ["forward", None, "right"])

    def test_quiet_measurement_not_abstention_is_idle(self):
        votes = [("idle", "idle")]
        self.assertIsNone(self.run_word("idle", votes)[0])  # strong unrecognized pattern
        self.assertIsNone(self.run_word("idle", votes, ([float("nan"), 0], [0, 0]))[0])
        self.assertEqual(self.run_word("idle", votes, ([.02, 0], [0, 0]))[0], "idle")
