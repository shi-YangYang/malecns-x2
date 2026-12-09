"""Map data contract, from the boot observation to the exhibit. No SDK, DDS, or robot."""
import json
from math import sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from malecns_lab.exhibit.arena_calibration import board_path,save_center
from malecns_lab.exhibit.arena_view import SimulationSamples, from_wire, layout, observation, to_wire
from malecns_lab.exhibit.live import LiveExhibit, atomic, load
from malecns_lab.exhibit.pc2_board import BoardRounds
from malecns_lab.exhibit.pc2_host import HostRounds
from malecns_lab.exhibit.pc2_wire import PROTOCOL


class ArenaView(unittest.TestCase):
    def test_rotated_boot_axes_ttl_and_private_fields(self):
        self.assertEqual(layout(), dict(width_m=6, depth_m=4, buffer_width_m=6.8, buffer_depth_m=4.3, site_width_m=8, site_depth_m=5.5))
        r = observation((12, 30, 0, 1), (10.5, 31, -1, 0), 10.)
        w = to_wire(r, 10.10)
        self.assertEqual({k:v for k,v in w.items() if k != "ttl_ms"}, dict(forward_m=1., left_m=1.5, yaw_deg=90.))
        self.assertNotIn("until", w)
        bridged = from_wire(w, 6000., .1)
        self.assertLess(to_wire(bridged, 6000.2)["ttl_ms"], 560)
        for invalid in [from_wire(w, 5., 1.), from_wire(dict(w, yaw_deg=float("nan")), 5., 0),
                        from_wire(dict(w, ttl_ms=True), 5., 0), to_wire(r, 11.), to_wire(r, 9.)]:
            self.assertIsNone(invalid)

    def test_sim_hal_samples_are_not_guesses_or_replayed(self):
        reset = [12, 30, 1, 0, 0, sqrt(.5), sqrt(.5), *([0]*6)]
        samples = SimulationSamples({"stages":[dict(stage="reset", frozen=True, last=reset)]})
        def measure(stamp, t, q=(0,0,1,0)):
            return samples.measure(stamp, (10.5,31), q, t, 1000.+t)
        self.assertIsNone(measure(100, .1))
        self.assertEqual(measure(101, .3)["left_m"], 1.5)
        self.assertIsNone(measure(101, .5))               # duplicate header
        self.assertIsNone(measure(102, 1.8))               # first after loss
        self.assertIsNone(measure(103, 2., (0,0,0,0)))    # invalid quaternion
        self.assertEqual(measure(104, 2.2)["yaw_deg"], 90)
        self.assertIsNone(measure(0, 5.))
        self.assertEqual(measure(0, 5.2)["forward_m"], 1.)

    def test_physical_path_retains_control_readiness_without_a_map(self):
        sid, peer, boot = "a"*32, "b"*32, ["12345678-abcd-4444-9999-012345678901", "commissioned-writer"]
        with TemporaryDirectory() as d:
            state = Path(d); board_root = state/"board"/("robot-"+peer); board_root.mkdir(parents=True)
            host_root = state/("robot-"+sid); host_root.mkdir()
            atomic(host_root/"bridge_registration.json", dict(session_id=sid,run_id=host_root.name,target="real",
                   environment="production",mode="interactive",simulation_only=False,transport="pc2-client"))
            atomic(board_root/"link.json", dict(mode="real",session=peer,t=100.,ready=True,reason=None,
                   handset_generation=2,arena_identity=boot,presets_ready=True,center_calibration=True))
            live=state/"live.json"
            def write_sample(identity, stamp):
                live.write_text(json.dumps(dict(identity=identity,epoch="f"*32,pose=[1,1.5,0,1],t=stamp)))
                live.chmod(0o600)
            with patch("malecns_lab.exhibit.arena_store.run_directory",return_value=state), patch("time.monotonic",return_value=100.1):
                board=BoardRounds(board_root, "c"*64)
                host=HostRounds(host_root)
                app=LiveExhibit.__new__(LiveExhibit)
                app.cv=RLock();app.state={"session":sid};app.simroot=host_root;app.pc2_client=True
                app.proc=SimpleNamespace(poll=lambda:None);app.closing=Event();app.mode="real"
                write_sample(boot,100.)
                self.assertNotIn("arena",board.link())    # motion checks do not collect view telemetry
                def poll():
                    snap=board.snapshot()
                    reply=host.step(dict(protocol=PROTOCOL,session=peer,nonce="d"*32,**snap))
                    self.assertEqual(reply["op"],"poll")
                    self.assertTrue(load(host_root/"link.json")["ready"])
                    return app.arena_frame(sid)["pose"]
                self.assertIsNone(poll())
                path=board_path(state,boot);path.parent.mkdir()
                save_center(path,boot,"f"*32,(0,0,1,0))
                self.assertEqual(poll()["left_m"],1.5)
                self.assertIsNone(app.arena_frame(peer)["pose"])
                for identity,stamp in [(["different","boot"],100.),(boot,98.)]:
                    write_sample(identity,stamp);self.assertIsNone(poll())
                live.unlink();self.assertIsNone(poll())
                self.assertFalse((board_root/"next.json").exists())
                self.assertFalse((host_root/"next.json").exists())

    def test_sim_file_is_bound_to_current_session_and_wall_deadline(self):
        with TemporaryDirectory() as d, patch("time.time",return_value=50.):
            app=LiveExhibit.__new__(LiveExhibit);app.cv=RLock();app.state={"session":"current"}
            app.simroot=Path(d);app.proc=SimpleNamespace(poll=lambda:None);app.mode="dev";app.closing=Event()
            for session, stamp, live in [("current",50.,True),("previous",50.,False),("current",47.,False),("current",52.,False)]:
                atomic(app.simroot/"arena-view.json",dict(session=session,calibration_version=2,arena=observation((0,0,1,0),(0,0,1,0),stamp)))
                self.assertEqual(app.arena_frame("current")["pose"] is not None,live)
            (app.simroot/"shutdown").touch()
            self.assertIsNone(app.arena_frame("current")["pose"])
