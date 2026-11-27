"""The simulator's gate is independent of the host's monitor or a browser cleanup packet."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from malecns_lab.exhibit.drive import LEASE_SECONDS, SimPermit, RenewedVelocity


class DrivePermitTests(unittest.TestCase):
    def test_loss_and_release_are_sticky(self):
        with tempfile.TemporaryDirectory() as t,patch('malecns_lab.exhibit.drive.time.monotonic') as clock:
            p=Path(t); rid='e'*32; f=p/'drive-lease.json'; clock.return_value=10
            def grant(n,end):f.write_text(json.dumps(dict(id=rid,seq=n,until=end)))
            permit=SimPermit(p,rid);grant(1,10.5)
            self.assertEqual(permit.read(),10.5)
            clock.return_value=10.6;grant(2,10.9)
            self.assertEqual(permit.read(),0)
            self.assertEqual(permit.ended,'expired')
            second=SimPermit(p,rid);self.assertEqual(second.read(),10.9)
            (p/'drive-end.json').write_text(json.dumps(dict(id=rid,reason='release')))
            grant(3,11);self.assertEqual(second.read(),0)
            self.assertEqual(second.ended,'release')

    def test_renewal_cannot_restart_an_expired_motor_segment(self):
        class Core(RenewedVelocity):
            clock=staticmethod(lambda:10)
            intent_deadline=property(lambda s:s._expires)
            _active_reason=lambda s,now:None
        core=Core();core._expires=10
        self.assertFalse(core.follow_permit(10.5))
        core._expires=10.2
        self.assertFalse(core.follow_permit(10+LEASE_SECONDS+.01))
        self.assertTrue(core.follow_permit(10.55))
        self.assertEqual(core.intent_deadline,10.55)

    def test_straight_trim_points_to_heading_and_never_overrides_limit(self):
        from malecns_lab.exhibit.drive import straight_steering
        self.assertEqual(straight_steering(.01),0.)
        self.assertLess(straight_steering(.15),0.)
        self.assertEqual(straight_steering(-.15),-straight_steering(.15))
        self.assertAlmostEqual(straight_steering(.5),-.24)
        self.assertIsNone(straight_steering(.5001))
        self.assertIsNone(straight_steering(-.51))
        with self.assertRaises(ValueError): straight_steering(float("nan"))
