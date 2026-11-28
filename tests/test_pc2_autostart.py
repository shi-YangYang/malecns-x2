"""Restart the real paired listener with the same disk and a recording SDK, never a robot."""
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from malecns_lab.exhibit.pc2_board import board_model
from test_pc2_wifi import FIXTURE, PairedLoopback, load, moves, rows, wait


class ContainerIdentity(unittest.TestCase):
    def test_masked_firmware_accepts_only_the_read_only_kernel_model(self):
        target = "/run/malecns-pc2-device-model"
        mount = f"71 59 0:22 /firmware/devicetree/base/model {target} ro,nosuid - sysfs sysfs ro"
        def model(path):
            if str(path) == target: return b"NVIDIA Jetson Orin NX"
            raise FileNotFoundError
        with patch.object(Path, "read_bytes", model):
            for record in (mount, mount.replace("sysfs sysfs", "ext4 /dev/disk"),
                           mount.replace("ro,nosuid", "rw,nosuid"), mount.replace("/base/model", "/base/serial")):
                with self.subTest(record=record), patch.object(Path, "read_text", return_value=record):
                    if record == mount: self.assertIn(b"Orin NX", board_model())
                    else:
                        with self.assertRaises(ValueError): board_model()


class ReceiverBoot(PairedLoopback):
    def test_restart_with_held_request_waits_for_pair_and_fresh_press(self):
        self.assertFalse(list(self.state.glob("*/robot-*")))
        old_host, old_board, client = self.host()
        old_press = self.press(old_host, "forward")
        wait(lambda: len(moves(rows(old_board))) >= 2)

        self.service.terminate()  # Same SIGTERM as a normal stop of the dedicated container.
        self.assertEqual(self.service.wait(timeout=20), 0)
        wait(lambda: client.poll() is not None)
        self.assertTrue((old_board/"requests"/old_press.name/"decision.json").is_file())
        revoked = load(old_board/"wire-closed.json")["t"]
        self.assertFalse([m for m in moves(rows(old_board)) if m["t"] > revoked])
        old_events = rows(old_board)

        beacon = self.state/"listening.json"
        beacon.unlink()
        reboot = self.proc([str(FIXTURE), "serve", str(self.boardcfg)])
        self.radio.port = wait(lambda: load(beacon))["port"]  # same client endpoint
        time.sleep(.60)  # longer than a PC2 lease; the old browser is still holding
        self.assertIsNone(reboot.poll())
        self.assertEqual(list(self.state.glob("*/robot-*")), [old_board])
        self.assertEqual(rows(old_board), old_events)

        new_host, new_board, _ = self.host()
        self.assertNotEqual(new_board, old_board)
        self.assertFalse([e for e in rows(new_board) if e["kind"] in ("register","velocity")])
        self.press(new_host, "right")
        wait(lambda: any(m["w"] != 0 for m in moves(rows(new_board))))
        print("restart: idle SDK sessions=0; replay=0; paired without press=0 commands; fresh right press accepted", flush=True)
