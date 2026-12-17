"""No display, Docker daemon, Wi-Fi access or live robot required."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import Mock, patch

from deploy import venue_watch as watch

backend = runpy.run_path(str(Path(__file__).resolve().parents[1] / "deploy/venue-backend-watch.py"))


class DisplayRoles(unittest.TestCase):
    def test_roles_follow_devices_across_hotplug(self):
        touch = ("A", "Touch", "1")
        wall = ("B", "Projector", "1")

        def devices(*pairs):
            return [((connector, *identity), [], {}) for connector, identity in pairs]

        both = devices(("HDMI-2", touch), ("HDMI-1", wall))
        roles = watch.bind_outputs(both, "HDMI-2", "HDMI-1")

        def resolve(*pairs):
            return watch.resolve_outputs(devices(*pairs), roles)

        self.assertEqual(watch.resolve_outputs(both, roles), ("HDMI-2", "HDMI-1"))
        self.assertEqual(resolve(("HDMI-1", touch)), ("HDMI-1", None))
        self.assertEqual(resolve(("HDMI-2", wall)), (None, "HDMI-2"))
        self.assertEqual(resolve(("HDMI-1", touch), ("HDMI-2", wall)), ("HDMI-1", "HDMI-2"))
        self.assertEqual(resolve(("HDMI-2", ("B", "Other", "1"))), (None, None))
        self.assertEqual(resolve(("HDMI-1", touch), ("HDMI-2", touch)), (None, None))
        with self.assertRaises(ValueError):
            watch.bind_outputs(devices(("a", touch), ("b", touch)), "a", "b")

    def test_touch_only_pairing_does_not_claim_other_displays(self):
        touch = (("A", "T", "Panel", "1"), [], {})
        roles = watch.bind_outputs([touch], "A", "B")
        unknown = (("B", "U", "Unknown", "2"), [], {})
        self.assertEqual(watch.resolve_outputs([touch, unknown], roles), ("A", None))


class Watch(unittest.TestCase):
    def setUp(self):
        self.p = Mock(pid=101)
        self.g = watch.WindowGuard(self.p, "control", (0, 0), 0)
        self.w = Mock()
        self.w.get_pid.return_value = 101
        self.w.get_class_instance_name.return_value = "127.0.0.1__control"
        self.w.get_name.return_value = "Exhibit [mx:100]"
        self.w.is_minimized.return_value = False
        self.w.is_fullscreen.return_value = True
        self.w.get_geometry.return_value = (0, 0, 1920, 1080)

    def test_heartbeat_and_outage_are_not_browser_exits(self):
        for t in (1, 5, 39, 72):
            self.w.get_name.return_value = f"Exhibit [mx:{t}]"
            self.g.observe([self.w], t, True)
        self.g.observe([self.w], 144, False)
        self.g.observe([self.w], 160, True)
        self.p.terminate.assert_not_called()
        self.g.observe([self.w], 190, True)
        self.p.terminate.assert_called_once()
        self.g.observe([self.w], 199, True)
        self.p.kill.assert_called_once()

    def test_blank_screen_and_minimize(self):
        self.w.get_name.return_value = "Exhibit"
        self.w.is_minimized.return_value = True
        self.w.is_fullscreen.return_value = False
        self.g.observe([self.w], 15, True)
        self.w.unminimize.assert_called_once()
        self.w.set_fullscreen.assert_called_with(True)
        self.p.terminate.assert_not_called()
        self.g.observe([self.w], 66, True)
        self.p.terminate.assert_called_once()

    def test_ignore_other_process_and_only_replace_missing_role(self):
        self.w.get_pid.return_value = 102
        self.g.observe([self.w], 30, True)
        self.p.terminate.assert_called_once()
        self.w.unminimize.assert_not_called()

    def test_only_recover_sustained_wrong_output(self):
        self.w.get_geometry.return_value = (1920, 0, 1920, 1080)
        self.g.observe([self.w], 1, True)
        self.w.get_geometry.return_value = (0, 0, 1920, 1080)
        self.g.observe([self.w], 6, True)
        self.w.get_geometry.return_value = (1920, 0, 1920, 1080)
        self.g.observe([self.w], 12, True)
        self.p.terminate.assert_not_called()
        self.g.observe([self.w], 21, True)
        self.p.terminate.assert_called_once()

    def test_press_and_free_mode_are_not_idle(self):
        state = dict(operation=dict(mode="manual", phase="idle"))
        self.assertTrue(watch.idle(state))
        self.assertFalse(watch.idle(dict(state, current=dict(phase="sent"))))
        self.assertFalse(watch.idle(dict(operation=dict(mode="free", phase="idle"))))
        for i in range(6):
            self.g.memory(i*60, 2200+i*130, 950, False)
        self.g.memory(360, 2980, 4000, True)
        self.p.terminate.assert_not_called()
        self.g.memory(420, 3110, 900, True)
        self.p.terminate.assert_called_once()

    def test_rediscover_after_output_or_usb_changes(self):
        m = watch.TouchMap("HDMI-2", "HDMI-1")
        single = "HDMI-2 connected primary 1920x1080+0+0"
        wide = single + "\nHDMI-1 connected 1920x1080+1920+0"
        mirror = single + "\nHDMI-1 connected 1920x1080+0+0"
        topo = [single, ""]
        commands = []
        def fake(*args):
            if args == ("xrandr", "--current", "--query"): return topo[0]
            if args[1] == "list": return topo[1]
            commands.append(args)
            return ""
        with patch.object(watch, "command", fake):
            topo[1]="Panel id=10 [slave  pointer  (2)]\nTouchpad id=11 [slave  pointer  (2)]"
            def cli(*args):
                if args[1]=="list" and args[2]=="--long":
                    return "Touch mode: direct" if args[3] == "10" else "Touch mode: dependent"
                return fake(*args)
            with patch.object(watch, "command", cli):
                for i,s in enumerate((single,single,wide,mirror,wide,"",single)):
                    topo[0]=s
                    m.sync(i*6)
        self.assertEqual(4,commands.count(("xinput","map-to-output","10","HDMI-2")))
        self.assertEqual(1,sum(cmd[0]=="xrandr" for cmd in commands))
        self.assertFalse(any("11" in cmd for cmd in commands))

    def test_health_is_local_and_restarts_are_bounded(self):
        failed, step = backend["failed_id"], backend["advance"]
        info=["abc","running","unhealthy","malecns-x2-venue","screens"]
        self.assertEqual(failed(info),"abc")
        for i,key in ((1,"exited"), (2,"starting"), (2,"healthy"), (3,"other"), (4,"other")):
            row=info.copy(); row[i]=key
            self.assertIsNone(failed(row))
        s={}
        self.assertEqual([step(s,k,20*i) for i,k in enumerate(["abc","abc",None,"abc","abc","abc"])],
                         [False,False,False,False,False,True])
        s["restarts"]=[100]
        self.assertFalse(step(s,"abc",120))
        self.assertFalse(step(s,"abc",500))
        self.assertFalse(step(s,"abc",520))
        self.assertTrue(step(s,"abc",540))
        s["restarts"].append(540)
        self.assertFalse(step(s,"abc",920))
        self.assertFalse(step(s,"abc",940))
        self.assertFalse(step(s,"abc",960))

    def test_no_restart_if_manually_stopped_during_check(self):
        from tempfile import TemporaryDirectory
        row=["abc","running","unhealthy","malecns-x2-venue","screens"]
        with TemporaryDirectory() as d, patch.dict(backend["main"].__globals__, {
            "STATE":Path(d)/"state","inspect":Mock(side_effect=[row,row,row,[]])
        }), patch("subprocess.run") as docker:
            for _ in range(3): backend["main"]()
            docker.assert_not_called()
