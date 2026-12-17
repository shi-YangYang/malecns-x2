"""Track raw PC2 odometry across verified samples; only an operator may create an arena."""
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import time
from uuid import UUID, uuid4

from .arena import ArenaBlocked, PlanarVelocity, POSE_AGE, checked_pose, chest_forward_xy
from .boot_identity import private_json
from .arena_calibration import board_path, effective_origin

WAIT = "等待已核验的里程计定位"
LOST = "活动区定位未确认，本次未发运动指令"
MONITOR_TTL = .42
STABLE_TIME = .65


def run_directory(state):
    tag = hashlib.sha256(os.fsencode(Path(state).resolve())).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"malecns-arena-{os.getuid()}-{tag}"


def _write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as out:
        tmp = Path(out.name)
        try:
            json.dump(data,out,allow_nan=False,separators=(",",":"));out.flush()
            os.replace(tmp,path)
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
        self.key = self.epoch = self.previous = self.still = None
        self.source_stamp = 0
        self.last_sent = -math.inf
        self.planar = PlanarVelocity()

    def unavailable(self):
        (self.runtime/"live.json").unlink(missing_ok=True)
        self.still = None
        self.planar.samples.clear()
        self.last_sent = -math.inf

    def _reset_epoch(self):
        self.unavailable()
        self.epoch, self.previous, self.source_stamp = uuid4().hex, None, 0

    def _select(self, ident):
        if self.key == ident: return
        boot, writer = ident
        if str(UUID(boot)) != boot or not writer: raise ValueError("活动区启动编号无效")
        self._reset_epoch()
        self.key = ident
        self.checkpoint = self.directory/(boot+".continuity.json")
        # Only a clean observer hand-off can resume this epoch. A killed observer,
        # writer change, or discontinuous first sample requires a fresh calibration.
        try:
            last = private_json(self.checkpoint)
            if last["writer"] == writer and type(last["stamp"]) is int and last["stamp"] >= 0:
                epoch, pose = UUID(last["epoch"]).hex, checked_pose(last["pose"])
                self.epoch, self.previous, self.source_stamp = epoch, (-math.inf, pose), last["stamp"]
        except (OSError, ValueError, KeyError, TypeError, AttributeError): pass
        self.checkpoint.unlink(missing_ok=True)

    @staticmethod
    def _near(before, after):
        return (math.dist(before[:2],after[:2])<=.12 and
                sum(a*b for a,b in zip(before[2:],after[2:]))>=math.cos(math.radians(10)))

    def close(self):
        self.unavailable()
        if self.previous:
            _write(self.checkpoint, dict(writer=self.key[1], epoch=self.epoch,
                                         pose=self.previous[1], stamp=self.source_stamp))

    def discontinuity(self, ident):
        self._select(ident)
        self._reset_epoch()

    def observe(self, ident, pose, stationary, now, *, source_stamp=None):
        self._select(ident)
        pose=checked_pose(pose)
        if source_stamp is not None:
            if source_stamp < self.source_stamp: self._reset_epoch()
            elif source_stamp == self.source_stamp: return
        if self.previous:
            tic,last=self.previous
            dt=now-tic
            if dt<=0: return
            angle=math.acos(max(-1.,min(1.,sum(a*b for a,b in zip(last[2:],pose[2:])))))
            if ((dt>POSE_AGE and not self._near(last,pose)) or
                    math.dist(last[:2],pose[:2])>.12+2.0*dt or angle>.25+3.0*dt):
                self._reset_epoch()
            elif dt>POSE_AGE:
                self.still=None;self.planar.samples.clear()
        if source_stamp is not None: self.source_stamp=source_stamp
        self.previous=now,pose
        velocity=self.planar.sample(now,pose[:2])
        observed=math.hypot(*velocity) if velocity is not None else None
        if not stationary or observed is None or observed > .04:
            self.still=None
        elif self.still is None:
            self.still=now
        stable=self.still is not None and now-self.still >= STABLE_TIME
        if observed is not None and now-self.last_sent>=.075:
            _write(self.runtime/"live.json",dict(identity=ident,epoch=self.epoch,pose=pose,still=stable,speed=observed,velocity_xy=velocity,t=now))
            self.last_sent=now


class ArenaReader:
    """Last-mile guard; this class can never create an origin or renew its freshness."""
    def __init__(self, root, runtime=None):
        self.directory=Path(root)/"arena-origins"
        self.runtime=Path(runtime) if runtime is not None else run_directory(root)

    def sample(self, link, *, require_center=True):
        now=time.monotonic()
        ident=getattr(link.wire_profile,"arena_identity",None)
        if not hasattr(link.wire_profile,"arena_identity"):
            raise ArenaBlocked("此连接没有开机活动区定位，请使用 PC2 展台接收器")
        if not link.profile_ok or not ident or not link.odom: raise ArenaBlocked(WAIT)
        try: data=private_json(self.runtime/"live.json")
        except FileNotFoundError:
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
            origin = None
            if require_center:
                allow_missing = getattr(link, "manual_open_action", False) is True and not getattr(link, "autonomous", False)
                origin = effective_origin(board_path(self.directory.parent, ident), list(ident), data["epoch"],
                                          allow_missing=allow_missing)
            return origin,pose,max(speed,measured),max(abs(angular),abs(heading_rate)),now-tic,vector
        except ArenaBlocked: raise
        except (TypeError,ValueError,KeyError,OverflowError): raise ArenaBlocked(LOST) from None
