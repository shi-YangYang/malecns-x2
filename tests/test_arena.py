"""Exhibit boundary regression tests. No ROS, network, hardware, or motor commands."""
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from malecns_lab.exhibit.arena import ArenaBlocked, ArenaBoundary, centre_limits, PlanarVelocity, HALF_EXTENTS, check_motion, relative, sim_origin, sim_pose
from malecns_lab.exhibit.arena_calibration import board_center, board_path
from malecns_lab.exhibit.arena_store import ArenaMonitor, ArenaReader
from malecns_lab.exhibit.contract import PRESETS
from malecns_lab.exhibit.robot_link import RobotLink

ORIGIN=(0.,0.,1.,0.)
ID=("12345678-abcd-4444-9999-012345678901","commissioned")
Q=(0.,-math.sqrt(.5),0.,math.sqrt(.5))
WAVE=next(iter(PRESETS.values()))


class Geometry(unittest.TestCase):
    def test_fixed_axes_and_rotated_boot_pose(self):
        self.assertEqual(HALF_EXTENTS,(2.,3.))
        self.assertEqual(relative((11.,23.,0.,1.),(12.,24.,0.,1.)),((1.,-1.),(1.,0.)))
        check_motion((11.,23.,0.,1.),(13.,23.,0.,1.),0.,0.,0.,forward=.12)  # two metres sideways is inside
        self.assertEqual(centre_limits(),(2.15,3.4))
        with self.assertRaises(ArenaBoundary):
            check_motion((11.,23.,0.,1.),(11.,25.14,0.,1.),0.,0.,0.,forward=.2)

    def test_all_four_edges_taper_then_refuse_only_the_outward_press(self):
        for axis,cap in enumerate(centre_limits()):
            for sign in (-1,1):
                for reverse in (-1,1):
                    xy=[0.,0.];h=[0.,0.];h[axis]=sign*reverse
                    rates=[]
                    for gap in (2.1,1.,.50,.28):
                        xy[axis]=sign*(cap-gap)
                        v,w=check_motion(ORIGIN,(*xy,*h),.03,0.,.01,forward=.8*reverse)
                        self.assertEqual(w,0.);self.assertGreater(v*reverse,0.);rates.append(abs(v))
                    self.assertEqual(sorted(rates,reverse=True),rates);self.assertLess(rates[-1],.24)
                    xy[axis]=sign*(cap-.06);pose=(*xy,*h)
                    with self.assertRaises(ArenaBoundary):check_motion(ORIGIN,pose,0.,0.,0.,forward=reverse*.2)
                    self.assertEqual(check_motion(ORIGIN,pose,0.,0.,0.,forward=-reverse*.8),(-reverse*.8,0.))
                    self.assertEqual(check_motion(ORIGIN,pose,0.,0.,0.,turn=.5),(0.,.5))
                    xy[axis]=sign*(cap+.01)
                    with self.assertRaises(ArenaBoundary):check_motion(ORIGIN,(*xy,*h),0.,0.,0.,turn=.5)

    def test_reverse_and_inward_corner_preserve_real_inertia(self):
        self.assertEqual(check_motion(ORIGIN,ORIGIN,.056,0.,.01,forward=-1.),(-1.,0.))
        for f in (-1,1):
            for l in (-1,1):
                pose=(f*2.07,l*3.31,-f*.6,-l*.8)
                self.assertEqual(check_motion(ORIGIN,pose,.46,0.,.08,(-f*.276,-l*.368),forward=.45),(.45,0.))
                # Previous outward momentum cannot be made safe by just reversing a requested sign.
                with self.assertRaises(ArenaBoundary):
                    check_motion(ORIGIN,pose,.70,0.,.1,(f*.42,l*.56),forward=.45)
                with self.assertRaises(ArenaBoundary):
                    check_motion(ORIGIN,pose,.70,0.,.1,forward=.45)  # no signed measurement
        # A curved grip is capped on both axes with its original turn/translation ratio.
        edge=(.25,3.,1.,0.)
        v,w=check_motion(ORIGIN,edge,.1,0.,.05,forward=.8,turn=.9)
        self.assertTrue(.18<=v<.8);self.assertAlmostEqual(v/.8,w/.9)

    def test_starting_an_inward_step_does_not_lease_a_transient_yaw_spike(self):
        # Actual first reverse step in the front-left MuJoCo corner: 1.62 rad/s
        # for a fraction of a gait cycle, though the stick asked for almost no turn.
        h=.9763
        v,w=check_motion(ORIGIN,(1.9568,2.9369,math.cos(h),math.sin(h)),.1427,-1.617,.0003,
                         (-.019,-.024),forward=-.21589,turn=.00182)
        self.assertAlmostEqual(v,-.21589);self.assertAlmostEqual(w,.00182)
        # A sustained commanded arc is still swept; neither axis can escape the cap.
        v,w=check_motion(ORIGIN,(.25,3.,1.,0.),.10,.02,.05,forward=.8,turn=1.)
        self.assertLess(v,.8);self.assertAlmostEqual(v/.8,w)

    def test_action_envelope_and_invalid_feedback(self):
        for preset in PRESETS.values():check_motion(ORIGIN,ORIGIN,0.,0.,0.,preset=preset)
        edge=(1.83,0.,1.,0.)
        check_motion(ORIGIN,edge,0.,0.,0.,turn=.5)
        for kw in (dict(preset=WAVE),dict(turn=.1,extended=True)):
            with self.assertRaises(ArenaBoundary):check_motion(ORIGIN,edge,0.,0.,0.,**kw)
        for age,angle,speed in ((.201,0.,0.),(-.01,0.,0.),(0.,float("nan"),0.),(0.,0.,float("inf"))):
            with self.assertRaises(ArenaBlocked):check_motion(ORIGIN,ORIGIN,speed,angle,age,forward=.1)
        with self.assertRaises(ArenaBlocked):check_motion(ORIGIN,ORIGIN,.1,0.,0.,(float("nan"),0.),forward=.1)
        with self.assertRaises(ArenaBoundary):check_motion(ORIGIN,(1.27,0.,1.,0.),.3,0.,0.,preset=WAVE)
        with self.assertRaises(ArenaBlocked):check_motion(ORIGIN,ORIGIN,0.,0.,0.,preset=dict(area=11,motion=9999))

    def test_rear_corners_end_an_unusable_arc_but_keep_small_straight_corrections(self):
        for side in (-1,1):
            h=-side*math.radians(53)
            state=(ORIGIN,(-1.75,side*3.10,math.cos(h),math.sin(h)),.035,-side*.02,.003,(-.02,side*.02))
            with self.assertRaises(ArenaBoundary):
                check_motion(*state,forward=-.75,turn=side*.55)
            v,w=check_motion(*state,forward=-.95,turn=side*.15)
            self.assertLess(v,-.18);self.assertGreater(w*side,0.)

    def test_signed_world_velocity_never_bridges_an_observation_gap(self):
        v=PlanarVelocity()
        self.assertIsNone(v.sample(1.,(0.,0.)))
        dx,dy=v.sample(1.1,(-.03,.04))
        self.assertAlmostEqual(dx,-.3);self.assertAlmostEqual(dy,.4)
        self.assertIsNone(v.sample(1.36,(-.1,.1)))
        self.assertIsNone(v.sample(1.36,(-.1,.1)))

    def test_sim_uses_frozen_reset_not_recent_pose(self):
        qs=(0.,0.,math.sin(.4),math.cos(.4))
        sample=(12.,5.,.68,*qs,0,0,0,0,0,0)
        r=[dict(stage="initial",frozen=True,last=[0]*13),dict(stage="reset",frozen=True,last=sample)]
        anchor=sim_origin(dict(stages=r))
        self.assertEqual(anchor,sim_pose(sample[:3],qs))
        with self.assertRaises(ArenaBlocked):sim_origin(dict(stages=r[:1]))


class BootArena(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
        self.root=Path(d.name).resolve()
        self.run=self.root/"tmpfs";self.mon=self.monitor()
        self.read=ArenaReader(self.root,self.run)
        self.link=NS(profile_ok=True,wire_profile=NS(arena_identity=ID),odom=None)

    def monitor(self):return ArenaMonitor(self.root,self.run)

    def pose(self,xy=(0.,0.),tic=101.):
        self.link.odom=(tic,0.,0.,Q,xy,0.)

    def seed(self,pose=ORIGIN,ident=ID):
        for i in range(11):self.mon.observe(ident,pose,True,100.+i/10)

    def confirm(self, now=101.01, ident=ID):
        with patch("malecns_lab.exhibit.arena_store.run_directory",return_value=self.run):
            board_center(self.root,[*ident,self.mon.epoch],now)

    def test_calibrated_center_survives_clean_receiver_restart_not_robot_reboot(self):
        self.seed();self.confirm()
        for i in range(1,16):
            self.mon.observe(ID,(i/10,0.,1.,0.),False,101.+i/10)
        self.pose((1.5,0.),102.5)
        with patch("time.monotonic",return_value=102.51):
            for reader in (self.read,ArenaReader(self.root,self.run)):
                self.assertEqual(reader.sample(self.link)[:2],(ORIGIN,(1.5,0.,1.,0.)))
        self.mon.close()
        self.mon=self.monitor();self.mon.observe(ID,(1.5,0.,1.,0.),True,239.9)
        self.mon.observe(ID,(1.5,0.,1.,0.),True,240.)
        self.pose((1.5,0.),240.)
        with patch("time.monotonic",return_value=240.01):self.assertEqual(self.read.sample(self.link)[0],ORIGIN)
        self.new_boot=("12345678-abcd-4444-9999-012345678902", ID[1])
        self.seed(ident=self.new_boot); self.link.wire_profile.arena_identity=self.new_boot;self.pose()
        with patch("time.monotonic",return_value=101.01),self.assertRaisesRegex(ArenaBlocked,"标定"):
            self.read.sample(self.link)

    def test_boot_and_legacy_coordinates_never_grant_an_origin(self):
        for suffix,row in [(".json",{"writer":ID[1],"origin":ORIGIN}),
                           (".blocked",{"invalid":True}),(".center.json",{"xy":[0,0]})]:
            (self.mon.directory/(ID[0]+suffix)).write_text(json.dumps(row))
        self.seed();self.pose()
        with patch("time.monotonic",return_value=101.01),self.assertRaisesRegex(ArenaBlocked,"标定"):
            self.read.sample(self.link)
        with patch("time.monotonic",return_value=101.01):
            self.assertIsNone(self.read.sample(self.link,require_center=False)[0])
        with patch("time.monotonic",return_value=103.),self.assertRaises(ArenaBlocked):
            self.read.sample(self.link,require_center=False)
        self.assertFalse(board_path(self.root,ID).exists())
        self.confirm()
        with patch("time.monotonic",return_value=101.01):
            self.assertEqual(self.read.sample(self.link)[0],ORIGIN)

    def test_moving_robot_and_new_writer_cannot_inherit_authority(self):
        self.seed();self.confirm()
        new=(ID[0],"different")
        for i in range(12):self.mon.observe(new,(i/20,0.,1.,0.),False,102.+i/10)
        with self.assertRaisesRegex(ArenaBlocked,"静止"):self.confirm(103.11,new)
        self.link.wire_profile.arena_identity=new;self.pose((.55,0),103.1)
        with patch("time.monotonic",return_value=103.11),self.assertRaisesRegex(ArenaBlocked,"标定"):
            self.read.sample(self.link)

    def test_jump_revokes_center_until_another_explicit_calibration(self):
        self.seed();self.confirm();old=self.mon.epoch
        for i in range(12):self.mon.observe(ID,(1.,0.,1.,0.),True,101.1+i/10)
        self.assertNotEqual(old,self.mon.epoch);self.pose((1.,0.),102.2)
        with patch("time.monotonic",return_value=102.21),self.assertRaisesRegex(ArenaBlocked,"标定"):
            self.read.sample(self.link)
        self.confirm(102.21)
        with patch("time.monotonic",return_value=102.21):self.assertEqual(self.read.sample(self.link)[0],(1.,0.,1.,0.))

    def test_lost_monitor_old_pose_disagreement_and_old_writer_fail_closed(self):
        self.seed();self.confirm();self.pose()
        with patch("time.monotonic",return_value=102.),self.assertRaises(ArenaBlocked):self.read.sample(self.link)
        for tic,xy,writer in ((100.,(0.,0.),ID),(101.,(1.,0.),ID),(101.,(0.,0.),(ID[0],"other"))):
            self.pose(xy,tic);self.link.wire_profile.arena_identity=writer
            with patch("time.monotonic",return_value=101.01),self.assertRaises(ArenaBlocked): self.read.sample(self.link)
        self.link.wire_profile=NS()
        with self.assertRaisesRegex(ArenaBlocked,"PC2"):self.read.sample(self.link)

    def test_source_clock_regression_and_unobserved_displacement(self):
        self.seed();old=self.mon.epoch
        self.mon.observe(ID,ORIGIN,True,101.1,source_stamp=100000)
        self.mon.observe(ID,ORIGIN,True,101.2,source_stamp=90000)
        self.assertNotEqual(old,self.mon.epoch)
        new=("12345678-abcd-4444-9999-012345678902","new")
        self.seed(ident=new);old=self.mon.epoch
        self.mon.observe(new,(.8,0.,1.,0.),True,110.)
        self.assertNotEqual(old,self.mon.epoch)

    def test_pc2_publishes_the_limited_stick_not_the_requested_stick(self):
        l=RobotLink.__new__(RobotLink);l.source="fixture";l.preset_until=0.
        l.mc=(101.,NS(motion_status=NS(player_state=NS(value=0))))
        l.Velocity=lambda:NS(header=NS())
        l.node=Mock();l.pub=Mock();l.arena=Mock()
        l.arena.sample.return_value=(ORIGIN,(1.74,0.,1.,0.),.06,0.,.01,(.05,0.))
        v,w=l.velocity(.8,.4);msg=l.pub.publish.call_args.args[0]
        self.assertEqual((msg.forward_velocity,msg.lateral_velocity,msg.angular_velocity),(v,0.,w))
        self.assertTrue(.18<=v<.8);self.assertAlmostEqual(w,v/2)
        l.arena.sample.return_value=(ORIGIN,(2.12,3.32,-.6,-.8),.4,0.,.02,(-.24,-.32))
        self.assertEqual(l.velocity(.4,0.),(.4,0.))
        with self.assertRaises(ArenaBoundary):l.velocity(-.8,0.)
        self.assertEqual(l.pub.publish.call_count,2)
        self.assertEqual(l.velocity(0.,0.),(0.,0.))

    def test_manual_panel_without_center_keeps_live_motion_and_identity_checks(self):
        self.seed(); self.pose()
        l=RobotLink.__new__(RobotLink)
        l.profile_ok=True; l.wire_profile=self.link.wire_profile; l.odom=self.link.odom
        l.source="fixture"; l.arena=self.read; l.preset_until=0.
        l.Preset=NS(Request=lambda:NS(header=NS(),input_source=NS(),motion=NS(),area=NS()))
        l.node=Mock(); l.pre=Mock()
        with patch("time.monotonic",return_value=101.01):
            with self.assertRaises(ArenaBlocked): l.preset(WAVE)
            l.manual_open_action=True
            for row in PRESETS.values():
                l.preset(row)
            self.assertIsNone(self.read.sample(l)[0])
            l.autonomous=True
            with self.assertRaises(ArenaBlocked): l.preset(WAVE)
            l.autonomous=False
            l.odom=(101.,.3,0.,Q,(0.,0.),0.)
            with self.assertRaises(ArenaBlocked): l.preset(WAVE)
            l.odom=self.link.odom
            self.confirm()
            self.assertEqual(self.read.sample(l)[0],ORIGIN)
            self.mon.unavailable()
            with self.assertRaises(ArenaBlocked): l.preset(WAVE)
        self.assertEqual(l.pre.call_async.call_count,len(PRESETS))

    def test_final_sdk_boundary_neutral_and_cancel_always_pass(self):
        self.seed();self.confirm()
        l=RobotLink.__new__(RobotLink);l.source="fixture";l.arena=self.read
        l.profile_ok=True;l.wire_profile=self.link.wire_profile;l.preset_until=0.
        l.Velocity=lambda:NS(header=NS())
        l.Preset=NS(Request=lambda:NS(header=NS(),input_source=NS(),motion=NS(),area=NS()))
        l.mc=(101.,NS(motion_status=NS(player_state=NS(value=0))))
        l.node=Mock();l.pub=Mock();l.pre=Mock()
        for tic,x in ((101.,0.),(101.1,.05),(101.2,.1),(101.3,.15)):
            l.odom=(tic,0.,0.,Q,(x,0.),0.);self.mon.observe(ID,(x,0.,1.,0.),False,tic)
            with patch("time.monotonic",return_value=tic+.01):l.velocity(.1,0.)
        with patch("time.monotonic",return_value=101.31): self.assertGreater(self.read.sample(l)[2],.45)
        self.assertEqual(l.pub.publish.call_count,4)
        self.mon.unavailable()
        with self.assertRaises(ArenaBlocked):l.velocity(.1,0.)
        with self.assertRaises(ArenaBlocked):l.preset(WAVE)
        l.velocity(0.,0.);l.preset(WAVE,cancel=True)
        self.assertEqual(l.pub.publish.call_count,5)
        self.assertEqual(l.pre.call_async.call_count,1)
        self.assertTrue(l.pre.call_async.call_args.args[0].interrupt)
        l.Op=NS(INPUTACTION_ADD=1,INPUTACTION_ENABLE=2,INPUTACTION_DELETE=3)
        l.Register=NS(Request=lambda:NS(request=NS(header=NS()),input_source=NS(),action=NS()))
        l.reg=Mock()
        with self.assertRaises(ArenaBlocked):l.registration(1)
        with self.assertRaises(ArenaBlocked):l.registration(2)
        l.registration(3);self.assertEqual(l.reg.call_async.call_count,1)
