"""PC2 owns the session, request ledger, deadlines and the only physical SDK worker."""
from pathlib import Path
import os
import platform
import socket
import subprocess
import time
import uuid
import xml.etree.ElementTree as ET

from .arena_view import pc2_field
from .arena_calibration import board_center, NOT_IDLE, NOT_READY
from .agent_drive import fresh_arm
from .contract import PRESETS, intent_for, qualified
from .dances import DANCES, available
from .drive import DIRECTIONS, LEASE_SECONDS
from .handoff import HANDSET_TAKEOVER, free_wait
from .live import atomic, load
from .boot_identity import enrollment
from .pc2_wire import ident, MAX_HOLD, ROUND, LINK_WINDOW, exchange, tx_lock
from .robot_link import check_environment
from .session_history import exit_receipt


def board_model():
    try:
        return Path("/proc/device-tree/model").read_bytes()
    except (FileNotFoundError, PermissionError):
        # Rootless OCI normally masks /sys/firmware. Accept the *same kernel
        # file* mounted read-only, never an ordinary file or an env-supplied ID.
        target = "/run/malecns-pc2-device-model"
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            left, _, right = line.partition(" - ")
            fields = left.split()
            if (len(fields) >= 6 and fields[3:5] == ["/firmware/devicetree/base/model", target]
                    and "ro" in fields[5].split(",") and right.startswith("sysfs ")):
                return Path(target).read_bytes()
        raise ValueError("PC2 机型需要来自内核设备树的只读文件")


def board_environment(cfg):
    """Use the onboard SDK's existing internal DDS profile, never the Wi-Fi interface."""
    if (platform.system()!="Linux" or platform.machine()!="aarch64" or
            b"Jetson Orin NX" not in board_model()):
        raise ValueError("需要已核验的 X2 PC2 Orin NX 运行环境")
    check_environment()
    enrollment()  # Pin required; a late certificate or ROS writer gates motion, not the listener.
    if (os.getenv("ROS_DOMAIN_ID","0")!="0" or os.getenv("ROS_DISCOVERY_SERVER")
            or not ident(cfg["graph_sha256"],64)):
        raise ValueError("PC2 的运控发布端、模型指纹或 DDS 域未核验")
    profiles={Path(os.environ[k]).resolve() for k in ("FASTRTPS_DEFAULT_PROFILES_FILE","FASTDDS_DEFAULT_PROFILES_FILE") if os.getenv(k)}
    if len(profiles)!=1: raise ValueError("PC2 需要唯一的机内 Fast DDS 配置")
    xml=ET.parse(profiles.pop()).getroot()
    participants=xml.findall(".//{*}participant")
    if len(participants)!=1 or participants[0].get("is_default_profile")!="true":
        raise ValueError("机内 DDS 需要单一默认参与者")
    rtps=participants[0].find("{*}rtps")
    if rtps is None or rtps.findtext("{*}useBuiltinTransports")!="false": raise ValueError("机内 DDS 不得启用默认网卡")
    desc={d.findtext("{*}transport_id"):d for d in xml.findall(".//{*}transport_descriptor")}
    ids=[t.text for t in rtps.findall("{*}userTransports/{*}transport_id")]
    udp=False
    for name in ids:
        d=desc[name];kind=d.findtext("{*}type")
        if kind=="SHM": continue
        # This is the develop0 address observed on this specific commissioned PC2.
        if kind!="UDPv4" or [e.text for e in d.findall("{*}interfaceWhiteList/*")]!=["10.0.1.41"]:
            raise ValueError("SDK 只允许机内共享内存或核验过的开发网地址")
        udp=True
    if not udp or cfg["ip"]=="10.0.1.41": raise ValueError("无线请求与机内 DDS 必须分开")


class BoardRounds:
    def __init__(self,root,graph,worker=None):
        self.root,self.graph=root,graph
        self.worker=worker
        self.sid=root.name.removeprefix("robot-")
        self.center_receipt=None
        self.case=None;self.seq=0;self.until=0.;self.ended=False;self.hold=True;self.closed=False
        self.seen=set();self.release_ok=False;self.nominated=None;self.revoked=set()

    def link(self, *, view=False, calibration=False):
        try:
            m=load(self.root/"link.json")
            if (m["mode"]=="real" and m["session"]==self.sid and 0<=time.monotonic()-m["t"]<.55 and
                    type(m["ready"]) is bool and type(m["handset_generation"]) is int and m["handset_generation"]>=0):
                report = dict(owner_observed=True,free_wait=free_wait(m),ready=m["ready"],reason=m["reason"],handset_generation=m["handset_generation"],
                            dances=available(m), free_body_idle=m.get("free_body_idle") is True,
                            prepared_hold=m.get("prepared_hold") is True,
                            presets_ready=m["ready"] and m.get("presets_ready") is True,
                            direction_transfer=m.get("direction_transfer") is True,next_only=m.get("next_only"))
                if m.get("panel_turn_handoff") is True: report["panel_turn_handoff"]=True
                if m.get("manual_open_action") is True: report["manual_open_action"]=True
                if m.get("manual_open_walk") is True: report["manual_open_walk"]=True
                identity=m.get("arena_identity")
                if (view or calibration) and m.get("center_calibration") is True:
                    report.update(pc2_field(self.root.parent.parent, identity, time.monotonic(), view=view))
                return report
        except (OSError,KeyError,TypeError,ValueError): pass
        return dict(ready=False,reason="等待 PC2 的运控反馈",owner_observed=False,handset_generation=0)

    def end(self,why):
        # Always called under tx_lock; an end marker can never be retracted by renew.
        if self.case and not self.ended:
            self.ended=True
            self.release_ok=why=="release" and self.hold
            if self.hold:
                atomic(self.case/"drive-end.json",dict(id=self.case.name,reason=why))
            else:
                (self.case/"stop").touch()

    def expire(self):
        if self.hold and self.case and time.monotonic()>=self.until: self.end("expired")

    def revoke_late(self):
        # Same fence as the last SDK publish. A transport grace period never
        # extends an old press; a fresh challenge cannot resurrect it either.
        with tx_lock(self.root):
            self.end("expired");self._no_change()

    def _no_change(self):
        self.release_ok=False
        if self.nominated:
            self.revoked.add(self.nominated);self.nominated=None
        if self.case: (self.case/"next-grip.json").unlink(missing_ok=True)

    def disconnect(self):
        with tx_lock(self.root):
            self.closed=True
            self.end("expired")
            self._no_change()
            (self.root/"shutdown").touch()
            atomic(self.root/"wire-closed.json",dict(session=self.sid,request_id=self.case.name if self.case else None,t=time.monotonic()))

    def snapshot(self):
        with tx_lock(self.root): self.expire()
        msg=dict(link=self.link(view=True))
        if self.center_receipt: msg["center_receipt"]=self.center_receipt
        if self.case:
            for key in ("feedback","done"):
                p=self.case/(key+".json")
                if p.is_file(): msg[key]=load(p)
        if (self.root/"failure.json").exists() and "done" not in msg:
            raise RuntimeError(load(self.root/"failure.json")["error"])
        if self.worker is not None and self.worker.poll() is not None and "done" not in msg:
            raise RuntimeError("PC2 的 SDK 执行端已退出")
        return msg

    def apply(self,msg,issued,*,allow_status_grace=False):
        with tx_lock(self.root):
            if self.closed: raise ValueError("本次连接已关闭")
            age=time.monotonic()-issued
            late=age>=ROUND
            if late:
                self.end("expired");self._no_change()
                if not allow_status_grace or age>=LINK_WINDOW: raise TimeoutError("PC2 应答已过期")
            (self.root/"heartbeat").touch()
            self.expire()
            op=msg.get("op")
            fields={"calibrate_frame":{"id","generation","frame"},"poll":set(),"ack":{"id"},"release":{"id"},"stop":{"id"},"expired":{"id"},
                    "renew":{"id","seq","left_ms"},"neutral":{"id","next","left_ms"},
                    "preset":{"id","origin","preset","graph","generation","symbols","window_votes","age_ms"},
                    "start":{"id","seq","left_ms","origin","direction","graph","generation","symbols","window_votes","age_ms"}}
            if op=="start" and msg.get("panel_hold") is True and "autonomous" not in msg:
                fields[op].add("panel_hold")
            if op=="preset" and msg.get("manual_open_action") is True and "autonomous" not in msg:
                fields[op].add("manual_open_action")
            if op=="start" and msg.get("manual_open_walk") is True and "autonomous" not in msg:
                fields[op].add("manual_open_walk")
            if op in ("start","preset") and msg.get("autonomous") is True:
                fields[op].add("autonomous")
            if op=="start" and msg.get("autonomous") is True and msg.get("agent_prepare") is True:
                fields[op].add("agent_prepare")
            if op=="renew" and msg.get("arm") is True and getattr(self,"prepare",False):
                fields[op].add("arm")
            if op not in fields or set(msg)!=(fields[op]|{"op"}): raise ValueError("未知的无线动作字段")
            if op=="calibrate_frame":
                rid=msg["id"]
                if not ident(rid): raise ValueError("无效的请求编号")
                if rid in self.seen: return
                self.seen.add(rid)
                report=self.link(calibration=True)
                error=None
                if (late or not report.get("center_frame") or msg["frame"]!=report["center_frame"]
                        or type(msg["generation"]) is not int or msg["generation"]!=report.get("handset_generation")):
                    error=NOT_READY
                elif self.case or not report.get("ready") or not report.get("free_body_idle") or report.get("next_only"):
                    error=NOT_IDLE
                else:
                    try: board_center(self.root.parent.parent,report["center_frame"],time.monotonic())
                    except (OSError,TypeError,KeyError,ValueError) as exc:
                        error=NOT_IDLE if str(exc)==NOT_IDLE else NOT_READY
                self.center_receipt={"id":rid,"ok":error is None,"error":error}
                return
            if op=="poll": return
            rid=msg["id"]
            if not ident(rid): raise ValueError("无效的请求编号")
            if op in ("start","preset"):
                if late: raise TimeoutError("过期的起步应答，必须重新连接")
                self.start(msg,issued)
                return
            if not self.case or self.case.name!=rid: raise ValueError("不是本轮按压")
            if not self.hold and op not in ("stop","ack"): raise ValueError("点按动作没有续租或松手操作")
            if op=="ack":
                if not (self.case/"done.json").is_file(): raise ValueError("动作尚未结束")
                self.case=None
            elif op=="renew":
                if not self.ended:
                    self.grant(msg,issued)
                    if msg.get("arm") is True and not self.ended and not late:
                        # Bind to the live receiving worker, not to a host timestamp.
                        f=load(self.case/"feedback.json")
                        if (f.get("gate")!="prepared" or not fresh_arm(f,rid,time.monotonic())
                                or (self.case/"agent-arm.json").exists()):
                            self.end("expired")
                        else: atomic(self.case/"agent-arm.json",dict(request_id=rid,t=issued))
            elif op=="neutral":
                nxt,ms=msg["next"],msg["left_ms"]
                if not ident(nxt) or nxt in self.seen or type(ms) is not int or not 0<ms<=int(LEASE_SECONDS*1000):
                    raise ValueError("无效的方向交接")
                until=issued+min(ms/1000,MAX_HOLD)
                if self.release_ok and not late and time.monotonic()<until and not (self.case/"stop").exists():
                    self.release_ok=False;self.nominated=nxt
                    atomic(self.case/"next-grip.json",dict(previous=rid,next=nxt,until=until))
            else:
                self.end("release" if op=="release" else "expired")
                if op!="release": self._no_change()
                if op=="stop": (self.case/"stop").touch()

    def grant(self,m,issued):
        seq,ms=m["seq"],m["left_ms"]
        if (type(seq) is not int or not self.seq<seq<=2**53-1 or type(ms) is not int
                or not 0<ms<=int(LEASE_SECONDS*1000)): raise ValueError("按住续期重复或无效")
        until=issued+min(MAX_HOLD,ms/1000)  # From the PC2 challenge, never from packet arrival.
        if until<=time.monotonic() or until<self.until:
            self.end("expired")
            return
        self.seq,self.until=seq,until
        atomic(self.case/"drive-lease.json",dict(id=self.case.name,seq=seq,until=until))

    def start(self,m,issued):
        hold=m["op"]=="start"
        rid,key,gen=m["id"],m["direction" if hold else "preset"],m["generation"]
        dance = not hold and key in DANCES
        if dance and "autonomous" in m:
            raise ValueError("原厂舞蹈仅限人工控制页")
        if (self.case or rid in self.seen or m["origin"]!=self.sid or m["graph"]!=self.graph
                or key not in (DIRECTIONS if hold else DANCES if dance else PRESETS) or not qualified(key,m) or type(gen) is not int or gen<0
                or type(m["age_ms"]) is not int or not 0<=m["age_ms"]<5000):
            raise ValueError("旧请求或未核验的脑模型动作")
        self.seen.add(rid);self.nominated=None
        self.case=self.root/"requests"/rid;self.case.mkdir(mode=0o700)
        self.seq=0;self.until=0.;self.ended=False;self.hold=hold;self.release_ok=False
        self.prepare=hold and m.get("autonomous") is True and m.get("agent_prepare") is True
        if hold: self.grant(m,issued)
        link=self.link()
        created=issued-m["age_ms"]/1000
        if link["handset_generation"]>gen:
            out=dict(phase="yielded",message="手柄已接管，本轮未发送。",end=HANDSET_TAKEOVER,
                     handset_generation=link["handset_generation"])
        elif m.get("manual_open_walk") is True and not (hold and link.get("manual_open_walk") is True and "autonomous" not in m):
            out=dict(phase="not_started",message="接收器不支持自由行走",end="not_admitted")
        elif m.get("manual_open_action") is True and (hold or "autonomous" in m or not link.get("manual_open_action")):
            out=dict(phase="not_started",message="接收器不支持未标定手动动作",end="not_admitted")
        elif dance and (key not in available(link) or not link.get("free_body_idle")):
            out=dict(phase="not_started",message="舞蹈不可用或机身未空闲。",end="dance_rejected")
        elif hold and m.get("autonomous") is True and not (self.prepare and link.get("prepared_hold")):
            out=dict(phase="not_started",message="接收端尚不支持本轮起步确认。",end="no_gait")
        elif (rid in self.revoked or m.get("autonomous") is True and not link.get("free_body_idle") or not link["ready"] or link.get("next_only") not in (None,rid) or (not hold and not link.get("presets_ready")) or
              link["handset_generation"]!=gen or self.ended or time.monotonic()-created>=5):
            out=dict(phase="cancelled",message="按压过期或 PC2 尚未就绪，本轮未发送。",end="not_admitted")
        else:
            atomic(self.case/"decision.json",dict(schema="malecns.live-decision.v2",session=self.sid,request_id=rid,
                   graph_sha256=self.graph,handset_generation=gen,decoded=key,intent=intent_for(key),control="hold" if hold else None,
                   **({"autonomous":True} if m.get("autonomous") is True else {}),
                   **({"panel_hold":True} if hold and m.get("panel_hold") is True and link.get("panel_turn_handoff") is True and "autonomous" not in m else {}),
                   **({"manual_open_action":True} if m.get("manual_open_action") is True else {}),
                   **({"manual_open_walk":True} if m.get("manual_open_walk") is True else {}),
                   **({"agent_prepare":True} if self.prepare else {}),
                   symbols=m["symbols"],window_votes=m["window_votes"],created_mono=created))
            atomic(self.root/"next.json",dict(session=self.sid,request_id=rid))
            return
        self.ended=True
        atomic(self.case/"done.json",dict(request_id=rid,session=self.sid,target="real",stopped=False,**out))


def closed_receipt(state, sid, rid):
    """Read only the last in-flight request of this exact, already sealed session."""
    if not ident(sid) or not ident(rid): return None
    root=state/("interactive-pc2-"+sid)/("robot-"+sid)
    try:
        closed=load(root/"wire-closed.json")
        if (closed.get("session"),closed.get("request_id"))!=(sid,rid): return None
        done=load(root/"requests"/rid/"done.json")
        if (done.get("target"),done.get("session"),done.get("request_id"))!=("real",sid,rid): return None
        return {k:done[k] for k in ("target","session","request_id","phase","message","end","stopped","measured","yaw_deg","handset_generation","next_id") if k in done}
    except (OSError,ValueError,AttributeError,TypeError): return None


def serve_peer(sock,state,graph,launch):
    sid=uuid.uuid4().hex
    root=state/("interactive-pc2-"+sid)/("robot-"+sid)
    (root/"requests").mkdir(mode=0o700,parents=True)
    atomic(root/"bridge_registration.json",dict(mode="interactive",target="real",environment="production",
           transport="pc2-local",session_id=sid,simulation_only=False,run_id=root.name,graph_sha256=graph))
    (root/"heartbeat").touch()
    with (root/"launch.log").open("x") as log:
        worker=launch(root,log)
        board=BoardRounds(root,graph,worker)
        try:
            exchange(sock,board)
        finally:
            board.disconnect()
            try: sock.shutdown(socket.SHUT_RDWR)
            except OSError: pass
            try: code=worker.wait(timeout=12)
            except subprocess.TimeoutExpired:
                worker.terminate()
                try: code=worker.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    worker.kill();code=worker.wait()
            if code==0:
                try: atomic(root/"worker-exit.json",exit_receipt(sid,code))
                except OSError: pass  # No OS boot identity: do not claim this retired source.
