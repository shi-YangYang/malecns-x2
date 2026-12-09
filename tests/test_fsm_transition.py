"""Recorded SOC0 frames; all other inputs are test doubles, never a live publisher."""
import json
import math
from pathlib import Path
import tempfile
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from malecns_lab.exhibit.handoff import PhysicalFeedback, heading_delta
from malecns_lab.exhibit.mc_profile import MC, ODOM, TYPES, PROFILE, WireProfile
from malecns_lab.exhibit.robot_session import HandsetTakeover, RobotSession, chest_forward_xy

FRAMES=json.loads((Path(__file__).parent/"fixtures/x2_stand_walk.json").read_text())["frames"]


class ReplayLink(PhysicalFeedback):
    def __init__(self, frames):
        super().__init__("exhibit")
        self.unique=self.profile_ok=True
        self.rows=iter(frames);self.ms=-2000;self.writes=[]
        self.xy=self.angle=0.;self.body_sign=1.

    def clock(self): return 100+self.ms/1000.
    def reason(self,**kw): return self.ready_reason(**kw)
    def velocity(self,f,w): self.writes.append((self.ms,f,w))
    def frame(self,r):
        self.ms,fsm,mode,status,body,player,source=r
        ns=round(self.clock()*1e9);h=NS(stamp=NS(sec=ns//10**9,nanosec=ns%10**9),frame_id="leg_odom")
        self._mc(NS(header=h,body_status=NS(value=body),fsm_state=NS(current_state=fsm),
                    action_info=NS(action_desc=mode,status=NS(value=status)),motion_status=NS(player_state=NS(value=player)),
                    speed_status=NS(speed_mode=NS(value=1),angular_bounds=NS(min_value=-1.,max_value=1.),
                                    forward_bounds=NS(min_value=-1.,max_value=.8)),
                    input_source=NS(name=source,priority=80 if source=="rc" else 40,timeout=1000)))
        self.velocity_sample(NS(header=h,source="rc",forward_velocity=0.,lateral_velocity=0.,angular_velocity=0.))
        if mode=="LOCOMOTION_DEFAULT" and status==100 and self.writes:
            _,v,w=self.writes[-1]
            self.xy+=.1*v*self.body_sign
            self.angle+=.1*w*self.body_sign
        else: v=0.
        # q_yaw * q_mount: chest sensor -Z is body forward, including after turning.
        sn=math.sin(self.angle/2)/math.sqrt(2); cs=math.cos(self.angle/2)/math.sqrt(2)
        self._odom(NS(header=h,child_frame_id="lidar_imu_chest_front",
                      pose=NS(pose=NS(orientation=NS(x=sn,y=-cs,z=sn,w=cs),
                                      position=NS(x=self.xy,y=0.))),
                      twist=NS(twist=NS(linear=NS(x=v,y=0.),angular=NS(z=0.)))))
    def spin(self): self.frame(next(self.rows))


class RecordedDrive(unittest.TestCase):
    def prepare(self,*,release=381,transform=lambda r:r,frames=FRAMES):
        link=ReplayLink([transform(r.copy()) for r in frames if r[0]>=0])
        p=patch("time.monotonic",link.clock);p.start();self.addCleanup(p.stop)
        for row in FRAMES:
            if row[0]<0: link.frame(row)
        link.ms=0;td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        root=Path(td.name)
        (root/"bridge_registration.json").write_text(json.dumps({"environment":"production"}))
        s=RobotSession(root,"sid",link,clock=link.clock)
        s.case=root/"request";s.case.mkdir();s.epoch=link.rc.epoch
        s.press_generation=link.rc.handset_generation
        s.end=lambda: "release" if link.ms>=release else None
        return link,s

    def test_renew_during_confirmed_entry_not_switching_then_release_without_settle(self):
        l,s=self.prepare();result=s.drive("forward",{"created_mono":l.clock()})
        self.assertEqual((result["phase"],result["stopped"]),("released",False))
        self.assertEqual(l.writes,[(0,.2,0.),(180,.2,0.),(280,.2,0.),(381,0.,0.)])
        self.assertEqual(l.ms,381)  # release receipt does not wait for the 2080 ms standing frame

    def test_area_contact_ends_a_live_grip_with_only_its_own_neutral_and_no_stop_claim(self):
        from malecns_lab.exhibit.arena import check_motion
        l,s=self.prepare(release=9999)
        send=l.velocity
        def guarded(f,w):
            if f or w:
                tic,v,_,_,xy,_=l.odom
                f,w=check_motion((0.,0.,1.,0.),(xy[0]+1.89,xy[1],1.,0.),v,0.,l.clock()-tic,forward=f,turn=w)
            send(f,w)
            return f,w
        l.velocity=guarded
        out=s.drive("forward",{"created_mono":l.clock()})
        self.assertEqual((out["phase"],out["end"],out["stopped"]),("cancelled","arena_boundary",False))
        self.assertTrue(any(f for _,f,_ in l.writes));self.assertEqual(l.writes[-1][1:],(0.,0.))
        self.assertFalse(s.walk_ticket)

    def test_release_during_first_200_cannot_resume(self):
        l,s=self.prepare(release=80);result=s.drive("forward",{"created_mono":l.clock()})
        self.assertEqual((result["phase"],result["stopped"]),("released",False))
        self.assertEqual(l.writes,[(0,.2,0.),(80,0.,0.)])

    def test_entry_is_bounded_without_retries(self):
        def stuck(r):r[1:4]=[4,"STAND_DEFAULT",200];return r
        l,s=self.prepare(release=9999,transform=stuck)
        with self.assertRaisesRegex(RuntimeError,"起步时限"):s.drive("forward",{"created_mono":l.clock()})
        self.assertEqual([v for _,v,_ in l.writes],[.2,0.]);self.assertLess(l.ms,900)

    def test_new_press_during_walk_to_stand_keeps_only_the_new_entry_stick(self):
        # Recorded entry/return states, then an extended transition of the duration
        # seen on site. Do not infer that the physical firmware itself interrupts its animation.
        for key in ('forward','backward','left','right'):
            with self.subTest(key=key):
                l,s=self.prepare()
                self.assertEqual(s.drive(key,{'created_mono':l.clock()})['phase'],'released')
                boundary=len(l.writes); l.spin()  # old grip is up at 381 ms; native return at 480
                self.assertEqual(len(l.writes),boundary)
                rows=[[t,5,'LOCOMOTION_DEFAULT',200,1,0,'exhibit'] for t in range(580,3381,100)]
                rows += [[3480,4,'STAND_DEFAULT',100,1,0,'exhibit'],
                         [3580,4,'LOCOMOTION_DEFAULT',100,1,0,'exhibit']]
                rows += [[t,5,'LOCOMOTION_DEFAULT',100,1,0,'exhibit'] for t in range(3680,4081,100)]
                l.rows=iter(rows);s.gate='panel_input'
                s.end=lambda:'release' if l.ms>=3980 else None
                result=s.drive(key,{'created_mono':l.clock()})
                new=l.writes[boundary:];entry=new[0][1:]
                self.assertTrue(any(entry))
                self.assertTrue(all((f,w)==entry for t,f,w in new if t<3680))
                self.assertTrue(any(1000<t<3300 for t,f,w in new if f or w))
                self.assertEqual((result['end'],new[-1]),('release',(3980,0.,0.)))
                self.doCleanups()

    def test_manual_turn_before_stand_uses_only_the_new_yaw_for_any_previous_key(self):
        for previous in ("forward","backward","left","right","backward_left"):
            for turn,sign in (("left",1),("right",-1)):
                with self.subTest(previous=previous,turn=turn):
                    link,session=self.prepare()
                    session.drive(previous,{"created_mono":link.clock(),"panel_hold":True})
                    i=len(link.writes); link.spin()
                    self.assertEqual(link.writes[-1][1:],(0.,0.))
                    # Use the recorded return frames, and release before any STAND frame.
                    session.gate="panel_input";session.end=lambda:"release" if link.ms>=1780 else None
                    out=session.drive(turn,{"created_mono":link.clock(),"panel_hold":True})
                    samples=link.writes[i:]; rates=[sign*w for _,v,w in samples[:-1]]
                    self.assertTrue(all(v==0 for _,v,_ in samples))
                    self.assertEqual(rates[0],.25)
                    self.assertEqual(set(rates[1:]),{.8})
                    self.assertEqual((samples[-1],out["phase"],out["measured"]),((1780,0.,0.),"released",False))
                    self.doCleanups()

    def test_only_the_current_manual_press_uses_native_speed_and_handset_still_preempts(self):
        for first_panel,next_panel,takeover in ((False,True,False),(True,False,False),(True,True,True)):
            with self.subTest(first=first_panel,next=next_panel,takeover=takeover):
                l,s=self.prepare()
                s.drive("forward",{"created_mono":l.clock(),"panel_hold":first_panel}); i=len(l.writes); l.spin()
                s.gate="panel_input";s.end=lambda:"release" if l.ms>=1580 else None
                rows=[r.copy() for r in FRAMES if r[0]>480]
                if takeover:
                    for r in rows:
                        if r[0]>=1080:r[6]="rc"
                l.rows=iter(rows)
                if takeover:
                    with self.assertRaises(HandsetTakeover):s.drive("right",{"created_mono":l.clock(),"panel_hold":next_panel})
                    self.assertFalse(any(t>=1080 for t,v,w in l.writes[i:]))
                else:
                    s.drive("right",{"created_mono":l.clock(),"panel_hold":next_panel})
                    self.assertAlmostEqual(max(abs(w) for _,_,w in l.writes[i:]),.8 if next_panel else .25)
                self.doCleanups()

    def test_panel_press_follows_native_entry_return_and_eventual_gait_without_stand(self):
        rows=json.loads((Path(__file__).parent/"fixtures/x2_short_entries.json").read_text())["cases"]["forward"]["mc"]
        # The first transition is recorded. Extend it past the previous timeout,
        # briefly run, return once more, then resume, without a new button press.
        rows=rows+[[t,5,"LOCOMOTION_DEFAULT",200 if t<1580 or t==1880 else 100,1,0,"exhibit"]
                   for t in range(980,2281,100)]
        for key,sgn in (("forward",1),("backward",-1)):
            with self.subTest(key=key):
                link,session=self.prepare(frames=rows,release=2280)
                out=session.drive(key,{"created_mono":link.clock(),"panel_hold":True})
                self.assertEqual((out["phase"],out["end"],out["measured"]),("released","release",True))
                rates={t:sgn*v for t,v,_ in link.writes}
                self.assertEqual([rates[t] for t in (1780,1880,2180)],[.8]*3)
                self.assertEqual(link.writes[-1],(2280,0.,0.))
                self.doCleanups()

    def test_new_grip_release_or_handset_during_return_cannot_run_later(self):
        for takeover in (False,True):
            with self.subTest(takeover=takeover):
                l,s=self.prepare();s.drive('left',{'created_mono':l.clock()});l.spin()
                s.gate='panel_input'
                l.rows=iter([[t,5,'LOCOMOTION_DEFAULT',200,1,0,
                              'rc' if takeover and t>=780 else 'exhibit'] for t in range(580,981,100)])
                s.end=lambda:'release' if l.ms>=780 and not takeover else None
                if takeover:
                    with self.assertRaises(HandsetTakeover):s.drive('left',{'created_mono':l.clock()})
                else:
                    self.assertEqual(s.drive('left',{'created_mono':l.clock()})['phase'],'released')
                self.assertFalse(any(t>=780 and (f or w) for t,f,w in l.writes))
                if not takeover:self.assertEqual(l.writes[-1],(780,0.,0.))
                self.doCleanups()

    def test_unexpected_and_protected_frames_are_not_transitions(self):
        for i,value,expected in ((1,6,"SAFE"),(1,3,"FSM"),(2,"DAMPING_DEFAULT","模式"),
                                 (3,300,"状态"),(4,0,"姿态"),(5,2,"当前动作"),(6,"app_proxy","不会重新启动")):
            def change(r):r[i]=value;return r
            with self.subTest(field=i,value=value):
                l,s=self.prepare(transform=change)
                with self.assertRaisesRegex(RuntimeError,expected):s.drive("forward",{"created_mono":l.clock()})
                self.assertEqual(sum(v!=0. for _,v,_ in l.writes),1)
                if i==6 or i==1:self.assertEqual(len(l.writes),1)
                self.doCleanups()

    def test_passive_gate_never_qualifies_a_new_press_or_preset(self):
        l,s=self.prepare();l.spin()
        self.assertIsNone(l.ready_reason(gate="drive_start"))
        for gate in ("standby","drive","preset"):self.assertIsNotNone(l.ready_reason(gate=gate))
        self.assertIsNotNone(l.ready_reason(gate="drive_start",idle=True))
        # A return transition during a still-held *established* walk is not a new start.
        l,s=self.prepare(release=9999)
        with self.assertRaisesRegex(RuntimeError,"200"):s.drive("forward",{"created_mono":l.clock()})
        self.assertFalse(any(v and ms>=480 for ms,v,w in l.writes))


    def test_three_frozen_failed_entries_get_a_renewal_before_native_autostand_but_never_rearm(self):
        cases=json.loads((Path(__file__).parent/"fixtures/x2_short_entries.json").read_text())["cases"]
        for key,row in cases.items():
            with self.subTest(key=key):
                self.assertEqual(row["wire_nonzero"],1)
                l,s=self.prepare(frames=row["mc"],release=9999)
                with self.assertRaisesRegex(RuntimeError,"已退出起步"):s.drive(key,{"created_mono":l.clock()})
                writes=[ms for ms,v,w in l.writes if v or w]
                running=[r[0] for r in row["mc"] if r[1:4]==[4,"LOCOMOTION_DEFAULT",100]]
                self.assertEqual(writes,[0,*running])
                self.assertLess(writes[1],row["native_return_ms"])
                self.assertEqual(json.loads((s.case/"guard-rejection.json").read_text())["frame"]["status"],200)
                self.doCleanups()

    def test_partial_entry_cannot_extend_the_deadline_and_release_or_takeover_cannot_rearm(self):
        def lag(r):r[1:4]=[4,"LOCOMOTION_DEFAULT",100];return r
        l,s=self.prepare(transform=lag,release=9999)
        with self.assertRaisesRegex(RuntimeError,"起步时限"):s.drive("backward",{"created_mono":l.clock()})
        self.assertTrue(all(ms<700 for ms,v,w in l.writes if v or w))
        self.doCleanups()
        l,s=self.prepare(release=280)
        s.drive("left",{"created_mono":l.clock()})
        self.assertEqual(l.writes,[(0,0.,.25),(180,0.,.25),(280,0.,0.)]);self.doCleanups()
        def takeover(r):
            if r[0]>=280:r[6]="rc"
            return r
        l,s=self.prepare(release=9999,transform=takeover)
        with self.assertRaises(HandsetTakeover):s.drive("left",{"created_mono":l.clock()})
        self.assertEqual(l.writes,[(0,0.,.25),(180,0.,.25)])  # no zero over the handset

    def test_four_sustained_holds_require_displacement_and_stop_at_release(self):
        # Synthetic healthy continuation after a real entry; not an on-robot test.
        def hold(r):
            t=r[0]
            if 280<=t<1280:r[1:4]=[5,"LOCOMOTION_DEFAULT",100]
            elif 1280<=t<1580:r[1:4]=[5,"LOCOMOTION_DEFAULT",200]
            elif t>=1580:r[1:4]=[4,"STAND_DEFAULT",100]
            return r
        for key,body_sign,expected in (("forward",1,"completed"),("backward",1,"completed"),
                ("left",1,"completed"),("right",1,"completed"),("left",-1,"stopped"),("right",0,"stopped"),
                ("forward",0,"stopped")):
            with self.subTest(key=key,body_sign=body_sign):
                l,s=self.prepare(release=1180,transform=hold);l.body_sign=body_sign
                out=s.drive(key,{"created_mono":l.clock()})
                self.assertEqual((out["phase"],out["measured"]),("released",expected=="completed"))
                writes=[ms for ms,v,w in l.writes if v or w]
                self.assertGreaterEqual(len(writes),9);self.assertLess(max(writes),1180)
                self.assertEqual(l.writes[-1][1:],(0.,0.));self.doCleanups()

    def test_four_full_stick_targets_and_no_rearm_on_stall_or_reverse_travel(self):
        # Fake body and leases; actual output can only be appended to ReplayLink.writes.
        rows=[[t,4 if t<300 else 5,"LOCOMOTION_DEFAULT",100,1,0,"exhibit"] for t in range(100,4100,100)]
        rows.extend([[4100,5,"LOCOMOTION_DEFAULT",200,1,0,"exhibit"]])
        rows.extend([[t,4,"STAND_DEFAULT",100,1,0,"exhibit"] for t in range(4200,5400,100)])
        for key,sign,entry,cap in (("left",1,.25,1.),("right",-1,.25,1.),
                                   ("forward",1,.20,.80),("backward",-1,.20,1.)):
            for body in (1,0,-1):
                with self.subTest(key=key,body=body):
                    l,s=self.prepare(frames=rows,release=3700);l.body_sign=body
                    result=s.drive(key,{"created_mono":l.clock()})
                    turn=key in ("left","right")
                    moves=[(t,(w if turn else v)*sign) for t,v,w in l.writes if v or w]
                    self.assertTrue(all((v if turn else w)==0 for t,v,w in l.writes))
                    self.assertTrue(all(w==entry for t,w in moves if t<=300))
                    self.assertAlmostEqual(max(w for _,w in moves),cap if body==1 else (.60 if turn else entry))
                    if body==1:
                        for ms,expected in ((800,(entry+cap)/2),(1300,cap),(1400,cap)):
                            self.assertAlmostEqual(dict(moves)[ms],expected)
                    for (t,old),(at,w) in zip(moves,moves[1:]):
                        self.assertGreaterEqual(w,old);self.assertLessEqual(w-old,(cap-entry)*(at-t)/1000+1e-10)
                    self.assertEqual(l.writes[-1][1:],(0.,0.))
                    if body==1:
                        self.assertEqual((result["end"],result["phase"]),("release","released"))
                    else:
                        end="turn_stalled" if turn else "linear_stalled"
                        self.assertEqual((result["end"],result["phase"]),(end,"stopped"))
                        self.assertLess(moves[-1][0],2400)
                        self.assertEqual(json.loads((s.case/"feedback.json").read_text())["drive_end"],end)
                    self.doCleanups()

    def test_commissioned_chest_forward_matches_recorded_forward_and_rejects_vertical_guess(self):
        # Archived commanded forward, leg_odom at t=0 and +1.25s, first torso heading about -11°.
        axis=chest_forward_xy((-.07187772,-.69123719,-.05681678,.71679606))
        self.assertAlmostEqual(math.degrees(math.atan2(axis[1],axis[0])),-10.47,delta=.1)
        self.assertGreater(.147*axis[0]+.022*axis[1],.13)
        with self.assertRaises(ValueError): chest_forward_xy((0.,0.,0.,1.))

    def test_tilted_sensor_does_not_turn_a_step_into_a_large_heading_error(self):
        rows=json.loads((Path(__file__).parent/"fixtures/x2_short_entries.json").read_text())["cases"].values()
        for r in rows:
            self.assertEqual(r["max_reported_wz"],0)
            angle=heading_delta(r["attitude0"],r["attitude800"])
            torso=heading_delta(r["torso0"],r["torso800"])
            self.assertLess(abs(angle-torso),math.radians(5))
            self.assertLess(abs(angle),math.radians(8))
            self.assertAlmostEqual(heading_delta(r["attitude0"],[-v for v in r["attitude800"]]),angle)
        with self.assertRaises(ValueError):heading_delta((0.,0.,0.,1.),(1.,0.,0.,0.))


class ProfileIdentity(unittest.TestCase):
    def test_publisher_change_or_missing_profile_cannot_use_number_four(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve(); f=root/".x2-mc-wire.json"
            def ep(idx):
                return dict(name="mc_ros2_node10",ns="/",type=TYPES[idx],gid="01"*12+("02" if idx==0 else "03")*12)
            raw=dict(profile=PROFILE,mc=ep(0),odom=ep(1))
            self.assertIsNone(WireProfile.read(root))
            f.write_text(json.dumps(raw));f.chmod(0o600)
            w=WireProfile.read(root); self.assertIsNotNone(w)
            def info(e):return NS(node_name=e["name"],node_namespace=e["ns"],topic_type=e["type"],endpoint_gid=bytes.fromhex(e["gid"]))
            eps={MC:[info(ep(0))],ODOM:[info(ep(1))]}
            node=NS(get_publishers_info_by_topic=lambda t:eps[t],count_publishers=lambda t:len(eps[t]))
            fb=PhysicalFeedback(wire_profile=w);fb.sample_graph(node);self.assertTrue(fb.profile_ok)
            epoch=fb.rc.epoch;eps[MC][0].endpoint_gid=bytes(24);fb.sample_graph(node)
            self.assertFalse(fb.profile_ok);self.assertGreater(fb.rc.epoch,epoch)
            self.assertIn("未匹配",fb.ready_reason(idle=True));self.assertFalse(fb.can_brake())
            f.write_text(json.dumps({**raw,"profile":"unknown"}));self.assertIsNone(WireProfile.read(root))
            f.write_text(json.dumps(raw));f.chmod(0o666);self.assertIsNone(WireProfile.read(root))
