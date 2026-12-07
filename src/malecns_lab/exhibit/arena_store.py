"""One boot-bound origin on PC2 disk, one short-lived observation in its private tmpfs."""
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import time
from uuid import UUID

from .arena import ArenaBlocked, PlanarVelocity, POSE_AGE, checked_pose, chest_forward_xy
from .boot_identity import private_json
from .arena_calibration import board_path, effective_origin

WAIT = "等待确认开机活动区原点，请将机器人保持在开机标记处"
LOST = "活动区定位未确认，本次未发运动指令"
INVALID = "开机坐标已失效，请由现场人员在中心标记处重新开机"
MONITOR_TTL = .42
STABLE_TIME = .65


def run_directory(state):
    tag = hashlib.sha256(os.fsencode(Path(state).resolve())).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"malecns-arena-{os.getuid()}-{tag}"


def _write(path, data, *, once=False):
    # Caller owns the private directory; only one monitor may publish. Never overwrite an origin.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as out:
        tmp = Path(out.name)
        try:
            json.dump(data,out,allow_nan=False,separators=(",",":"));out.flush()
            if once:
                os.fsync(out.fileno());os.link(tmp,path)
                fd=os.open(path.parent,os.O_RDONLY)
                try: os.fsync(fd)
                finally: os.close(fd)
            else: os.replace(tmp,path)
        finally: tmp.unlink(missing_ok=True)


class ArenaMonitor:
    """Called by the passive boot observer, never by a browser connection or a grip."""
    def __init__(self, root, runtime=None):
        self.directory = Path(root)/"arena-origins"
        self.runtime = Path(runtime) if runtime is not None else run_directory(root)
        for d in (self.directory,self.runtime):
            d.mkdir(mode=0o700,exist_ok=True)
            if d.resolve()!=d or d.stat().st_uid!=os.getuid() or d.stat().st_mode&0o077:
                raise ValueError("活动区记录目录权限不符")
        self.key = self.anchor = self.first = self.previous = self.still = None
        self.fault = self.resume_pose = None
        self.source_stamp = 0
        self.last_sent = -math.inf
        self.planar = PlanarVelocity()

    def unavailable(self):
        (self.runtime/"live.json").unlink(missing_ok=True)
        self.still = None
        self.planar.samples.clear()
        self.last_sent = -math.inf

    def _select(self, ident):
        boot, writer = ident
        if str(UUID(boot))!=boot or not writer: raise ValueError("活动区启动编号无效")
        if self.key == ident: return
        self.unavailable()
        self.key,self.anchor,self.first,self.previous,self.fault = ident,None,None,None,None
        self.resume_pose=None;self.source_stamp=0
        self.file = self.directory/(boot+".json")
        self.checkpoint = self.directory/(boot+".last.json")
        self.invalid = self.directory/(boot+".blocked")
        if self.invalid.exists():
            self.fault=INVALID
            return
        try:
            record=private_json(self.file)
            if record["writer"]!=writer: raise ValueError("writer changed")
            self.anchor=checked_pose(record["origin"])
            try:
                last=private_json(self.checkpoint)
                if last["writer"]!=writer: raise ValueError("writer changed")
                self.resume_pose=checked_pose(last["pose"])
                self.source_stamp=last["stamp"]
                if type(self.source_stamp)!=int or self.source_stamp<0: raise ValueError("invalid stamp")
            except FileNotFoundError:
                self.resume_pose=self.anchor  # No evidence of the last position after an unclean stop.
        except FileNotFoundError:
            self.seed=self.directory/(boot+".start.json")
            try:
                first=private_json(self.seed)
                if first["writer"]!=writer: raise ValueError("writer changed")
                self.first=checked_pose(first["pose"])
            except FileNotFoundError: pass
            except (OSError,ValueError,TypeError,KeyError): self._invalidate()
        except (OSError,ValueError,TypeError,KeyError): self._invalidate()

    @staticmethod
    def _near(before,after):
        return (math.dist(before[:2],after[:2])<=.12 and
                sum(a*b for a,b in zip(before[2:],after[2:]))>=math.cos(math.radians(10)))

    def _invalidate(self):
        self.fault = INVALID
        if not self.invalid.exists(): _write(self.invalid,{"invalid":True},once=True)
        self.unavailable()

    def close(self):
        self.unavailable()
        if self.previous and self.anchor and not self.fault:
            _write(self.checkpoint, dict(writer=self.key[1],pose=self.previous[1],stamp=self.source_stamp))

    def discontinuity(self,ident):
        self._select(ident)
        if not self.fault: self._invalidate()

    def observe(self, ident, early, pose, stationary, now, *, source_stamp=None):
        self._select(ident)
        if self.fault: return
        pose=checked_pose(pose)
        if source_stamp is not None:
            if source_stamp < self.source_stamp: self._invalidate();return
            if source_stamp == self.source_stamp: return
            self.source_stamp=source_stamp
        if self.resume_pose is not None:
            if not self._near(self.resume_pose,pose): self._invalidate();return
            self.resume_pose=None
        if self.previous:
            tic,last=self.previous
            dt=now-tic
            if dt<=0: return
            # A receiving gap is not a new origin. Compare the two observations even
            # across short gaps; an impossible jump/heading change discredits this frame.
            angle=math.acos(max(-1.,min(1.,sum(a*b for a,b in zip(last[2:],pose[2:])))))
            if ((dt>1. and not self._near(last,pose)) or
                    math.dist(last[:2],pose[:2])>.12+2.0*dt or angle>.25+3.0*dt):
                self._invalidate();return
            if dt>POSE_AGE: self.still=None;self.planar.samples.clear()
        self.previous=now,pose
        # Native twist alone may under-report an actual step. Estimate horizontal
        # travel independently from the same verified continuous leg odometry.
        velocity=self.planar.sample(now,pose[:2])
        observed=math.hypot(*velocity) if velocity is not None else None
        if not stationary or observed is None or observed > .04:
            self.still=None
        elif self.still is None:
            self.still=now
        stable=self.still is not None and now-self.still >= STABLE_TIME
        if self.anchor is None:
            if not early or (self.first and (math.dist(pose[:2],self.first[:2])>.08 or
                       sum(a*b for a,b in zip(pose[2:],self.first[2:]))<math.cos(math.radians(6)))):
                self._invalidate();return
            if self.first is None:
                _write(self.seed,{"writer":ident[1],"pose":pose},once=True)
                self.first=pose
            if not stable: return
            _write(self.file,{"writer":ident[1],"origin":self.first},once=True)
            self.anchor=self.first
        if observed is not None and now-self.last_sent>=.075:
            _write(self.runtime/"live.json",dict(identity=ident,origin=self.anchor,pose=pose,still=stable,speed=observed,velocity_xy=velocity,t=now))
            self.last_sent=now


class ArenaReader:
    """Last-mile guard; this class can never create an origin or renew its freshness."""
    def __init__(self, root, runtime=None):
        self.directory=Path(root)/"arena-origins"
        self.runtime=Path(runtime) if runtime is not None else run_directory(root)

    def sample(self, link):
        now=time.monotonic()
        ident=getattr(link.wire_profile,"arena_identity",None)
        if not hasattr(link.wire_profile,"arena_identity"):
            raise ArenaBlocked("此连接没有开机活动区定位，请使用 PC2 展台接收器")
        if not link.profile_ok or not ident or not link.odom: raise ArenaBlocked(WAIT)
        try: data=private_json(self.runtime/"live.json")
        except FileNotFoundError:
            if (self.directory/(str(UUID(ident[0]))+".blocked")).exists(): raise ArenaBlocked(INVALID) from None
            raise ArenaBlocked(WAIT) from None
        except (ValueError,OSError,TypeError): raise ArenaBlocked(LOST) from None
        try:
            tic,speed,angular,q,xy,heading_rate=link.odom
            pose=checked_pose((*xy,*chest_forward_xy(q)))
            other=checked_pose(data["pose"])
            elapsed=abs(tic-data["t"])
            if (list(ident)!=data["identity"] or not 0<=now-data["t"]<=MONITOR_TTL
                    or not 0<=now-tic<=POSE_AGE or heading_rate is None
                    or math.dist(other[:2],xy)>.12+2*elapsed
                    or sum(a*b for a,b in zip(other[2:],pose[2:])) < math.cos(min(math.pi,.25+3*elapsed))):
                raise ArenaBlocked(LOST)
            measured=data["speed"]
            if not math.isfinite(measured) or measured<0: raise ArenaBlocked(LOST)
            vector=data.get("velocity_xy") if now-data["t"]<=POSE_AGE and elapsed<=POSE_AGE else None
            if vector is not None and (len(vector)!=2 or not all(type(v) in (int,float) and math.isfinite(v) for v in vector)
                                       or not math.isclose(math.hypot(*vector),measured,abs_tol=1e-5)):
                raise ArenaBlocked(LOST)
            origin = effective_origin(board_path(self.directory.parent, ident), list(ident), data["origin"])
            return origin,pose,max(speed,measured),max(abs(angular),abs(heading_rate)),now-tic,vector
        except (TypeError,ValueError,KeyError,OverflowError): raise ArenaBlocked(LOST) from None
