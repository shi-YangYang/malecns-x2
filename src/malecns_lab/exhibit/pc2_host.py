"""9000p proxy: consume one local brain decision once; never synthesize a grip renewal."""
import math
import socket
import time

from .arena_view import from_wire
from .arena_calibration import NOT_READY
from .agent_drive import fresh_arm
from .contract import read_robot_decision
from .dances import DANCES, available
from .drive import DIRECTIONS, DrivePermit, switch_ticket
from .handoff import HANDSET_TAKEOVER, free_wait
from .live import atomic, load
from .pc2_wire import ident, paired, PROTOCOL, receive, ROUND, LINK_WINDOW, send, tls
from .robot_session import registration


class HostRounds:
    def __init__(self,root):
        self.root=root;self.sid=registration(root)
        reg=load(root/"bridge_registration.json")
        if reg.get("transport")!="pc2-client" or reg["environment"]!="production":
            raise ValueError("不是 9000p 无线场次")
        # Even a manually restarted proxy must not re-sign a previous press.
        with (root/"pc2-client.claim").open("x"): pass
        self.last_round=time.monotonic()
        self.peer=self.case=self.permit=None
        self.seen=set();self.seq=0;self.gen=None;self.ended=False;self.feedback_at=None
        self.center_pending=None
        self.prepare=self.arm_sent=False

    def alive(self):
        return (not (self.root/"shutdown").exists() and
                -.5 <= time.time()-(self.root/"heartbeat").stat().st_mtime < 1.5)

    def finish(self,done):
        atomic(self.case/"done.json",{**done,"session":self.sid,"pc2_session":self.peer})
        self.case=self.permit=None

    def step(self,m):
        peer,nonce=m.get("session"),m.get("nonce")
        if (m.get("protocol")!=PROTOCOL or not ident(peer) or not ident(nonce)
                or self.peer not in (None,peer)): raise ValueError("PC2 场次已变更")
        self.peer=peer
        link=m["link"];gen=link["handset_generation"]
        if type(gen) is not int or gen<0 or type(link["ready"]) is not bool: raise ValueError("无效 PC2 状态")
        now=time.monotonic()
        # PC2 and the host have independent clocks. A full round is a conservative transit bound.
        ref=link.get("center_frame")
        calibrated_protocol=isinstance(ref,list) and len(ref)==3 and ident(ref[2])
        arena=from_wire(link.get("arena"),now,now-self.last_round) if calibrated_protocol else None
        self.last_round=now
        atomic(self.root/"link.json",dict(mode="real",session=self.sid,pc2_session=peer,t=now,
               **({"arena": arena} if arena else {}),
               manual_open_action=link.get("manual_open_action") is True,
               dances=available(link), manual_open_walk=link.get("manual_open_walk") is True,
               center_frame=ref if calibrated_protocol else None, needs_center=calibrated_protocol and link.get("needs_center") is True,
               owner_observed=link.get("owner_observed",link["ready"] or "direction_transfer" in link) is True,
               free_wait=free_wait(link),free_body_idle=link.get("free_body_idle") is True,
               ready=link["ready"],reason=link["reason"],handset_generation=gen,presets_ready=link.get("presets_ready") is True,
               next_only=link.get("next_only")))
        # Never retry a calibration if a receipt was lost. No browser-supplied coordinates.
        receipt=m.get("center_receipt")
        if self.center_pending and isinstance(receipt,dict) and receipt.get("id")==self.center_pending:
            atomic(self.root/"center-reply.json",receipt)
            self.center_pending=None
        op=self.operation(m,gen)
        path=self.root/"center-request.json"
        inbox=self.root/"center-inbox.json"
        try: path.replace(inbox)
        except FileNotFoundError: pass
        else:
            req=load(inbox)
            inbox.unlink()
            rid=req["id"]
            if (calibrated_protocol and op=={"op":"poll"} and not self.case and req["peer"]==peer and req["session"]==self.sid
                    and req["generation"]==gen and req["frame"] and req["frame"]==link.get("center_frame")
                    and link.get("ready") and link.get("free_body_idle") and now < req["until"]):
                self.center_pending=rid
                op=dict(op="calibrate_frame",id=rid,generation=gen,frame=req["frame"])
            else:
                atomic(self.root/"center-reply.json",dict(id=rid,ok=False,error=NOT_READY))
        return dict(protocol=PROTOCOL,session=peer,nonce=nonce,**op)

    def operation(self,m,gen):
        if "feedback" in m:
            f=m["feedback"]
            if not self.case or f["request_id"]!=self.case.name: raise ValueError("非本轮 PC2 反馈")
            if f["t"]!=self.feedback_at:
                self.feedback_at=f["t"]
                atomic(self.case/"feedback.json",{**f,"pc2_session":self.peer,"t":time.monotonic()})
        if "done" in m:
            done=m["done"]
            if (not self.case or done["request_id"]!=self.case.name or done["session"]!=self.peer
                    or done["target"]!="real"): raise ValueError("非本轮 PC2 回执")
            self.finish(done)
            return dict(op="ack",id=done["request_id"])
        d=None
        if not self.case:
            path=self.root/"next.json"
            if not path.is_file(): return {"op":"poll"}
            req=load(path);path.unlink();rid=req["request_id"]
            if req["session"]!=self.sid or not ident(rid) or rid in self.seen: raise ValueError("重复或过期的动作请求")
            self.seen.add(rid)
            d,self.case=read_robot_decision(self.root,rid)
            if d.get("pc2_session")!=self.peer: raise ValueError("按压来自上一个无线连接")
            self.gen=d["handset_generation"]
            self.permit=DrivePermit(self.case,rid) if d["decoded"] in DIRECTIONS else None
            self.seq=0;self.ended=False;self.feedback_at=None;self.offered=False;self.stopped=False
            self.prepare=bool(self.permit and d.get("autonomous") is True and d.get("agent_prepare") is True)
            self.arm_sent=False
        rid=self.case.name
        ms=max(0,int((self.permit.read()-time.monotonic())*1000)) if self.permit else None
        stop=(self.case/"stop").exists()
        if d is not None:
            age=math.ceil((time.monotonic()-d["created_mono"])*1000)
            if self.permit and d.get("autonomous") is True and not (self.prepare and m["link"].get("prepared_hold") is True):
                self.finish(dict(phase="not_started",request_id=rid,target="real",stopped=False,end="no_gait",
                                 message="接收端尚不支持本轮起步确认。"))
                return {"op":"poll"}  # Never send an autonomous move to a pre-handshake receiver.
            allowed=bool(ms) if self.permit else m["link"].get("presets_ready") is True
            if d.get("manual_open_action") is True:
                allowed = allowed and not self.permit and m["link"].get("manual_open_action") is True
            if d["decoded"] in DANCES:
                allowed = allowed and d["decoded"] in available(m["link"]) and m["link"].get("free_body_idle") is True
            if (gen!=self.gen or not m["link"]["ready"] or m["link"].get("next_only") not in (None,rid)
                    or not allowed or stop or not 0<=age<5000):
                yielded=gen>self.gen
                self.finish(dict(phase="yielded" if yielded else "cancelled",request_id=rid,target="real",stopped=False,
                                 end=HANDSET_TAKEOVER if yielded else (self.permit and self.permit.ended) or "not_admitted",
                                 handset_generation=gen,message="手柄已接管，本轮未发送。" if yielded else "按压已结束或未就绪，本轮未发送。"))
                return {"op":"poll"}
            proof=dict(id=rid,origin=d["pc2_session"],graph=d["graph_sha256"],symbols=d["symbols"],
                       window_votes=d["window_votes"],generation=self.gen,age_ms=age)
            if d.get("manual_open_action") is True:
                proof["manual_open_action"]=True
            if d.get("manual_open_walk") is True:
                if not self.permit or d.get("autonomous") or m["link"].get("manual_open_walk") is not True:
                    self.finish(dict(phase="not_started",request_id=rid,target="real",stopped=False,end="not_admitted",
                                     message="接收器不支持自由行走"))
                    return {"op":"poll"}
                proof["manual_open_walk"]=True
            if self.permit and d.get("panel_hold") is True and not d.get("autonomous") and m["link"].get("panel_turn_handoff") is True:
                proof["panel_hold"]=True
            if d.get("autonomous") is True: proof["autonomous"]=True
            if self.prepare: proof["agent_prepare"]=True
            if not self.permit:
                return dict(op="preset",preset=d["decoded"],**proof)
            self.seq=self.permit.seq
            return dict(op="start",direction=d["decoded"],seq=self.seq,left_ms=ms,**proof)
        if stop and not self.stopped:
            self.stopped=self.ended=True
            return dict(op="stop",id=rid)
        if not self.ended:
            if ms==0:
                self.ended=True
                return dict(op="release" if self.permit.ended=="release" else "expired",id=rid)
            if self.permit and gen==self.gen and self.permit.seq>self.seq:
                self.seq=self.permit.seq
                msg=dict(op="renew",id=rid,seq=self.seq,left_ms=ms)
                if self.prepare and not self.arm_sent and (self.case/"agent-arm.json").is_file():
                    if not fresh_arm(load(self.case/"agent-arm.json"),rid,time.monotonic()):
                        self.ended=True;return dict(op="expired",id=rid)
                    self.arm_sent=True;msg["arm"]=True
                return msg
        if (self.ended and self.permit and self.permit.ended=="release" and not self.stopped and not self.offered
                and gen==self.gen and m["link"].get("direction_transfer") is True):
            now=time.monotonic();ticket=switch_ticket(self.case,now)
            if ticket and (ms:=int((ticket["until"]-now)*1000))>0:
                self.offered=True
                return dict(op="neutral",id=rid,next=ticket["next"],left_ms=ms)
        return {"op":"poll"}


def run_client(root,cfg):
    host=HostRounds(root);ctx=tls(cfg,server=False)
    # One TLS session per worker. A new worker can never replay its predecessor's requests.
    with socket.create_connection((cfg["ip"],cfg["port"]),timeout=3) as raw:
        raw.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        with ctx.wrap_socket(raw,server_hostname=cfg.get("server_name",cfg["ip"])) as sock:
            paired(sock,cfg)
            while host.alive():
                msg=receive(sock,time.monotonic()+LINK_WINDOW)
                if not host.alive(): break
                send(sock,host.step(msg),time.monotonic()+ROUND)
