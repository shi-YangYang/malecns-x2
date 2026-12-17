"""Mac-only lab harness: real TLS service / RobotSession, simulated sensors, recording SDK.

No ROS imports or hardware backend. The production entry point has no mock switch.
"""
from concurrent.futures import Future
import json
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
from types import SimpleNamespace as NS

# Give the board and its SDK a different boot epoch from the actual 9000p proxy.
offset=int(os.getenv("PC2_FIXTURE_CLOCK_OFFSET","0"))
if offset:
    mono,nanos=time.monotonic,time.monotonic_ns
    time.monotonic=lambda:mono()+offset
    time.monotonic_ns=lambda:nanos()+offset*10**9

REPO=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(REPO/"src"),str(REPO)]
from scripts.pc2_service import listen
from malecns_lab.exhibit.handoff import PhysicalFeedback
from malecns_lab.exhibit.live import atomic
from malecns_lab.exhibit.pc2_wire import site, tls, tx_lock
from malecns_lab.exhibit.robot_session import registration, RobotSession


class RecordingDances:
    """Only the radio fixture exposes this pretend player."""
    def __init__(self, sdk):
        self.sdk = sdk

    def ready(self):
        return True

    def poll(self, now):
        return ["dance_charleston"]

    def query(self):
        f=Future()
        f.set_result(NS(response=NS(header=NS(code=0),state=NS(value=1)),
                        motion=[NS(tag="M_CHARLESTON_DANCE",type=NS(value=2))]))
        return f

    def play(self, key):
        self.sdk.record("dance",key=key,manual_open_action=self.sdk.manual_open_action)
        self.sdk.row={"area":0,"motion":"M_CHARLESTON_DANCE","type":2}
        self.sdk.play_until=time.monotonic()+.45
        f=Future()
        f.set_result(NS(response=NS(header=NS(code=0),status=NS(value=1))))
        return f


class RecordingSDK(PhysicalFeedback):
    Op=NS(INPUTACTION_ADD=1001,INPUTACTION_ENABLE=2001)

    def __init__(self,root):
        super().__init__("test_exhibit")
        self.unique=self.profile_ok=True
        self.registered=False;self.v=self.w=self.x=self.yaw=0.
        self.owner="";self.manual=False;self.root=root;self.last=time.monotonic()
        self.row=None;self.play_until=self.gait_until=0.
        self.dance_player=RecordingDances(self)
        self.preset_until=0.  # This fixture boots an idle player, with no earlier preset.
        self.record("boot")

    def record(self,kind,**data):
        with (self.root/"sdk-events.jsonl").open("a") as f:
            print(json.dumps(dict(t=time.monotonic(),kind=kind,**data)),file=f,flush=True)

    def reason(self,**kw): return self.ready_reason(**kw)

    def registration(self,op):
        self.record("register",op=op)
        f=Future();f.set_result(NS(response=NS(header=NS(code=0))));return f

    def velocity(self,forward,turn):
        # In this scenario the original controller stays in gait after neutral.
        if (self.v or self.w) and not (forward or turn) and (self.root/"test-gait-cooldown").exists():
            self.gait_until=time.monotonic()+2.8
        self.record("velocity",v=forward,w=turn,gait=self.mc[1].action_info.action_desc if self.mc else None)
        self.v,self.w=forward,turn
        if forward or turn: self.owner=self.source

    def preset(self,row,cancel=False):
        self.record("preset",motion=row["motion"],area=row["area"],cancel=cancel)
        self.row=row;self.play_until=0. if cancel else time.monotonic()+.35
        f=Future();f.set_result(NS(response=NS(header=NS(code=0),state=NS(value=400),task_id=1 if not cancel else 2)));return f

    def joint_values(self,names):
        return [(.22 if self.last<self.play_until else 0.,0.) for _ in names]

    def spin(self):
        time.sleep(.015)
        now=time.monotonic();dt=now-self.last;self.last=now
        manual=(self.root/"test-rc").exists()
        if manual:
            if not self.manual: self.record("rc")
            self.v=self.w=0.;self.owner="rc"
        self.manual=manual
        ns=time.monotonic_ns()
        h=NS(stamp=NS(sec=ns//10**9,nanosec=ns%10**9),frame_id="leg_odom")
        self.velocity_sample(NS(header=h,source="rc",forward_velocity=.1 if manual else 0.,
                                lateral_velocity=0.,angular_velocity=0.))
        walking=bool(self.v or self.w) or now<self.gait_until
        self._mc(NS(header=h,fsm_state=NS(current_state=5 if walking else 4),body_status=NS(value=1),
                    input_source=NS(name=self.owner,priority=80 if self.owner=="rc" else 40,timeout=1000),
                    action_info=NS(status=NS(value=100),action_desc="LOCOMOTION_DEFAULT" if walking else "STAND_DEFAULT"),
                    motion_status=NS(player_state=NS(value=2 if now<self.play_until else 0),
                                     type=NS(value=self.row.get("type",1) if now<self.play_until else 0),
                                     control_area=NS(value=self.row["area"] if self.row else 0),
                                     motion=str(self.row["motion"]) if self.row else ""),
                    speed_status=NS(speed_mode=NS(value=1),angular_bounds=NS(min_value=-1.,max_value=1.),
                                    forward_bounds=NS(min_value=-1.,max_value=.8))))
        self.x+=self.v*dt;self.yaw+=self.w*dt
        s,c=math.sin(self.yaw/2)/math.sqrt(2),math.cos(self.yaw/2)/math.sqrt(2)
        self._odom(NS(header=h,child_frame_id="lidar_imu_chest_front",
                      pose=NS(pose=NS(orientation=NS(x=s,y=-c,z=s,w=c),position=NS(x=self.x,y=0.))),
                      twist=NS(twist=NS(linear=NS(x=self.v,y=0.),angular=NS(z=self.w)))))


if __name__=="__main__":
    arg,path=sys.argv[1:]
    if arg=="serve":
        cfg=site(path);ctx=tls(cfg,server=True)
        def launch(root,log):
            return subprocess.Popen([sys.executable,__file__,"sdk",str(root)],stdout=log,stderr=log)
        def end(*_): raise SystemExit(0)
        signal.signal(signal.SIGTERM,end)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0));listener.listen(1)
            atomic(cfg["state_dir"]/"listening.json",dict(port=listener.getsockname()[1]))
            listen(listener,cfg,ctx,launch)
    elif arg=="sdk":
        root=Path(path);sid=registration(root)
        RobotSession(root,sid,RecordingSDK(root),tx_fence=lambda:tx_lock(root)).run()
