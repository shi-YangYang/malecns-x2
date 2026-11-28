"""Physical handoff regressions; no ROS node, service, or robot connection."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from malecns_lab.exhibit.handoff import PhysicalFeedback
from malecns_lab.exhibit.session_history import exit_receipt, reaped_source, source_name


SID = "2d02469dd0e84e41932f0f4af3d6e8aa"
OLD, NEW = source_name(SID), "node.malecns_000000000001"


class ExitEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.runs = Path(tmp.name).resolve()
        self.root = self.runs/"interactive-one"/("robot-"+SID)
        self.root.mkdir(parents=True, mode=0o700)
        self.reg = dict(session_id=SID, run_id=self.root.name, mode="interactive", target="real", simulation_only=False)
        self.write("bridge_registration.json", self.reg)
        boot=patch("malecns_lab.exhibit.session_history._boot",return_value="test-boot")
        boot.start(); self.addCleanup(boot.stop)

    def write(self,n,data):
        (self.root/n).write_text(json.dumps(data))

    def test_reap_is_exact_local_recent_and_unambiguous(self):
        self.write("worker-exit.json", exit_receipt(SID,0))
        self.assertTrue(reaped_source(self.runs,OLD))
        self.write("bridge_registration.json",{**self.reg,"transport":"pc2-client"})
        self.assertFalse(reaped_source(self.runs,OLD))  # 9000p proxy exit is not an SDK exit.
        self.write("bridge_registration.json",self.reg)
        for other in ("rc","app_proxy","node.malecns_deadbeef0000",OLD+"0"):
            self.assertFalse(reaped_source(self.runs,other))
        duplicate=self.runs/"interactive-two"/("robot-"+SID[:12]+"f"*20);duplicate.mkdir(parents=True)
        self.assertFalse(reaped_source(self.runs,OLD));duplicate.rmdir()
        for key,value in (("boot","other"),("session","a"*32),("returncode",None),("mono",time.monotonic()+60)):
            receipt=exit_receipt(SID,0);receipt[key]=value;self.write("worker-exit.json",receipt)
            self.assertFalse(reaped_source(self.runs,OLD),key)
        self.write("worker-exit.json",exit_receipt(SID,0));self.write("bridge_registration.json",{**self.reg,"target":"dev"})
        self.assertFalse(reaped_source(self.runs,OLD))

    def test_legacy_requires_same_supervisor_to_reap_and_replace_sender(self):
        (self.root/"shutdown").touch();(self.root/"heartbeat").touch()
        self.assertFalse(reaped_source(self.runs,OLD))
        p=self.root.parent/"events.jsonl"
        def event(s,stage,app="app"):
            return dict(kind="system",instance=app,mono=time.monotonic(),wall=time.time(),data=dict(session=s,target_status=stage))
        a=event(SID,"starting");b=event(SID,"error");c=event("b"*32,"starting")
        for events,expected in [([a,b],False),([a,c],False),([a,b,{**c,"instance":"other"}],False),
                                ([a,b,{**c,"wall":c["wall"]-600}],False),([a,b,c],True)]:
            p.write_text("\n".join(json.dumps(e) for e in events))
            self.assertEqual(reaped_source(self.runs,OLD),expected)
        self.write("worker-exit.json",{"bad":True});self.assertFalse(reaped_source(self.runs,OLD))
        (self.root/"worker-exit.json").unlink();(self.root/"worker-exit.json").symlink_to(self.root/"missing")
        self.assertFalse(reaped_source(self.runs,OLD))


class PhysicalReconnect(unittest.TestCase):
    def setUp(self):
        self.now=100.;timer=patch("time.monotonic",lambda:self.now);timer.start();self.addCleanup(timer.stop)
        self.new()

    def new(self):
        self.f=PhysicalFeedback(NEW,retired_proof=lambda n:n==OLD,wire_profile=NS(matches=lambda _:True))
        self.f.unique=self.f.profile_ok=True

    def velocity(self,src,v=0.):
        return NS(source=src,header=self.h,forward_velocity=v,lateral_velocity=0.,angular_velocity=0.)

    def frame(self,src=OLD,*,fsm=4,mode="STAND_DEFAULT",status=100,v=0.,stick=0.,names=("soc0_rc",),priority=40,timeout=1000):
        self.now+=.08;ns=round(self.now*1e9)
        self.h=NS(stamp=NS(sec=ns//10**9,nanosec=ns%10**9),frame_id="leg_odom")
        self.f._mc(NS(header=self.h,body_status=NS(value=1),action_info=NS(action_desc=mode,status=NS(value=status)),
                      input_source=NS(name=src,priority=priority,timeout=timeout),fsm_state=NS(current_state=fsm),
                      motion_status=NS(player_state=NS(value=0))))
        self.f._odom(NS(header=self.h,child_frame_id="lidar_imu_chest_front",pose=NS(pose=NS(orientation=NS(x=0.,y=0.,z=0.,w=1.),position=NS(x=0.,y=0.))),
                        twist=NS(twist=NS(linear=NS(x=v,y=0.),angular=NS(z=0.)))))
        self.f.velocity_sample(self.velocity("rc",stick))
        n=NS(count_publishers=lambda _:1,get_publishers_info_by_topic=lambda _:[NS(node_name=x) for x in names])
        self.f.sample_graph(n)

    def steady(self,**opts):
        for _ in range(23):self.frame(**opts)

    def test_retired_is_standby_only_until_a_fresh_own_ack(self):
        self.frame();self.assertIsNotNone(self.f.ready_reason(idle=True))
        self.steady();self.assertIsNone(self.f.ready_reason(idle=True))
        self.assertFalse(self.f.owns());self.assertFalse(self.f.can_brake())
        for gate in ("drive","preset"):self.assertIsNotNone(self.f.ready_reason(gate=gate))
        epoch=self.f.rc.epoch;self.frame(src=NEW);self.assertTrue(self.f.owns());self.assertEqual(self.f.rc.epoch,epoch)
        self.frame(src="rc",priority=80);self.assertGreater(self.f.rc.epoch,epoch)
        self.steady();self.assertIsNotNone(self.f.ready_reason(idle=True));self.assertFalse(self.f.can_brake())

    def test_foreign_sources_graph_traffic_rc_and_protection_stay_blocked(self):
        for opts in (dict(src="app_proxy"),dict(src="node.malecns_deadbeef0000"),dict(priority=80),
                     dict(timeout=20),dict(names=()),dict(names=("malecns_x2_"+SID[:12],)),
                     dict(v=.1),dict(stick=.1),dict(fsm=6),dict(fsm=2),dict(fsm=0),dict(fsm=3),dict(status=200)):
            self.new();self.steady(**opts);self.assertIsNotNone(self.f.ready_reason(idle=True),opts)
        self.new();self.steady();self.f.velocity_sample(self.velocity(OLD))
        self.steady();self.assertIsNotNone(self.f.ready_reason(idle=True))
        self.new();self.steady();self.f.velocity_sample(self.velocity("app_proxy",.1))
        self.steady();self.assertIsNotNone(self.f.ready_reason(idle=True))

    def test_graph_gap_and_safe_state_cannot_revive_a_grip(self):
        self.steady();self.now+=1.;self.frame();self.assertIsNotNone(self.f.ready_reason(idle=True))
        self.steady();self.frame(src=NEW);epoch=self.f.rc.epoch
        self.frame(src=NEW,fsm=6);self.assertIn("SAFE",self.f.ready_reason(gate="drive"))
        self.assertEqual(self.f.rejection_frame()["fsm"],6);self.assertFalse(self.f.can_brake())
        self.assertGreater(self.f.rc.epoch,epoch);self.frame(src=NEW)
        self.assertIsNotNone(self.f.ready_reason(idle=True))


if __name__=="__main__":unittest.main()
