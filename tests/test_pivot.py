"""Pure four-direction envelope and the simulation adapter. No ROS or hardware."""
import math
from types import SimpleNamespace as NS
import unittest

from malecns_lab.exhibit.joystick import DriveStick, HeldStick
from malecns_lab.exhibit.pivot import HeldPivot
from scripts.sim_base import EndGrip, held_sim_target


def status(linear=(-1., .8), angular=(-1., 1.), mode=1):
    def bounds(pair): return NS(min_value=pair[0], max_value=pair[1])
    return NS(speed_status=NS(speed_mode=NS(value=mode), forward_bounds=bounds(linear),
                              angular_bounds=bounds(angular)))


class StickLimits(unittest.TestCase):
    def test_panel_is_symmetric_within_live_bounds_without_a_progress_budget(self):
        m=status(linear=(-1.,.8),angular=(-.95,.85))
        for key,want in (("forward",(.8,0.,0.)),("backward",(-.8,0.,0.)),("left",(0.,0.,.8)),
                         ("right",(0.,0.,-.8)),("backward_left",(-.8,0.,.8))):
            with self.subTest(key=key):
                stick=DriveStick(key,m,panel=True)
                for t,walking,distance,angle in ((0.,False,0.,0.),(3.,True,0.,0.),
                                                  (6.,True,0.,0.),(12.,True,0.,-2*math.tau)):
                    self.assertEqual(stick.target(t,(t,m),t,walking,distance,angle),want)
                narrower=status(linear=(-.6,.4),angular=(-.4,.55))
                self.assertEqual(stick.target(13.,(13.,narrower),13.,True,0.,0.),
                                 tuple(v/2 for v in want))
                with self.assertRaises(ValueError): stick.target(14.,(12.,m),14.,True,0.,0.)

    def test_missing_invalid_or_too_small_direction_fails_before_motion(self):
        for key, msg in (("left", NS()), ("forward", status(mode=2)),
                         ("left", status(angular=(-1., .2))), ("right", status(angular=(0., 1.))),
                         ("backward", status(linear=(0., .8))), ("forward", status(linear=(.1, .8))),
                         ("forward", status(linear=(-1., math.nan))), ("left", status(angular=(-1., math.inf)))):
            with self.subTest(key=key), self.assertRaises(ValueError): HeldStick(key, msg)

    def test_live_narrower_limits_and_updates_fail_closed_in_both_axes(self):
        m=status(linear=(-.31,.47),angular=(-.35,.45))
        for key,want in (("forward",.47),("backward",-.31),("left",.45),("right",-.35)):
            with self.subTest(key=key):
                s=HeldStick(key,m)
                for i in range(23):
                    t=i*.05; v=s.command(t,(t,m),t,walking=True,progress=.4*t)
                    if i==10:self.assertAlmostEqual(v,(s.entry+want)/2)
                self.assertAlmostEqual(v,want)
                with self.assertRaises(ValueError):
                    s.command(1.15,(1.15,status()),1.15,walking=True,progress=1.)
                self.assertIsNone(s.command(1.2,(1.2,m),1.2,walking=True,progress=1.))
        for t,mc,od in ((1.,.79,1.),(1.,1.,.79),(1.,1.1,1.),(1.,math.nan,1.)):
            with self.subTest(t=t,mc=mc,od=od),self.assertRaises(ValueError):
                HeldStick("forward",m).command(t,(mc,m),od,walking=True,progress=.1)

    def test_high_or_unclassified_handset_samples_do_not_raise_low_speed_ceiling(self):
        m=status(linear=(-2.,1.8),angular=(-2.,2.))
        for key,cap in (("forward",.8),("backward",1.),("left",1.),("right",1.)):
            self.assertEqual(HeldStick(key,m).cap,cap)
        with self.assertRaises(ValueError):HeldStick("forward",status(mode=3))

    def test_simulator_uses_same_ramp_after_ownership_and_no_speed_from_setup_time(self):
        m=status()
        for key,entry,full in (("left",.25,1.),("right",-.25,-1.),
                               ("forward",.20,.8),("backward",-.20,-1.)):
            with self.subTest(key=key):
                s=DriveStick(key,m); axis=s.axes[0]
                core=NS(state="CLAIMING",mc=NS(mode="STAND_DEFAULT", action_status=100),
                        odom=NS(received=0.),_active_reason=lambda now:None,ready_reason=lambda now:None)
                for t in (0.,.1,.2,.3):
                    core.odom.received=t
                    self.assertEqual(held_sim_target(core,s,(t,m),t,0.,0.),axis.vector(entry))
                core.state="FORWARD";core.mc.mode="LOCOMOTION_DEFAULT"
                for i in range(61):
                    t=.4+i/50;core.odom.received=t
                    cmd=held_sim_target(core,s,(t,m),t,axis.sign*i/50*.4,axis.sign*i/50*.4)
                    expected=entry+(full-entry)*min(i/50,1.)
                    for a,b in zip(cmd,axis.vector(expected)):self.assertAlmostEqual(a,b)
                core._active_reason=lambda now:"ownership_lost"
                with self.assertRaises(RuntimeError):held_sim_target(core,s,(t,m),t,2.,2.)

    def test_native_gait_refusal_only_ends_an_owned_healthy_input(self):
        core=NS(state="FORWARD",mc=NS(mode="STAND_DEFAULT",action_status=200),odom=NS(received=1.))
        for reason,ready,expected in (
                ("startup_transition_timeout",None,EndGrip), ("mc_not_ready","mc_not_ready",EndGrip),
                ("startup_transition_timeout","ownership_lost",RuntimeError),
                ("startup_transition_timeout","odom_unavailable",RuntimeError),
                ("mc_not_ready","not_upright",RuntimeError), ("intent_expired",None,RuntimeError)):
            core._active_reason=lambda now:reason
            core.ready_reason=lambda now:ready
            with self.subTest(reason=reason,ready=ready), self.assertRaises(expected):
                held_sim_target(core,None,(1.,status()),1.,0.,0.)

    def test_arc_axes_have_independent_bounds_and_a_stall_ends_both(self):
        for v,sv in (("forward",1),("backward",-1)):
            for w,sw in (("left",1),("right",-1)):
                m=status(); stick=DriveStick(v+"_"+w,m)
                self.assertEqual(stick.target(0.,(0.,m),0.,True,0.,0.),(.2*sv,0.,.25*sw))
                self.assertFalse(stick.measured(.2*sv,0.))
                self.assertTrue(stick.measured(.2*sv,.3*sw))
                for i in range(1,20):
                    t=i*.1
                    self.assertIsNotNone(stick.target(t,(t,m),t,True,t*sv,0.))
                self.assertIsNone(stick.target(2.,(2.,m),2.,True,2.*sv,0.))
        with self.assertRaises(ValueError): DriveStick("forward_left",status(angular=(0.,.1)))

    def test_stall_wrong_way_or_wobble_cannot_charge_full_stick_or_restart(self):
        m=status()
        for key,cap in (("right",.60),("left",.60),("forward",.20),("backward",.20)):
            s=HeldStick(key,m);s.command(0.,(0.,m),0.,walking=True,progress=0.)
            for i in range(1,39):
                t=i*.05;v=s.command(t,(t,m),t,walking=True,progress=-.02*(i%3))
                self.assertLessEqual(abs(v),cap+1e-10)
            self.assertIsNone(s.command(2.,(2.,m),2.,walking=True,progress=0.))
            self.assertIsNone(s.command(2.1,(2.1,m),2.1,walking=True,progress=2.))

    def test_missed_ticks_cannot_jump_and_new_press_starts_from_entry(self):
        m=status()
        p=HeldPivot(-.25,m)
        self.assertEqual(p.command(0.,(0.,m),0.,walking=True,yaw=0.),-.25)
        self.assertGreaterEqual(p.command(.8,(.8,m),.8,walking=True,yaw=-1.),-.325001)
        self.assertIsNone(p.command(.82,(.82,m),.82,walking=False,yaw=-1.))
        self.assertIsNone(p.command(.84,(.84,m),.84,walking=True,yaw=-2.))
        self.assertEqual(HeldPivot(-.25,m).command(.84,(.84,m),.84,walking=False,yaw=-2.),-.25)
