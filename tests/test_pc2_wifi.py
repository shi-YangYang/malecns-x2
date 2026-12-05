"""Real loopback TCP/TLS on the Mac. Only sensors and the final AimDK calls are doubles."""
from contextlib import suppress
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import select
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

from scripts.start_exhibit import arguments
from malecns_lab.exhibit.codec import symbols_for
from malecns_lab.exhibit.contract import intent_for
from malecns_lab.exhibit.drive import DIRECTIONS
from malecns_lab.exhibit.live import LiveExhibit, atomic, load
from malecns_lab.exhibit.pc2_board import BoardRounds, board_environment
from malecns_lab.exhibit.pc2_wire import MAX_HOLD, PROTOCOL, ROUND, receive, send, site, tls

REPO=Path(__file__).resolve().parents[1]
GRAPH="c"*64
FIXTURE=REPO/"tests/fixtures/pc2_recording_sdk.py"
def uid(): return uuid.uuid4().hex


def wait(f,seconds=6):
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        try:
            x=f()
            if x:return x
        except (FileNotFoundError,ConnectionRefusedError):pass
        time.sleep(.012)
    raise AssertionError("timeout waiting for "+repr(f))


def moves(rows):return [r for r in rows if r["kind"]=="velocity" and (r["v"] or r["w"])]
def rows(root):
    try: return [json.loads(l) for l in (root/"sdk-events.jsonl").read_text().splitlines() if l.endswith("}")]
    except FileNotFoundError: return []


class Radio:
    """Fault injection below TLS: discard both directions without delivering EOF; or cut TCP."""
    def __init__(self,port):
        self.port=port;self.drop=threading.Event();self.delay=threading.Event();self.closed=False;self.peers=set()
        self.sock=socket.socket();self.sock.bind(("127.0.0.1",0));self.sock.listen()
        self.sock.settimeout(.1);self.address=self.sock.getsockname()
        self.thread=threading.Thread(target=self.accept,daemon=True);self.thread.start()

    def accept(self):
        while not self.closed:
            try: front,_=self.sock.accept()
            except TimeoutError: continue
            except OSError: return
            back=socket.create_connection(("127.0.0.1",self.port))
            self.peers.update((front,back))
            threading.Thread(target=self.pipe,args=(front,back),daemon=True).start()

    def pipe(self,a,b):
        try:
            while not self.closed:
                for s in select.select([a,b],[],[],.1)[0]:
                    data=s.recv(8192)
                    if not data:return
                    while self.delay.is_set() and not self.closed:time.sleep(.005)
                    if not self.drop.is_set():(b if s is a else a).sendall(data)
        except OSError: pass
        finally:
            for s in (a,b):
                self.peers.discard(s);s.close()

    def cut(self):
        for s in self.peers.copy():
            with suppress(OSError): s.shutdown(socket.SHUT_RDWR)

    def close(self):
        self.closed=True;self.cut();self.sock.close();self.thread.join(1)


def package(root,reg,rid,key,origin,gen,*,autonomous=False):
    case=root/"requests"/rid;case.mkdir()
    word=list(symbols_for(key))
    decision=dict(schema="malecns.live-decision.v2",session=reg["session_id"],request_id=rid,
                  graph_sha256=reg["graph_sha256"],decoded=key,intent=intent_for(key),control="hold" if key in DIRECTIONS else None,handset_generation=gen,
                  pc2_session=origin,symbols=word,window_votes=[[x,x] for x in word],created_mono=time.monotonic())
    if autonomous:
        decision["autonomous"]=True
        if key in DIRECTIONS: decision["agent_prepare"]=True
    atomic(case/"decision.json",decision);atomic(case/"drive-lease.json",dict(id=rid,seq=1,until=time.monotonic()+.75))
    atomic(root/"next.json",dict(request_id=rid,session=reg["session_id"]))
    return case


class PairedLoopback(unittest.TestCase):
    graph=GRAPH
    board_offset=0
    @classmethod
    def setUpClass(cls):
        td=tempfile.TemporaryDirectory();cls.addClassCleanup(td.cleanup);cls.pair=Path(td.name)/"pair"
        report=Path(td.name)/"graph.json";atomic(report,{"graph_sha256":cls.graph})
        subprocess.run([sys.executable,str(REPO/"scripts/pair_pc2.py"),"--out",str(cls.pair),"--ip","127.0.0.1",
                        "--pc2-state-dir","/unused","--build-report",str(report)],check=True,capture_output=True)

    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.d=Path(temp.name)
        self.state=self.d/"board";self.state.mkdir()
        self.log=(self.d/"service.log").open("w");self.addCleanup(self.log.close)
        def cfg(role,**kw):
            src=self.pair/role;v=load(src/"site.json")
            for k in ("cert","ca","key"):v[k]=str(src/v[k])
            v.update(kw);p=self.d/(role+".json");atomic(p,v);return p
        self.boardcfg=cfg("pc2",state_dir=str(self.state))
        self.service=self.proc([str(FIXTURE),"serve",str(self.boardcfg)])
        def listening():
            if self.service.poll() is not None: self.fail((self.d/"service.log").read_text())
            return load(self.state/"listening.json")
        port=wait(listening)["port"]
        self.radio=Radio(port);self.addCleanup(self.radio.close)
        self.clientcfg=cfg("9000p",port=self.radio.address[1])
        self.leases={};self.roots=[];self.stop=threading.Event()
        def users():
            while not self.stop.wait(.10):
                for r in self.roots.copy():(r/"heartbeat").touch()
                for c,seq in self.leases.copy().items():
                    if c in self.leases:
                        self.leases[c]=seq+1;atomic(c/"drive-lease.json",dict(id=c.name,seq=seq+1,until=time.monotonic()+.75))
        t=threading.Thread(target=users);t.start()
        self.addCleanup(t.join,1);self.addCleanup(self.stop.set)

    def proc(self,argv):
        env={**os.environ,"PC2_FIXTURE_CLOCK_OFFSET":str(self.board_offset)} if argv[0]==str(FIXTURE) else None
        p=subprocess.Popen([sys.executable,*argv],cwd=REPO,stdout=self.log,stderr=self.log,env=env)
        def close():
            if p.poll() is None:p.terminate()
            try:p.wait(timeout=4)
            except subprocess.TimeoutExpired:p.kill();p.wait()
        self.addCleanup(close);return p

    def host(self):
        sid=uid();r=self.d/("robot-"+sid);(r/"requests").mkdir(parents=True)
        reg=dict(mode="interactive",target="real",environment="production",transport="pc2-client",
                 session_id=sid,run_id=r.name,simulation_only=False,graph_sha256=GRAPH)
        atomic(r/"bridge_registration.json",reg);(r/"heartbeat").touch();self.roots.append(r)
        p=self.proc([str(REPO/"scripts/pc2_client.py"),str(r),str(self.clientcfg)])
        def ready():
            if p.poll() is not None:self.fail((self.d/"service.log").read_text())
            l=load(r/"link.json");return l if l["ready"] else None
        link=wait(ready)
        b=next(self.state.glob("*/robot-"+link["pc2_session"]))
        return r,b,p

    def press(self,r,key="right",origin=None,renew=True):
        l=load(r/"link.json");c=package(r,load(r/"bridge_registration.json"),uid(),key,
                                       origin or l["pc2_session"],l["handset_generation"])
        if renew:self.leases[c]=1
        return c


class FreeWireless(PairedLoopback):
    board_offset=86400  # An arm timestamp cannot be copied between the two machines.
    def test_missing_or_stale_arm_never_sends_motion(self):
        r,b,_=self.host()
        for stale in (False,True):
            link=wait(lambda:(l if (l:=load(r/"link.json")).get("free_body_idle") else None))
            c=package(r,load(r/"bridge_registration.json"),uid(),"right",link["pc2_session"],link["handset_generation"],autonomous=True)
            self.leases[c]=1
            wait(lambda:load(c/"feedback.json")["gate"]=="prepared")
            if stale: atomic(c/"agent-arm.json",dict(request_id=c.name,t=time.monotonic()-2.))
            rr=wait(lambda:load(c/"done.json"))
            self.assertEqual((rr["phase"],rr["end"]),("not_started","no_gait"))
            self.assertFalse(moves(rows(b)))
    def test_free_start_requires_current_host_grant_and_waits_for_own_player_on_tls(self):
        r,b,_=self.host()
        def request(key):
            link=wait(lambda:(l if (l:=load(r/"link.json")).get("free_body_idle") else None))
            c=package(r,load(r/"bridge_registration.json"),uid(),key,link["pc2_session"],link["handset_generation"],autonomous=True)
            if key in DIRECTIONS:self.leases[c]=1
            return c
        def prepared(c):
            wait(lambda:load(c/"feedback.json")["gate"]=="prepared")
        cancelled=request("right");prepared(cancelled)
        atomic(cancelled/"drive-end.json",dict(id=cancelled.name,reason="release"))
        atomic(cancelled/"agent-arm.json",dict(request_id=cancelled.name,t=time.monotonic()))
        self.assertEqual(wait(lambda:load(cancelled/"done.json"))["phase"],"not_started")
        self.assertFalse(moves(rows(b)))
        c=request("left");prepared(c)
        time.sleep(.16);self.assertFalse(moves(rows(b)))
        atomic(c/"agent-arm.json",dict(request_id=c.name,t=time.monotonic()))
        wait(lambda:load(c/"feedback.json").get("measured") is True)
        atomic(c/"drive-end.json",dict(id=c.name,reason="release"))
        receipt=wait(lambda:load(c/"done.json"))
        self.assertTrue(receipt["measured"]);self.assertEqual(receipt["phase"],"released")
        for _ in range(2):
            g=request("wave")
            rr=wait(lambda:load(g/"done.json"))
            self.assertEqual((rr["phase"],rr["end"],rr["stopped"]),("completed","preset_played",False))
        sent=[i for i in rows(b) if i["kind"]=="preset"]
        self.assertEqual(len(sent),2);self.assertGreater(sent[1]["t"]-sent[0]["t"],.35)
class Wireless(PairedLoopback):
    def test_arc_crosses_paired_link_as_one_vector_and_releases_both_axes(self):
        host,board,_=self.host()
        case=self.press(host,"forward_left")
        wait(lambda:len(moves(rows(board)))>=3)
        self.leases.pop(case)
        atomic(case/"drive-end.json",dict(id=case.name,reason="release"))
        receipt=wait(lambda:load(case/"done.json"))
        commands=[(r["v"],r["w"]) for r in rows(board) if r["kind"]=="velocity"]
        self.assertTrue(all(v>0 and w>0 for v,w in commands if v or w))
        self.assertEqual(commands[-1],(0.,0.))
        self.assertEqual((receipt["end"],receipt["stopped"]),("release",False))

    def test_jitter_retires_active_grip_but_allows_receipt_on_same_connection(self):
        r,b,p=self.host();c=self.press(r);wait(lambda:len(moves(rows(b)))>=3)
        self.radio.delay.set();cut=time.monotonic()
        try:
            e=wait(lambda:load(b/"requests"/c.name/"drive-end.json"),.75)
            self.assertEqual(e["reason"],"expired")
            time.sleep(.05)
        finally: self.radio.delay.clear()
        d=wait(lambda:load(c/"done.json"))
        self.assertEqual((d["end"],d["stopped"]),("expired",True))
        self.assertIsNone(p.poll());self.assertFalse((b/"wire-closed.json").exists())
        self.assertLessEqual(moves(rows(b))[-1]["t"],cut+MAX_HOLD+.02)

    def test_silent_partition_seals_hold_and_reconnect_does_not_replay(self):
        r,b,p=self.host();c=self.press(r);wait(lambda:len(moves(rows(b)))>=3)
        self.radio.drop.set();cut=time.monotonic()
        closed=wait(lambda:load(b/"wire-closed.json"))
        wait(lambda:p.poll() is not None)
        self.assertTrue((r/"failure.json").exists());self.assertFalse((c/"done.json").exists())
        end=load(b/"requests"/c.name/"drive-lease.json")["until"]
        sdk=rows(b);last=moves(sdk)[-1]["t"]
        self.assertLessEqual(last,min(end,closed["t"])+.005);self.assertLessEqual(last,cut+MAX_HOLD+.02)
        self.assertTrue(any(x["kind"]=="velocity" and x["v"]==x["w"]==0 for x in sdk))
        self.radio.drop.clear()
        r2,b2,p2=self.host();self.assertNotEqual(b,b2)
        self.assertFalse([e for e in rows(b2) if e["kind"]!="boot"])
        self.press(r2,origin=b.name[6:]);wait(lambda:p2.poll() is not None)
        self.assertFalse(moves(rows(b2)));self.assertFalse(list((b2/"requests").iterdir()))
        self.assertFalse((c/"done.json").exists())
        print(f" [blackhole] last nonzero {max(0,last-cut)*1000:.0f} ms after cut; after revocation=0, replay=0",flush=True)

    def test_handset_takeover_then_neutral_requires_new_press_on_same_connection(self):
        r,b,p=self.host();c=self.press(r,"left");wait(lambda:len(moves(rows(b)))>=3)
        flag=b/"test-rc";flag.touch()
        rc=wait(lambda:next((e for e in rows(b) if e["kind"]=="rc"),None));flag.unlink()
        d=wait(lambda:load(c/"done.json"))
        self.assertEqual((d["phase"],d["end"],d["stopped"]),("yielded","handset_takeover",False))
        self.assertEqual(d["pc2_session"],b.name[6:])
        wait(lambda:load(r/"link.json")["ready"] and load(r/"link.json")["handset_generation"]>0)
        self.assertIsNone(p.poll());self.assertFalse((b/"shutdown").exists())
        self.assertFalse([e for e in rows(b) if e["t"]>=rc["t"] and e["kind"] in ("register","velocity")])
        fresh=self.press(r,"forward")
        wait(lambda:any(e["v"]>0 for e in moves(rows(b)) if e["t"]>rc["t"]))
        atomic(fresh/"drive-end.json",dict(id=fresh.name,reason="release"))
        done=wait(lambda:load(fresh/"done.json"));self.assertEqual((done["phase"],done["stopped"]),("released",False))
        print(" [handset] old nonzero=0, zero over RC=0; same connection accepted a new press",flush=True)

    def test_clean_tcp_disconnect_and_idle_transport_never_extends_a_browser_lease(self):
        r,b,p=self.host();c=self.press(r,renew=False)
        terminal=wait(lambda:load(c/"done.json"))
        self.assertEqual((terminal["phase"],terminal["end"]),("stopped","expired"))
        self.assertEqual(load(b/"requests"/c.name/"drive-lease.json")["seq"],1)
        wait(lambda:load(r/"link.json")["ready"])
        second=self.press(r,"forward");wait(lambda:any(e["v"]>0 for e in moves(rows(b))))
        self.radio.cut();closed=wait(lambda:load(b/"wire-closed.json"));wait(lambda:p.poll() is not None)
        self.assertEqual(closed["request_id"],second.name)
        self.assertFalse([e for e in moves(rows(b)) if e["t"]>closed["t"]])
        print(" [EOF] after revocation=0; heartbeat-only browser lease expired at seq=1",flush=True)

    def test_replayed_authenticated_frame_is_rejected_on_fresh_connection(self):
        cfg=site(self.clientcfg);ctx=tls(cfg,server=False)
        def connect():
            return ctx.wrap_socket(socket.create_connection(self.radio.address),server_hostname=cfg["server_name"])
        with connect() as s:
            old=receive(s,time.monotonic()+2)
            while not old["link"]["ready"]:
                send(s,{**{k:old[k] for k in ("protocol","session","nonce")},"op":"poll"},time.monotonic()+.4)
                old=receive(s,time.monotonic()+1)
            word=list(symbols_for("left"))
            stale=dict(protocol=PROTOCOL,session=old["session"],nonce=old["nonce"],op="start",direction="left",
                       id=uid(),origin=old["session"],generation=old["link"]["handset_generation"],graph=GRAPH,
                       symbols=word,window_votes=[[x,x] for x in word],seq=1,left_ms=700,age_ms=0)
            time.sleep(.52)  # Correct session and valid brain proof, but the PC2 challenge is now dead.
            with self.assertRaises((EOFError,OSError)):
                send(s,stale,time.monotonic()+.4);receive(s,time.monotonic()+1)
        with connect() as s:
            new=receive(s,time.monotonic()+3)
            self.assertNotEqual(old["session"],new["session"])
            send(s,stale,time.monotonic()+.4)
            with self.assertRaises((EOFError,OSError)):receive(s,time.monotonic()+1)
        for root in self.state.glob("*/robot-*"):
            self.assertFalse(moves(rows(root)));self.assertFalse(list((root/"requests").iterdir()))

    def test_unpaired_server_is_not_used(self):
        cfg=site(self.clientcfg);cfg["peer_sha256"]="0"*64
        from malecns_lab.exhibit.pc2_wire import paired
        with tls(cfg,server=False).wrap_socket(socket.create_connection(self.radio.address),server_hostname=cfg["server_name"]) as s:
            with self.assertRaises(OSError):paired(s,cfg)
        for root in self.state.glob("*/robot-*"):self.assertFalse(moves(rows(root)))

    def test_no_client_certificate_no_sdk_worker(self):
        cfg=site(self.clientcfg)
        ctx=ssl.create_default_context(cafile=str(cfg["ca"]))
        with self.assertRaises((OSError,EOFError)):
            with ctx.wrap_socket(socket.create_connection(self.radio.address),server_hostname=cfg["server_name"]) as s:
                receive(s,time.monotonic()+1)
        self.assertFalse(list(self.state.glob("*/robot-*")))


@unittest.skipUnless(os.environ.get("X2_TEST_LOCAL_BRAIN")=="1","opt in with the initialized local graph; no downloads")
class FullExhibit(PairedLoopback):
    board_offset=86400
    @classmethod
    def setUpClass(cls):
        cls.graph=load(REPO/"data/malecns_v2/build_report.json")["graph_sha256"]
        super().setUpClass()

    def test_fresh_turn_in_locomotion_does_not_wait_for_standing(self):
        app=LiveExhibit(REPO/"data/malecns_v2/full_reference.npz",".",REPO/"scripts/pc2_client.py",
                        self.d/"interactive-test",mode="real",environment="production",pc2_client=self.clientcfg)
        self.addCleanup(app.close)
        wait(lambda:app.snapshot()["brain"]=="ready",60)
        sid=app.ensure_target()["session"]
        wait(lambda:app.snapshot()["target_status"]=="ready")
        board,=self.state.glob("*/robot-*");(board/"test-gait-cooldown").touch()
        a,g,b,k=uid(),uid(),uid(),uid()
        def hold(rid,key,feedback):
            seq=0
            def seen():
                nonlocal seq
                seq+=1
                self.assertTrue(app.renew_drive(rid,key,seq),app.snapshot()["current"])
                return feedback(rows(board))
            wait(seen,9)
        self.assertTrue(app.submit_from_panel(sid,"forward",a,grip=g))
        hold(a,g,lambda events:any(r["v"]>.08 for r in moves(events)))
        self.assertTrue(app.release_drive(a,g,"pointer_up"))
        self.assertTrue(app.submit_from_panel(sid,"right",b,grip=k,previous=dict(id=a,grip=g)))
        hold(b,k,lambda events:any(r["w"]<-.1 for r in moves(events)))
        self.assertTrue(app.release_drive(b,k,"pointer_up"))
        self.assertFalse(app.renew_drive(a,g,12345))
        wait(lambda:app.active is None,12)
        cases=board/"requests";events=rows(board)
        first,last=load(cases/a/"done.json"),load(cases/b/"done.json")
        self.assertEqual((first["phase"],first["stopped"]),("released",False))
        self.assertEqual((last["phase"],last["stopped"]),("released",False))
        speeds=[(r["v"],r["w"],r["gait"]) for r in events if r["kind"]=="velocity"]
        turn=next(i for i,(_,w,_) in enumerate(speeds) if w<0)
        self.assertEqual(speeds[turn][2],"LOCOMOTION_DEFAULT")
        self.assertTrue(any(v==w==0 for v,w,_ in speeds[:turn]))
        self.assertEqual(sum(r["kind"]=="register" for r in events),1)
        self.assertEqual(load(cases/b/"decision.json")["decoded"],"right")

    def test_two_screens_real_readout_and_pc2_receipts(self):
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1",0));port=reserve.getsockname()[1]
        out=self.d/"exhibit-state"
        web=self.proc([str(REPO/"scripts/start_exhibit.py"),"--environment","production","--pc2-client",
                       str(self.clientcfg),"--state-dir",str(out),"--port",str(port)])
        def http(path,body=None):
            c=HTTPConnection("127.0.0.1",port,timeout=2)
            try:
                c.request("GET" if body is None else "POST",path,None if body is None else json.dumps(body),
                          {} if body is None else {"Origin":f"http://127.0.0.1:{port}","Content-Type":"application/json","X-Exhibit-Token":token})
                r=c.getresponse();raw=r.read()
                self.assertIn(r.status,(200,202),raw[:150])
                return json.loads(raw) if path.startswith("/api") else raw.decode()
            finally:c.close()
        def state():return http("/api/state")
        s=wait(lambda:(lambda x:x if x["brain"]=="ready" else None)(state()),90)
        token=s["token"]
        self.assertEqual((s["target_status"],s["session"],s["graph"]["sha256"]),("off",None,self.graph))
        self.assertIs(s["wireless_connected"],False)
        self.assertIn("机器人控制屏",http("/control"));self.assertIn("思考过程",http("/display"))
        self.assertFalse(list(self.state.glob("*/robot-*")))
        connection=http("/api/connect",{});sid=connection["session"]
        self.assertEqual(http("/api/connect",{})["session"],sid)
        wait(lambda:state()["target_status"]=="ready")
        self.assertIs(state()["wireless_connected"],True)
        b,=self.state.glob("*/robot-*");hr,=out.glob("interactive-*/robot-*")
        self.assertFalse([e for e in rows(b) if e["kind"]!="boot"])
        self.assertEqual(len(s["catalog"]),33)
        rid=uid();payload=dict(cue="wave",id=rid,session=sid)
        self.assertTrue(http("/api/cue",payload)["new"])
        self.assertFalse(http("/api/cue",payload)["new"])
        wave=wait(lambda:(lambda x:x if x and x["phase"] in ("accepted","failed","held","not_started") else None)(state()["current"]),15)
        self.assertEqual(wave["phase"],"accepted",wave.get("result"))
        self.assertEqual([e["motion"] for e in rows(b) if e["kind"]=="preset"],[1002])
        self.assertFalse([e for e in rows(b) if e["kind"]=="velocity"])
        wait(lambda:state()["real_presets_ready"])
        def drive(key,preempt):
            rid,grip=uid(),uid();data={"id":rid,"grip":grip}
            self.assertTrue(http("/api/press",{**data,"cue":key,"session":sid})["new"])
            started=time.monotonic();seq=0
            while time.monotonic()-started<10:
                seq+=1;self.assertTrue(http("/api/renew",{**data,"seq":seq})["live"],state()["current"])
                time.sleep(.12)
                if (b/"requests"/rid/"feedback.json").exists():break
            remote=load(b/"requests"/rid/"decision.json");local=load(hr/"requests"/rid/"decision.json")
            self.assertEqual((remote["decoded"],remote["graph_sha256"],remote["symbols"]),
                             (key,self.graph,local["symbols"]))
            self.assertEqual(local["pc2_session"],b.name[6:])
            self.assertAlmostEqual(remote["created_mono"]-local["created_mono"],self.board_offset,delta=.5)
            if preempt:(b/"test-rc").touch()
            else:http("/api/release",data)
            def finished():
                cur=state()["current"]
                return cur if cur["id"]==rid and cur["phase"] in ("yielded","stopped","completed","failed","released","not_started") else None
            return wait(finished)
        first=drive("forward",True);self.assertEqual((first["phase"],first["result"]["stopped"]),("yielded",False))
        blocked=wait(lambda:(lambda s:s if s["target_status"]=="waiting" and s["wireless_connected"] else None)(state()))
        self.assertIsNotNone(blocked["target_error"])
        (b/"test-rc").unlink();wait(lambda:state()["target_status"]=="ready")
        second=drive("right",False);self.assertEqual(second["phase"],"released")
        self.assertFalse(second["result"]["stopped"]);self.assertIsNone(web.poll())
        print(f" [exhibit] {s['graph']['neurons']} neurons; pages=200/200; PC2 clock offset=86400s; decoded=wave/forward/right; "
              f"handset={first['phase']}, new press/release={second['phase']}",flush=True)


class Deadline(unittest.TestCase):
    def test_one_shot_has_no_lease_and_expired_or_foreign_taps_cannot_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/("robot-"+uid());(root/"requests").mkdir(parents=True);b=BoardRounds(root,GRAPH)
            word=list(symbols_for("wave"));rid=uid()
            msg=dict(op="preset",id=rid,origin=b.sid,preset="wave",graph=GRAPH,generation=3,
                     symbols=word,window_votes=[[x,x] for x in word],age_ms=0)
            atomic(root/"link.json",dict(mode="real",session=b.sid,t=time.monotonic(),ready=True,reason=None,
                                        handset_generation=3,presets_ready=True))
            for changes in (dict(origin=uid()),dict(preset="idle"),dict(window_votes=[]),dict(interrupt=True)):
                with self.assertRaises(ValueError):b.apply({**msg,**changes},time.monotonic())
            with self.assertRaises(TimeoutError):b.apply(msg,time.monotonic()-ROUND-.05,allow_status_grace=True)
            self.assertFalse((root/"next.json").exists())
            b.apply(msg,time.monotonic());case=b.case
            self.assertEqual(load(case/"decision.json")["intent"],intent_for("wave"))
            self.assertFalse((case/"drive-lease.json").exists())
            with self.assertRaises(ValueError):b.apply(dict(op="renew",id=rid,seq=1,left_ms=500),time.monotonic())
            b.revoke_late();self.assertTrue((case/"stop").exists())
            b.disconnect()
            with self.assertRaises(ValueError):b.apply(msg,time.monotonic())

    def test_partial_reply_revokes_at_original_deadline_before_finishing_read(self):
        a,b=socket.socketpair();self.addCleanup(a.close);self.addCleanup(b.close)
        revoked=threading.Event();result=[]
        packet=struct.pack("!I",11)+b'{"ok":true}'
        def run():
            now=time.monotonic()
            result.append(receive(a,now+1,cutoff=now+.07,on_cutoff=revoked.set))
        t=threading.Thread(target=run);t.start()
        b.sendall(packet[:2]);self.assertTrue(revoked.wait(.5));self.assertTrue(t.is_alive())
        b.sendall(packet[2:]);t.join(1);self.assertEqual(result,[{"ok":True}])

    def test_late_start_never_opens_a_request_even_during_status_grace(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/("robot-"+uid());(root/"requests").mkdir(parents=True);b=BoardRounds(root,GRAPH)
            rid=uid();word=list(symbols_for("forward"))
            msg=dict(op="start",id=rid,origin=b.sid,direction="forward",graph=GRAPH,generation=1,
                     symbols=word,window_votes=[[x,x] for x in word],seq=1,left_ms=710,age_ms=0)
            with self.assertRaises(TimeoutError): b.apply(msg,time.monotonic()-ROUND-.1,allow_status_grace=True)
            self.assertIsNone(b.case);self.assertFalse(list((root/"requests").iterdir()))
            self.assertFalse((root/"next.json").exists())

    def test_pc2_uses_internal_dds_not_wifi_or_builtin_transports(self):
        xml="""<dds><profiles><transport_descriptors><transport_descriptor><transport_id>udp</transport_id>
        <type>UDPv4</type><interfaceWhiteList><address>10.0.1.41</address></interfaceWhiteList></transport_descriptor>
        </transport_descriptors><participant is_default_profile="true"><rtps><useBuiltinTransports>false</useBuiltinTransports>
        <userTransports><transport_id>udp</transport_id></userTransports></rtps></participant></profiles></dds>"""
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);p=root/"dds.xml";cfg=dict(state_dir=root,ip="192.0.2.8",graph_sha256=GRAPH)
            with (patch("platform.system",return_value="Linux"),patch("platform.machine",return_value="aarch64"),
                  patch.object(Path,"read_bytes",return_value=b"NVIDIA Jetson Orin NX"),
                  patch("malecns_lab.exhibit.pc2_board.check_environment"),
                  patch("malecns_lab.exhibit.pc2_board.enrollment",return_value=True),
                  patch.dict(os.environ,{"FASTRTPS_DEFAULT_PROFILES_FILE":str(p)},clear=True)):
                p.write_text(xml);board_environment(cfg)
                for bad in (xml.replace("10.0.1.41",cfg["ip"]),xml.replace(">false<",">true<"),
                            xml.replace("UDPv4","TCPv4")):
                    p.write_text(bad)
                    with self.assertRaises(ValueError):board_environment(cfg)

    def test_late_link_after_neutral_cannot_admit_the_old_successor(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/("robot-"+uid());(root/"requests").mkdir(parents=True)
            b=BoardRounds(root,GRAPH);rid,nxt=uid(),uid();word=list(symbols_for("right"))
            start=dict(op="start",id=rid,origin=b.sid,direction="right",graph=GRAPH,generation=3,
                       symbols=word,window_votes=[[x,x] for x in word],seq=1,left_ms=700,age_ms=0)
            atomic(root/"link.json",dict(mode="real",session=b.sid,t=time.monotonic(),ready=True,reason=None,handset_generation=3))
            b.apply(start,time.monotonic());(root/"next.json").unlink()
            offer=dict(op="neutral",id=rid,next=nxt,left_ms=400)
            b.apply(offer,time.monotonic())
            self.assertFalse((b.case/"next-grip.json").exists())   # old key still held
            b.apply(dict(op="release",id=rid),time.monotonic())
            b.apply(offer,time.monotonic())
            self.assertEqual(load(b.case/"next-grip.json")["next"],nxt)
            # No velocity decision was made by the neutral offer itself.
            self.assertFalse((root/"next.json").exists())
            atomic(b.case/"done.json",dict(phase="neutral"))
            b.apply(dict(op="ack",id=rid),time.monotonic());b.revoke_late()
            b.apply({**start,"id":nxt},time.monotonic())
            self.assertEqual(load(b.case/"done.json")["phase"],"cancelled")
            self.assertFalse((b.case/"decision.json").exists())
            self.assertFalse((root/"next.json").exists())

    def test_explicit_routing_and_delayed_reply_cannot_rearm_even_before_worker_reads(self):
        a=arguments(["--environment","production","--pc2-client","paired.json"]);self.assertEqual(a.mode,"real")
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/("robot-"+uid());(root/"requests").mkdir(parents=True);b=BoardRounds(root,GRAPH)
            direction="forward";word=list(symbols_for(direction));rid=uid()
            m=dict(op="start",id=rid,origin=b.sid,direction=direction,graph=GRAPH,generation=3,
                   symbols=word,window_votes=[[x,x] for x in word],seq=1,left_ms=100,age_ms=0)
            with patch("time.monotonic",return_value=100.):
                atomic(root/"link.json",dict(mode="real",session=b.sid,t=100.,ready=True,reason=None,handset_generation=3))
                b.apply(m,100.)
            with patch("time.monotonic",return_value=100.15):
                b.apply(dict(op="renew",id=rid,seq=2,left_ms=700),100.14)
                self.assertEqual(load(b.case/"drive-end.json")["reason"],"expired")
                self.assertEqual(load(b.case/"drive-lease.json")["seq"],1)
                with self.assertRaises(ValueError):b.apply(m,100.14)
                with self.assertRaises(TimeoutError):b.apply({"op":"poll"},99.)
