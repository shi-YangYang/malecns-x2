"""Exercise the PC2 link watcher without network access, sleep or elevated privileges."""
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from deploy import pc2_link_watch as w


def snapshot(second):
    return w.Sample(2, 4, 22675484, 27955140557, 1558886 + 9 * second,
                    (24299 + 2048 * second) % 65536)


class IdentityTests(unittest.TestCase):
    def test_sysfs_and_netlink_must_refer_to_the_same_onboard_interface(self):
        with tempfile.TemporaryDirectory() as work, patch.object(w, "NIC", Path(work)), \
                patch.object(w, "same_device", return_value=True), patch.object(w, "ip_json") as net:
            (w.NIC / "ifindex").write_text("2")
            iface = dict(ifindex=2, flags=["UP"], addr_info=[dict(local=w.LOCAL, prefixlen=24)])
            route = dict(dev=w.IFACE, prefsrc=w.LOCAL)
            for updates in ({"ifindex": 1}, {"flags": ["LOOPBACK"]}, {"addr_info": []}):
                net.side_effect = [[{**iface, **updates}]]
                self.assertFalse(w.port_matches())
            net.side_effect = [[iface], [route], [dict(route, dev="wifi0")]]
            self.assertFalse(w.port_matches())
            net.side_effect = [[iface], [route], [route]]
            self.assertTrue(w.port_matches())


class PC2LinkWatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "ifindex").write_text("2")
        self.now = 600
        self.read = snapshot(0)
        for name, value in (("STATE", self.root / "state.json"), ("NIC", self.root),
                            ("RECEIVER", self.root)):
            self.enter(patch.object(w, name, value))
        self.enter(patch.object(w.time, "monotonic", side_effect=lambda: self.now))
        self.enter(patch.object(w, "sample", side_effect=lambda: self.read))
        self.identity = self.enter(patch.object(w, "same_device", return_value=True))
        self.net = self.enter(patch.object(w, "ip_json", return_value=[{"ifindex": 2}]))
        self.matches = self.enter(patch.object(w, "port_matches", return_value=True))
        self.reset = self.enter(patch.object(w, "set_link"))
        self.check = self.enter(patch.object(w, "verify_recovery"))
        self.probe = self.enter(patch.object(w, "peers", side_effect=self.unreachable))
        self.sid = "a" * 32
        self.session = self.root / ("interactive-pc2-" + self.sid) / ("robot-" + self.sid)
        (self.session / "requests").mkdir(parents=True)
        (self.session / "tx.lock").touch()
        self.watch = w.Watch()

    def enter(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def unreachable(self):
        self.read = replace(self.read, missed=self.read.missed + 4, sent=self.read.sent + 2)
        return (1, 1)

    def control(self, **kwargs):
        link = dict(t=self.now, session=self.sid, mode="real", ready=False)
        (self.session / "link.json").write_text(json.dumps({**link, **kwargs}))

    def advance(self, start, stop=24, make=snapshot, **link):
        for elapsed in range(0, stop + 1, 2):
            self.now = start + elapsed
            self.read = make(elapsed)
            self.control(**link)
            self.watch.tick()

    def test_frozen_receive_with_wrap_only_cycles_once_and_preserves_budget_on_restart(self):
        self.advance(600)
        self.assertEqual([c.args[0] for c in self.reset.call_args_list], [False, True])
        self.check.assert_called_once()
        self.watch = w.Watch()
        self.advance(680)
        self.assertEqual(self.reset.call_count, 2)
        self.advance(920)
        self.assertEqual(self.reset.call_count, 4)
        self.watch = w.Watch()
        self.advance(1300)
        self.assertEqual(self.reset.call_count, 4)
        self.advance(4210)
        self.assertEqual(self.reset.call_count, 6)

    def test_healthy_idle_boot_carrier_loss_and_interrupted_observation_do_not_probe(self):
        self.advance(1)
        self.advance(700, stop=22)
        self.advance(800, stop=22)
        self.advance(900, make=lambda t: replace(snapshot(t), packets=1 + t))
        self.advance(1000, make=lambda t: replace(snapshot(t), octets=10 + t))
        self.advance(1100, make=lambda t: replace(snapshot(t), missed=9))
        self.advance(1200, make=lambda t: replace(snapshot(t), sent=6))
        self.advance(1300, make=lambda t: None if t == 16 else snapshot(t))
        self.advance(1400, make=lambda t: replace(snapshot(t), changes=t // 10))
        self.advance(1500, make=lambda t: replace(snapshot(t), packets=0))
        self.advance(1600, make=lambda t: replace(snapshot(t), missed=min(t, 12) * 900))
        self.probe.assert_not_called()
        self.reset.assert_not_called()

    def test_probe_errors_reachable_peer_or_late_receive_cancel_recovery(self):
        for i, code in enumerate(((1, 0), (0, 1), (2, 1), (1, 2), (1, 1))):
            self.probe.side_effect = None
            self.probe.return_value = code
            self.advance(600 + 60 * i)
        def resumed():
            self.read = replace(self.read, packets=self.read.packets + 1, sent=self.read.sent + 2,
                                missed=self.read.missed + 100)
            return (1, 1)
        self.probe.side_effect = resumed
        self.advance(1000)
        self.matches.return_value = False
        self.advance(1100)
        self.assertEqual(self.probe.call_count, 6)
        self.reset.assert_not_called()

    def test_no_recovery_with_enabled_queued_active_or_uncertain_control(self):
        self.advance(600, ready=True)
        self.advance(700, next_only="pending")
        self.advance(800, t=10)
        self.advance(900, session="b" * 32)
        (self.session / "next.json").touch()
        self.advance(1000)
        (self.session / "next.json").unlink()
        req = self.session / "requests" / "action"
        req.mkdir()
        self.advance(1100)
        self.reset.assert_not_called()
        (req / "done.json").touch()
        (self.session / "wire-closed.json").touch()
        (self.session / "shutdown").touch()
        self.advance(1200, t=100)
        self.assertEqual(self.reset.call_count, 2)

    def test_link_up_always_attempted_and_interrupted_recovery_only_retries_up(self):
        self.reset.side_effect = [subprocess.TimeoutExpired("ip", 5), None]
        with self.assertRaises(subprocess.TimeoutExpired):
            self.advance(600)
        self.assertEqual([c.args[0] for c in self.reset.call_args_list], [False, True])
        self.reset.side_effect = [None, OSError("failed"), None]
        with self.assertRaises(OSError):
            self.advance(1000)
        self.assertEqual(json.loads(w.STATE.read_bytes())["pending"], 2)
        self.identity.return_value = False
        with self.assertRaises(RuntimeError):
            w.restore()
        self.identity.return_value = True
        w.restore()
        self.assertIsNone(json.loads(w.STATE.read_bytes())["pending"])
        self.assertEqual([c.args[0] for c in self.reset.call_args_list], [False, True, False, True, True])
        self.check.assert_not_called()


if __name__ == "__main__":
    unittest.main()
