"""One brain, interaction lifecycle and event stream, independent of execution target."""
from __future__ import annotations

from collections import deque
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import uuid

from .agent_drive import AgentDrive, SpokenPermit, auto_right, right_turn_result, DIRECTIONS as AGENT_DIRECTIONS
from .codec import observe_action
from .dances import DANCES, DANCE_MENU, DANCE_LIMIT, available as available_dances
from .drive import (CHORDS, DIRECTIONS, Grip, DirectionChange, HEADING_GUARD, TURN_STALLED, LINEAR_STALLED,
                    LEASE_SECONDS, SWITCH_WINDOW, heading_tripped, stall_reason)
from .handoff import HANDSET_TAKEOVER
from .face_catalog import FACES, LIBRARY
from .media import MediaClient
from .pc2_wire import LINK_WINDOW
from .round_narration import result_line
from .session_history import exit_receipt
from . import arena_calibration as center
from .agent_receipts import body_event, position
from .arena_view import DISPLAY_TTL, layout, to_wire, sim_idle
from .contract import ACTIONS, BASE, MENU, PRESETS, intent_for, qualified

def load(path):
    return json.loads(path.read_text())

def atomic(path, obj):
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False))
    os.replace(tmp, path)

AGENT_CONFIRM_SECONDS = 60

class Unavailable(ValueError):
    pass

class WirelessOutcomeUnknown(RuntimeError):
    pass

INPUT_CAUSES=frozenset(("pointer_up","key_up","pointer_cancel","lost_capture","contact_lost","left_key",
                        "direction_change","focus_lost","page_hidden","renew_denied","renew_failed","press_failed","system_end"))
NORMAL_RELEASES=frozenset(("pointer_up","key_up","direction_change"))

class LiveExhibit:
    def __init__(self, reference, sim_prefix, launcher, output, idle_seconds=300, *, auto_start=True,
                 mode="dev", ros_python="/usr/bin/python3", environment=None, pc2_client=None):
        if mode not in ("dev","real"): raise ValueError("Unknown execution target")
        self.environment=environment or ("development" if mode=="dev" else "commissioning")
        if (self.environment, mode) not in (("development","dev"),("commissioning","real"),("production","real")):
            raise ValueError("执行端与环境不匹配")
        self.mode, self.ros_python = mode, str(ros_python)
        self.pc2_client=Path(pc2_client).resolve() if pc2_client is not None else None
        if self.pc2_client and self.environment!="production": raise ValueError("无线 PC2 仅用于显式生产连接")
        self.media = MediaClient(self.pc2_client) if mode=="real" else None
        self.speech_language = "zh"
        self.speech_language_lock = threading.Lock()
        self.free_round = None
        self.face_until=0.
        self.press_pc2=None
        self.rearm_generation=0
        self.stop_marker = "sim-stop" if mode=="dev" else "stop"
        self.reference, self.prefix, self.launcher = Path(reference), Path(sim_prefix), Path(launcher)
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=False, mode=0o700)
        self.idle_seconds, self.auto_start = idle_seconds, auto_start and self.environment!="production"
        self.press_generation = None
        self.cv = threading.Condition(threading.RLock())
        self.connect_attempts=0
        self.connect_after=0.
        self.history = deque(maxlen=512)
        self.seen = {}
        self.seq = 0
        self.state = dict(instance=uuid.uuid4().hex, mode=mode, environment=self.environment, brain="warming", sim="off", halted=False,
                          current=None, messages=[], graph=None, session=None, sim_error=None, face_busy=False,
                          faces=[dict(key=f.key, label=f.zh, label_en=f.en.capitalize(), group=f.group) for f in LIBRARY],
                          catalog=MENU)
        if self.pc2_client:
            self.state.update(wireless_connected=False, dance_menu=DANCE_MENU, available_dances=[])
        self.journal = (self.output/"events.jsonl").open("x", buffering=1)
        self.grip = None
        self.change = self.last_direction = self.issued_change = self.unstarted_key = None
        self.stop_flag = threading.Event()
        self.closing = threading.Event()
        self.proc = self.simroot = self.case = self.active = self.worker = None
        self.stream = None
        self.last_use = time.monotonic()
        self.dev_screens=0
        self.calibrating = False
        self.walk_ticket = self.walk_stamp = None
        self.open_grips = deque(maxlen=8)
        self.state.update(arena_tracking="waiting",walking_mode="open",walking_revision=0)
        self.agent_drive = None
        self.spoken_round = None
        self.agent_turns = deque(maxlen=512)  # Only opaque IDs; never retain visitor text.
        self.suggestion_until = 0.
        self.suggestion_source = None
        self.monitor = threading.Thread(target=self._monitor, daemon=True)
        self.monitor.start()
        self.boot = threading.Thread(target=self._load_brain, daemon=True)
        self.boot.start()

    def _event(self, kind, rid=None, **data):
        # Must be held under cv. The journal and both screens see the same ordered stream.
        self.seq += 1
        ev = dict(seq=self.seq, instance=self.state["instance"], request_id=rid, kind=kind,
                  mono=time.monotonic(), wall=time.time(), data=data)
        self.history.append(ev)
        self.journal.write(json.dumps(ev, ensure_ascii=False, allow_nan=False)+"\n")
        self.cv.notify_all()

    def _message(self,rid,text, *, robot_event=None):
        msg=dict(request_id=rid,text=text,source="local",time=time.time())
        if robot_event is not None:
            msg["robot_event"] = robot_event
        self.state["messages"]=(self.state["messages"]+[msg])[-8:]
        self._event("message",rid,**msg_without_id(msg))

    def snapshot(self):
        with self.cv:
            return dict(seq=self.seq,play_area=layout(),target_status=self.state["sim"],target_error=self.state["sim_error"],
                        **deepcopy(self.state))

    def _suggestion_key(self, cue, link=None):
        if self.state.get("face_busy") or self.active or self.state["halted"] or (cue not in FACES and cue not in {r["key"] for r in self.state["catalog"]}):
            return None
        if link is None: link = self._robot_frame() if self.mode=="real" and self.simroot else {}
        if not self._available(link) or (self.mode=="real" and cue in PRESETS and not self._robot_status(link)[2]):
            return None
        return (self.state["session"], link.get("handset_generation"), link.get("pc2_session"))

    def offer_suggestion(self, cue, seq):
        """Publish an expiring note to the touch display. No stimulus, lease or motion."""
        with self.cv:
            stamp = self._suggestion_key(cue)
            if not stamp or seq != self.seq: raise Unavailable("现在不适合发动作建议")
            self._publish_suggestion(cue, stamp)

    def _publish_suggestion(self, cue, stamp):
        """Caller holds cv. Once offered, only an explicit touch-display confirmation can start this request."""
        self.suggestion_source = stamp
        self.suggestion_until = time.monotonic()+AGENT_CONFIRM_SECONDS
        item = dict(id=uuid.uuid4().hex, cue=cue, expires=time.time()+AGENT_CONFIRM_SECONDS)
        self.state["suggestion"] = item
        self._event("suggestion", suggestion=item)
        return {"status":"confirmation_required"}

    def claim_agent_turn(self, turn, seq):
        if not isinstance(turn,str) or not re.fullmatch("[a-f0-9]{32}",turn): raise ValueError("无效的对话编号")
        with self.cv:
            if seq!=self.seq or turn in self.agent_turns: raise Unavailable("展台状态已变化或请求已处理")
            self.agent_turns.append(turn)

    def spoken_permit(self, disconnected):
        """Captured by microphone ingress before ASR; never constructed from an HTTP field."""
        with self.cv:
            link = self._robot_frame() if self.mode=="real" and self.simroot else {}
            origin = (self.state["session"], link.get("handset_generation"), link.get("pc2_session"))
            if not self._available(link) or self.active or self.change or self.state.get("face_busy") or self.state["halted"]:
                origin = None
            return SpokenPermit(origin, self.seq, time.monotonic()+10., disconnected)

    def execute_spoken(self, cue, permit, seq):
        with self.cv:
            stamp = self._suggestion_key(cue)
            if (not stamp or permit.seq != seq or seq != self.seq or stamp != permit.origin or permit.disconnected.is_set()
                    or time.monotonic() >= permit.until):
                raise Unavailable("这次语音指令已过期或执行端未就绪")
            if cue in AGENT_DIRECTIONS:
                return self._publish_suggestion(cue, stamp)
            if cue not in FACES:
                return self._begin_agent_move(cue, stamp, permit)
            sid = self.state["session"]
            self._reserve_face(cue, sid)
        return self._play_agent_face(cue, sid)

    def accept_suggestion(self, key, sid):
        # The touch display sends only the one-use ticket, never a cue or a duration.
        with self.cv:
            item = self.state.get("suggestion")
            if (not item or item["id"] != key or self.state["session"] != sid
                    or time.monotonic() >= self.suggestion_until
                    or self._suggestion_key(item["cue"]) != self.suggestion_source):
                raise Unavailable("这条建议已失效")
            cue = item["cue"]
            origin = self.suggestion_source
            self.dismiss_suggestion(key)
            if cue not in FACES:
                return self._begin_agent_move(cue, origin)
            self._reserve_face(cue, sid)
        return self._play_agent_face(cue, sid)

    def _begin_agent_move(self, cue, origin, permit=None, *, autonomous=False):
        if cue not in PRESETS and cue not in AGENT_DIRECTIONS:
            raise Unavailable("未开放的动作")
        rid = uuid.uuid4().hex
        key = uuid.uuid4().hex if cue in AGENT_DIRECTIONS else None
        if autonomous: self.free_round = rid  # Tag ownership before any worker or lease can start.
        self.submit(cue, rid, grip=key, origin=origin)
        self.spoken_round = (rid, permit) if permit else None
        if key:
            budget = 14. if auto_right(cue,autonomous) else 9.
            self.agent_drive = AgentDrive(rid, key, cue, time.monotonic()+budget, permit.disconnected if permit else None,
                                         prepare_required=self.mode=="dev" or autonomous, autonomous=autonomous)
            self._tick_agent_drive()
        return {"status":"requested", "request_id":rid}

    def _tick_agent_drive(self, *, renew=True):
        job = self.agent_drive
        if not job:
            return
        if self.active != job.rid or not self.grip or self.grip.key != job.key or self.grip.ended:
            self.agent_drive = None
            return
        if self.mode=="real" and renew:
            link = self._robot_frame()
            if (not link or self.press_pc2 != link.get("pc2_session")
                    or self.press_generation != link.get("handset_generation")):
                self._end_drive(HANDSET_TAKEOVER if self._handset_changed(link) else "expired")
                self.agent_drive = None
                return
        cur = self.state["current"]
        now = time.monotonic()
        was_armed = job.armed_at is not None
        if (job.end_input(now, cur.get("feedback")) or
                (renew and not self.renew_drive(job.rid, job.key, self.grip.seq+1))):
            self.release_drive(job.rid, job.key)
            self.agent_drive = None
        elif job.prepare_required and not was_armed and job.armed_at is not None:
            atomic(self.case/"agent-arm.json", dict(request_id=job.rid, t=now))

    def _play_agent_face(self, face, sid):
        result = self._play_reserved_face(face, sid)
        with self.cv:
            if sid == self.state["session"]:
                self._event("face_preview",face=face,expires=time.time()+3,session=sid)
        return {**result,"face":face}

    def dismiss_suggestion(self, key):
        with self.cv:
            item = self.state.get("suggestion")
            if not item or item["id"]!=key: return False
            self.state["suggestion"] = self.suggestion_source = None
            self._event("suggestion", suggestion=None)
            return True

    def _forget_suggestion(self):
        if item := self.state.get("suggestion"): self.dismiss_suggestion(item["id"])

    def events_after(self,cursor):
        with self.cv:
            if cursor==self.seq and not self.closing.is_set():
                self.cv.wait(8)
            # The bounded journal can roll over while a notified reader waits for this lock.
            if cursor>self.seq or (self.history and cursor<self.history[0]["seq"]-1):
                return [dict(kind="snapshot",seq=self.seq,data=self.snapshot())]
            return [e for e in self.history if e["seq"]>cursor]

    def _load_brain(self):
        try:
            import numpy as np
            from .actions import ExhibitBrain, Readout
            brain=ExhibitBrain(self.reference,9000)
            decoder=Readout.calibrate(brain,(137,271,409))
            brain.net.reset(); brain.net.rng=np.random.default_rng(9000)
            with self.cv:
                if self.closing.is_set(): return
                self.brain,self.decoder = brain,decoder
                graph=dict(sha256=brain.graph_hash,source=brain.source_id,neurons=brain.net.n,
                           connections=int(brain.net.W.nnz))
                self.state.update(brain="ready",graph=graph)
                self._event("system",brain="ready",graph=graph)
            if self.auto_start: self.start_target()
        except Exception as e:
            with self.cv:
                if self.closing.is_set(): return
                if self.state["brain"]!="ready":
                    self.state.update(brain="error",brain_error=str(e))
                    self._event("system",brain="error",brain_error=str(e))
                else: self._sim_status("error",str(e))

    def _sim_status(self, status, reason=None, *, presets_ready=False, wireless_connected=False):
        if status in ("off","starting","sleeping","error") and not self._awaiting_walk_link():
            if self._idle_default_walk():
                # Keep the default profile, never a previous connection's press.
                self.walk_stamp=None
                self.open_grips.clear()
            else:
                self._restore_boundary()
        if self.mode=="dev" and status=="ready" and self._awaiting_walk_link() and self.state["session"]:
            self.walk_stamp=self._walking_stamp({})
        self._forget_suggestion()
        if status=="ready":
            self.connect_attempts=0
            self.connect_after=0.
        if status=="error":
            self.connect_after=max(self.connect_after,time.monotonic()+self._retry_seconds())
        self.state.update(sim=status,sim_error=reason)
        # Keep the legacy sim fields in the API for existing control clients.
        extra = {"real_presets_ready": presets_ready} if self.mode=="real" else {}
        if self.pc2_client:
            extra["wireless_connected"]=wireless_connected
            if status != "ready": extra["available_dances"]=[]
        self.state.update(extra)
        self._event("system",target_status=status,target_error=reason,sim=status,sim_error=reason,
                    session=self.state["session"],halted=self.state["halted"],**extra)

    def _idle_default_walk(self):
        # A completed round is not a profile change. Temporary grants never rebind.
        return (self.pc2_client is not None and self.state.get("walking_mode")=="open"
                and self.state.get("walking_revision")==0 and self.walk_ticket is None
                and not self.active and not self.change and not self.state["halted"])

    def _retry_seconds(self):
        startup=self._idle_default_walk() and not self.seen
        delays=(2,3,5,5) if startup else (5,10,20,30)
        return delays[min(max(self.connect_attempts-1,0),3)]

    def ensure_target(self):
        """A visible control screen can open a link, never a round. All tabs share the cooldown."""
        with self.cv:
            now=time.monotonic()
            if (not self.closing.is_set() and self.state["brain"]=="ready" and
                    self.state["sim"] in ("error","off") and not self.active and
                    self.proc is None and now>=self.connect_after):
                self.connect_attempts=min(self.connect_attempts+1,4)
                self.connect_after=now+self._retry_seconds()
                try: self.start_target()
                except OSError as exc: self._sim_status("error",str(exc))
            return dict(session=self.state["session"],status=self.state["sim"],
                        retry_after_ms=max(0,math.ceil((self.connect_after-now)*1000)))

    def start_target(self):
        with self.cv:
            if self.closing.is_set() or self.state["brain"]!="ready": raise Unavailable("脑模型尚未就绪")
            if self.proc is not None or self.active: raise Unavailable("执行端已启动或正在退出")
            key=uuid.uuid4().hex
            dev=self.mode=="dev"
            root=self.output/(("live-" if dev else "robot-")+key); root.mkdir(mode=0o700); (root/"requests").mkdir()
            atomic(root/"bridge_registration.json",dict(mode="interactive",target=self.mode,simulation_only=dev,run_id=root.name,
                   session_id=key,graph_sha256=self.brain.graph_hash,environment=self.environment,panel_commands=dev,
                   transport="pc2-client" if self.pc2_client else "sim" if dev else "wired"))
            (root/"heartbeat").touch()
            self.stream=(root/"launch.log").open("x")
            try:
                argv=([str(self.launcher),str(self.prefix),str(root)] if dev else
                      [sys.executable,str(self.launcher),str(root),str(self.pc2_client)] if self.pc2_client else
                      [self.ros_python,str(self.launcher),str(root)])
                self.proc=subprocess.Popen(argv,stdin=subprocess.DEVNULL,
                    stdout=self.stream,stderr=subprocess.STDOUT,start_new_session=True)
            except BaseException:
                self.stream.close(); self.stream=None; raise
            self.last_use=time.monotonic()
            self.state["session"]=key
            self.rearm_generation=0
            self.simroot=root
            self._sim_status("starting")
            return key

    def dev_screen(self,opened):
        """A developer's open control screen keeps its own simulator awake, without polling."""
        if self.mode!="dev" or not self.auto_start: return
        with self.cv:
            self.dev_screens+=1 if opened else -1
            self.last_use=time.monotonic()
            # Only wake a cleanly sleeping simulator, never loop on a launch error.
            if (opened and self.simroot and self.proc is None and self.state["sim"]=="off"
                    and not self.active and not self.closing.is_set()):
                try: self.start_target()
                except OSError as exc: self._sim_status("error",str(exc))

    def _note_reaped(self, root, code):
        if self.mode == "real" and not self.pc2_client and type(code) is int:
            try: atomic(root/"worker-exit.json", exit_receipt(root.name[6:], code))
            except OSError: pass  # no receipt is not permission to recover

    def _monitor(self):
        while not self.closing.wait(.25):
            with self.cv:
                if self.closing.is_set(): return
                self._expire_drive()
                self._tick_agent_drive()
                self._expire_face()
                item = self.state.get("suggestion")
                if item and (time.monotonic()>=self.suggestion_until or
                             self._suggestion_key(item["cue"])!=self.suggestion_source):
                    self._forget_suggestion()
                proc,root=self.proc,self.simroot
                tracking=self.arena_frame(self.state["session"])
                status="calibrated" if tracking["pose"] else "uncalibrated" if tracking.get("needs_center") else "waiting"
                if status!=self.state["arena_tracking"]:
                    self.state["arena_tracking"]=status
                    self._event("system",arena_tracking=status)
                if proc is None: continue
                if proc.poll() is not None:
                    self._note_reaped(root, proc.returncode)
                    self.stream.close(); self.stream=None; self.proc=None
                    if self.state["sim"]=="sleeping" and proc.returncode==0:
                        self._sim_status("off")
                        if self.dev_screens and not self.closing.is_set():
                            try: self.start_target()
                            except OSError as exc: self._sim_status("error",str(exc))
                    else:
                        f=root/"failure.json"
                        reason=load(f)["error"] if f.is_file() else (self.state["sim_error"] or "执行端已退出；详见 launch.log")
                        if self.mode=="real": print("X2 实机连接："+reason,file=sys.stderr,flush=True)
                        self._sim_status("error",reason)
                    continue
                (root/"heartbeat").touch()
                if self.mode=="real":
                    if not (root/"shutdown").exists():
                        self._refresh_robot_status()
                    continue
                if self.state["sim"]=="starting" and (root/"ready.json").exists():
                    ready=load(root/"ready.json")
                    if ready.get("session")==self.state["session"] and ready.get("sim_only"):
                        self.last_use=time.monotonic(); self._sim_status("ready")
                if self.state["sim"]=="ready" and not self.dev_screens and not self.active and time.monotonic()-self.last_use>self.idle_seconds:
                    (root/"shutdown").touch(); self._sim_status("sleeping")

    def _robot_report(self):
        # A paired report can confirm transport even when the MC is not ready.
        try:
            link=load(self.simroot/"link.json")
            if (link["mode"]=="real" and link["session"]==self.state["session"]
                    and 0<=time.monotonic()-link["t"]<(LINK_WINDOW if self.pc2_client else 1)
                    and type(link.get("handset_generation")) is int and link["handset_generation"]>=0 and type(link.get("ready")) is bool
                    and (not self.pc2_client or re.fullmatch("[0-9a-f]{32}",link.get("pc2_session","")))):
                return link
        except (OSError,ValueError,KeyError,TypeError):
            pass
        return {}

    def _motion_frame(self,report):
        # Keep the original, stricter freshness and takeover fence for every motion check.
        return report if (report and report.get("owner_observed",True) is True
                          and 0<=time.monotonic()-report["t"]<1
                          and report["handset_generation"]>=self.rearm_generation and
                          (not report.get("next_only") or report["next_only"] in
                           (self.active,self.change.rid if self.change else None,
                            self.issued_change if self.change else None))) else {}

    def _robot_frame(self):
        return self._motion_frame(self._robot_report())

    def _refresh_robot_status(self):
        report=self._robot_report()
        wifi=bool(self.pc2_client and report)
        link=self._motion_frame(report)
        if self._awaiting_walk_link():
            if link.get("ready") is True and self.state["session"]:
                if link.get("manual_open_walk") is True:
                    self.walk_stamp=self._walking_stamp(link)
                else:
                    self._restore_boundary()
        elif self.state.get("walking_mode")=="open":
            # PC2 sends a placeholder (owner_observed=False, generation=0)
            # while waiting for telemetry. It is not a change of controller.
            pending = self._idle_default_walk() and (not report or
                (report.get("owner_observed") is False and report.get("pc2_session")==self.walk_stamp[1]))
            if not pending and (not report.get("manual_open_walk") or self.walk_stamp!=self._walking_stamp(report)):
                self._restore_boundary()
        if self.change and not self._same_link(self.change.session,self.change.generation,self.change.peer,link):
            self._drop_change()
        status,reason,presets=self._robot_status(link)
        if self.pc2_client:
            dances = available_dances(link) if presets and link.get("free_body_idle") is True else []
            if dances != self.state.get("available_dances", []):
                self.state["available_dances"] = dances
                self._event("system", available_dances=dances)
        if (status,reason,presets,wifi)!=(self.state["sim"],self.state["sim_error"],
                self.state.get("real_presets_ready",False),self.state.get("wireless_connected",False)):
            self._sim_status(status,reason,presets_ready=presets,wireless_connected=wifi)

    def _robot_status(self,link=None):
        if link is None: link=self._robot_frame()
        if link.get("ready") is True:
            return "ready",None,link.get("presets_ready") is True
        return "waiting",link.get("reason") or "等待真机反馈",False

    def _available(self,link=None):
        return (self.state["brain"]=="ready" and self.state["sim"]=="ready" and self.proc is not None
                and self.proc.poll() is None and not (self.simroot/"shutdown").exists() and not self.closing.is_set()
                and (self.mode=="dev" or self._robot_status(link)[0]=="ready"))

    def _handset_changed(self, link):
        return bool(link and self.press_generation is not None and link["handset_generation"]>self.press_generation)

    def _end_drive(self, reason, *, input_cause=None):
        # Caller owns cv. A release is not the independent, session-latching Stop.
        g=self.grip
        if not g or g.ended: return
        g.ended=reason
        atomic(self.case/"drive-end.json",dict(id=self.active,reason=reason))
        cur=self.state["current"]
        if cur["phase"] in ("stimulus","decoded","sent","measured"):
            cur.update(phase="stopping",stop_reason=reason)
            if input_cause: cur["input_cause"]=input_cause
            self._event("release",self.active,reason=reason,**({"input_cause":input_cause} if input_cause else {}))
        self.cv.notify_all()

    def _expire_drive(self):
        if self.grip and not self.grip.ended and time.monotonic() >= self.grip.until:
            self._end_drive("expired")
        p=self.change
        if p and time.monotonic()>=min(p.grip.until,p.deadline): self._drop_change()

    def _drop_change(self):
        self.unstarted_key=None
        if self.change and self.case and self.active==self.change.previous:
            (self.case/"next-grip.json").unlink(missing_ok=True)
        self.change=None

    def _same_link(self,session,gen,peer,link):
        return (session==self.state["session"] and gen==link.get("handset_generation")
                and peer==link.get("pc2_session") and self._available(link)
                and not self.state["halted"] and not self.stop_flag.is_set())

    def _reserve_direction(self,previous,cue,rid,key):
        # One live finger/key from the same panel, never a queue. A POST alone
        # cannot make the next segment move, even when it overtakes the old UP.
        self._expire_drive()
        if (not isinstance(previous,dict) or not isinstance(key,str) or not re.fullmatch("[a-f0-9]{32}",key)
                or cue not in DIRECTIONS or not isinstance(rid,str) or not re.fullmatch("[a-f0-9]{32}",rid)):
            raise ValueError("无效的换向请求")
        old=(previous.get("id"),previous.get("grip")); now=time.monotonic()
        link=self._robot_frame() if self.mode=="real" and self.simroot else {}
        # A multi-touch edit can replace a nominated grip before its worker
        # starts. Only the holder of that private grip can nominate again.
        p=self.change
        replacement=False
        if (p and old==(p.rid,p.grip.key)
                and self._same_link(p.session,p.generation,p.peer,link)):
            parent=p.previous
            self._drop_change()
            replacement=True
        elif (self.unstarted_key and self.unstarted_key[:2]==old and now<self.unstarted_key[3]):
            parent=self.unstarted_key[2]
            replacement=True
        if not self.active:
            last=self.last_direction
            if (self.change or not last or now>=last[-1] or
                    not (last[:2]==old or replacement and last[0]==parent) or not self._same_link(*last[2:5],link)):
                raise Unavailable("上次按压已结束，请重新按键")
            if replacement and self.issued_change and link.get("next_only"):
                self.seen[rid]=cue
                self.change=DirectionChange(last[0],rid,cue,Grip(key,now+LEASE_SECONDS,panel=True),*last[2:5],now+SWITCH_WINDOW)
                self.unstarted_key=None
                return True
            return self.submit(cue,rid,grip=key,panel=True)
        if replacement and self.grip and parent==self.active:
            old=self.active,self.grip.key
        if (not self.grip or old!=(self.active,self.grip.key) or rid==self.active or self.change or (self.issued_change and not replacement)
                or self.grip.ended not in (None,"release") or self.grip.ended=="release" and
                self.state["current"].get("input_cause") not in NORMAL_RELEASES or
                not self._same_link(self.state["session"],self.press_generation,self.press_pc2,link)):
            raise Unavailable("当前动作不接受换向")
        if self.grip.ended is None: self._end_drive("release",input_cause="direction_change")
        self.unstarted_key=None
        self.seen[rid]=cue
        self.change=DirectionChange(self.active,rid,cue,Grip(key,now+LEASE_SECONDS,panel=True),self.state["session"],
                                    self.press_generation,self.press_pc2,now+SWITCH_WINDOW)
        return True

    def _advance_change(self):
        self._expire_drive()
        p=self.change
        if not p or not p.grip.seq: return
        link=self._robot_frame() if self.mode=="real" and self.simroot else {}
        if not self._same_link(p.session,p.generation,p.peer,link):
            self._drop_change();return
        if self.active==p.previous:
            # A receipt already in flight must keep its original ticket. A
            # superseding contact may still start, but not on that warm ticket.
            if self.issued_change not in (None,p.rid): return
            self.issued_change=p.rid
            atomic(self.case/"next-grip.json",dict(previous=p.previous,next=p.rid,until=min(p.grip.until,p.deadline)))
        elif self.active is None:
            if link.get("next_only") not in (None,p.rid): return
            self.change=None
            self._start_round(p.cue,p.rid,p.grip,link)

    def renew_drive(self,rid,key,seq):
        if type(seq) is not int or not 0 < seq <= 2**53-1: raise ValueError("无效的按住序号")
        with self.cv:
            self._expire_drive()
            p=self.change
            if p and (rid,key)==(p.rid,p.grip.key):
                if seq<=p.grip.seq:return False
                p.grip.seq=seq;p.grip.until=time.monotonic()+LEASE_SECONDS
                self._advance_change()
                return self.change is p or self.active==rid
            g=self.grip
            if g and self.mode=="real" and self._handset_changed(self._robot_frame()):
                self._end_drive(HANDSET_TAKEOVER)
            if (rid!=self.active or not g or g.key!=key or g.ended or self.stop_flag.is_set()
                    or not self._available() or self.state["halted"] or seq<=g.seq):
                return False
            g.seq=seq; g.until=time.monotonic()+LEASE_SECONDS
            atomic(self.case/"drive-lease.json",dict(id=rid,seq=seq,until=g.until))
            self.cv.notify_all()
            return True

    def release_drive(self,rid,key,cause=None):
        with self.cv:
            if self.change and (rid,key)==(self.change.rid,self.change.grip.key):
                p=self.change
                self._drop_change()
                if isinstance(cause,str) and cause in NORMAL_RELEASES and self.active in (None,p.previous):
                    self.unstarted_key=(rid,key,p.previous,min(p.grip.until,p.deadline))
                return True
            if rid!=self.active or not self.grip or self.grip.key!=key: return False
            self._expire_drive()
            self._end_drive("release",input_cause=cause if isinstance(cause,str) and cause in INPUT_CAUSES else None)
            return True

    def _released_input(self):
        return bool(self.grip and self.grip.ended=="release" and
                    self.state["current"].get("input_cause") in NORMAL_RELEASES and not self.change)

    def submit_from_panel(self,session,cue,rid,*,previous=None,walk_ticket=None,**kwargs):
        with self.cv:
            if getattr(self, "calibrating", False): raise Unavailable(center.NOT_IDLE)
            if not session or session!=self.state["session"]: raise Unavailable("连接已更新，请重新点选动作")
            version=self.state.get("walking_revision",0)
            def permit_press():
                if cue not in DIRECTIONS: return
                if self.state.get("walking_mode")!="open":
                    if previous is not None: self._require_center(session)
                    return
                # Startup is a panel policy; a later explicit unlock is per panel.
                if self.walk_ticket is not None and walk_ticket!=self.walk_ticket:
                    raise Unavailable("请先在本控制页解锁临时设置")
                link=self._robot_frame() if self.mode=="real" else {}
                if (self.walk_stamp is None or self.walk_stamp!=self._walking_stamp(link)
                        or self.mode=="real" and link.get("manual_open_walk") is not True):
                    raise Unavailable(center.EXPIRED)
                # Reserved direction changes may dispatch on the next grip renewal.
                self.open_grips.append(rid)
            if cue not in DIRECTIONS and self.state.get("face_busy"): raise Unavailable("表情播放中，请稍后再试。")
            if previous is not None:
                if rid in self.seen:
                    if self.seen[rid]!=cue: raise ValueError("请求编号已用于其他动作")
                    return False
                permit_press()
                return self._reserve_direction(previous,cue,rid,kwargs.get("grip"))
            # The transport has one command slot. Serialize only its dispatch/UP
            # receipt, never the physical playback or a standstill observation.
            # A DOWN gets no positive lease before its HTTP response: a late UP
            # therefore cannot revive it. Never cross a new session or takeover.
            if self.active and (self._released_input() or
                    (cue in DIRECTIONS and self.state["current"]["cue"] in PRESETS)):
                prior=self.active
                peer,gen=self.press_pc2,self.press_generation
                self.cv.wait_for(lambda:self.active!=prior or self.state["halted"] or self.closing.is_set(),2.)
                link=self._robot_frame() if self.mode=="real" else {}
                if (self.active or self.state["current"].get("id")!=prior or self.state["session"]!=session or self.change or
                        (peer,gen)!=(link.get("pc2_session"),link.get("handset_generation"))):
                    raise Unavailable("执行端暂不可用")
            if self.state.get("walking_revision",0)!=version: raise Unavailable(center.EXPIRED)
            permit_press()
            return self.submit(cue,rid,panel=True,**kwargs)

    def _check_dance(self, cue, link):
        if not self.pc2_client or self.environment != "production" or self.mode != "real":
            raise Unavailable("舞蹈需要连接现场机器人。")
        if self.state["walking_mode"] != "open":
            raise Unavailable("原厂舞蹈仅限人工 · 不限区行走模式。")
        if (cue not in available_dances(link) or not self._robot_status(link)[2]
                or link.get("free_body_idle") is not True):
            raise Unavailable("舞蹈不可用或机身未空闲。")

    def _open_action(self, link, panel):
        # Only a direct button press with a fresh, explicitly uncalibrated frame.
        # Missing telemetry is not the same as a robot without a saved center.
        frame = self.arena_frame(self.state["session"])
        if frame["pose"]:
            return False
        if not (panel and frame.get("needs_center") and self.state["walking_mode"] == "open"):
            raise Unavailable(center.NEEDS_CENTER)
        if self.walk_stamp != self._walking_stamp(link):
            raise Unavailable(center.EXPIRED)
        if self.mode == "real" and link.get("manual_open_action") is not True:
            raise Unavailable("请更新接收器后再使用未标定的手动动作")
        return True

    def submit(self,cue,rid,*,grip=None,origin=None,panel=False):
        if (cue not in ACTIONS and cue not in DANCES) or not re.fullmatch("[a-f0-9]{32}",rid): raise ValueError("无效的互动请求")
        if ((cue in DIRECTIONS) != (grip is not None)
                or grip is not None and (not isinstance(grip,str) or not re.fullmatch("[a-f0-9]{32}",grip))):
            raise ValueError("方向键需要按住；手势只需点按")
        with self.cv:
            if getattr(self, "calibrating", False): raise Unavailable(center.NOT_IDLE)
            if rid in self.seen:
                if self.seen[rid] != cue: raise Unavailable("该互动编号已用于另一种刺激")
                return False
            link=self._robot_frame() if self.mode=="real" and self.simroot else {}
            if origin is not None and self._suggestion_key(cue, link) != origin:
                raise Unavailable("连接已更新，请重新请求")
            if (cue not in DIRECTIONS and self.state.get("face_busy")) or not self._available(link) or self.active or self.change or self.state["halted"]:
                raise Unavailable("执行端未就绪、正在执行，或已停止")
            if cue in DANCES:
                if not panel or origin is not None:
                    raise Unavailable("请在控制页点选原厂舞蹈")
                self._check_dance(cue, link)
            elif self.environment=="production" and cue not in (*DIRECTIONS,*PRESETS):
                raise Unavailable("不在展台动作目录")
            if self.mode=="real" and cue in PRESETS and not self._robot_status(link)[2]:
                raise Unavailable("机器人尚未准备好播放肢体动作")
            open_action = False
            if cue in PRESETS or cue in DANCES:
                open_action = self._open_action(link, panel and origin is None)
            if cue in DIRECTIONS and not (panel and rid in self.open_grips and self.state.get("walking_mode")=="open"):
                self._require_center(self.state["session"])
            self._start_round(cue,rid,Grip(grip,time.monotonic()+LEASE_SECONDS,panel=panel) if grip is not None else None,link,
                              open_action=open_action)
            return True

    def _start_round(self,cue,rid,grip,link,*,open_action=False):
        self._forget_suggestion()
        self.last_direction=self.issued_change=self.unstarted_key=None
        self.press_generation=link.get("handset_generation");self.press_pc2=link.get("pc2_session")
        self.seen[rid]=cue;self.active=rid;self.stop_flag.clear();self.last_use=time.monotonic()
        self.grip=grip;self.case=self.simroot/"requests"/rid;self.case.mkdir()
        if grip and grip.seq: atomic(self.case/"drive-lease.json",dict(id=rid,seq=grip.seq,until=grip.until))
        self.state["current"]=dict(id=rid,cue=cue,phase="stimulus",frames=[],decoded=None,feedback=None)
        self._event("stimulus",rid,cue=cue,session=self.state["session"])
        self.worker=threading.Thread(target=self._interact,args=(rid,cue,self.case,self.simroot,open_action),daemon=True)
        self.worker.start()

    def stop(self):
        with self.cv:
            self._restore_boundary()
            self._drop_change(); self.last_direction=None
            self._forget_suggestion()
            self.state["halted"]=True
            self.stop_flag.set()
            rid=self.active
            if rid and self.state["current"]["phase"] in ("stimulus","decoded","sent","measured","stopping"):
                (self.case/self.stop_marker).touch()
                self.state["current"]["phase"]="stopping"
            else:
                rid=None
            self._event("stop",rid,halted=True)
            return rid

    def resume(self):
        with self.cv:
            if self.active or not self._available(): raise Unavailable("请等待执行端就绪并确认停稳")
            self.state["halted"]=False; self._event("system",halted=False)

    def _interact(self,rid,cue,case,root,open_action=False):
        dispatched=False
        def cancelled():
            with self.cv:
                self._expire_drive()
                voice = self.spoken_round
                if voice and voice[0] == rid and (voice[1].disconnected.is_set() or time.monotonic() >= voice[1].until):
                    return True
                return self.stop_flag.is_set() or bool(self.grip and self.grip.ended)
        def frame(sample):
            with self.cv:
                if cancelled(): raise InterruptedError()
                self.state["current"]["frames"].append(sample)
                self._event("activity",rid,**sample)
        try:
            decoded,details,trace=observe_action(self.brain,self.decoder,cue,on_frame=frame,cancelled=cancelled)
            with self.cv:
                # Delayed press/ACK or release overtaking it can never wake a moving body.
                while self.grip and not self.grip.seq and not cancelled():
                    self.cv.wait(max(0.,self.grip.until-time.monotonic()))
                if cancelled(): raise InterruptedError()
                cur=self.state["current"]
                cur.update(decoded=decoded,phase="decoded",symbols=details["symbols"])
                self._event("decoded",rid,decoded=decoded,**details)
                if decoded!=cue or not qualified(decoded,details):
                    self._finish(rid,"held","这次输入没有形成与请求一致的信号，没有发送动作。");return
                link=self._robot_frame() if self.mode=="real" else {}
                if self.pc2_client and (not self.press_pc2 or self.press_pc2!=link.get("pc2_session")):
                    raise Unavailable("无线连接已变化，请重新点选动作")
                if self._handset_changed(link):
                    self._finish(rid,"yielded","手柄已接管，本次未发出动作。",end=HANDSET_TAKEOVER,stopped=False);return
                if not self._available(link): raise Unavailable("执行端已离线，未发送动作")
                if self.mode=="real" and decoded in PRESETS and not self._robot_status(link)[2]:
                    raise Unavailable("控制源已变更，没有发送预设动作")
                decision=dict(schema="malecns.live-decision.v2",session=self.state["session"],request_id=rid,
                              decoded=decoded,intent=intent_for(decoded),**details,
                              graph_sha256=self.brain.graph_hash,created_mono=time.monotonic(),activity=trace)
                if getattr(self, "free_round", None) == rid:
                    if not self._free_body_idle(link):
                        self._finish(rid,"not_started","机身尚未空闲，本次没有发送。",end="body_busy",stopped=False)
                        return
                    decision["autonomous"] = True
                if self.agent_drive and self.agent_drive.rid == rid:
                    self._tick_agent_drive(renew=False)
                    if cancelled(): raise InterruptedError()
                    self.agent_drive.sent_at = time.monotonic()
                    if self.agent_drive.prepare_required: decision["agent_prepare"] = True
                if self.grip:
                    decision["control"]="hold"
                    if self.grip.panel: decision["panel_hold"]=True
                    if (self.state.get("walking_mode")=="open" and rid in self.open_grips and
                            not self.agent_drive and not decision.get("autonomous") and
                            self.walk_stamp==self._walking_stamp(link)):
                        decision["manual_open_walk"]=True
                if open_action:
                    if decision.get("autonomous") or not self._open_action(link, panel=True):
                        raise Unavailable(center.EXPIRED)
                    decision["manual_open_action"] = True
                if decoded in DANCES:
                    self._check_dance(decoded, link)
                if self.mode=="real": decision["handset_generation"]=self.press_generation
                if self.pc2_client: decision["pc2_session"]=self.press_pc2
                atomic(case/"decision.json",decision)
                atomic(root/"next.json",dict(session=self.state["session"],request_id=rid))
                dispatched=True;cur["phase"]="sent"
                self._event("dispatched",rid,intent=decision["intent"],session=decision["session"])
                label = DANCES[decoded].label if decoded in DANCES else ACTIONS[decoded]["label"]
                self._message(rid,f"收到啦！我把「{label}」的信号传给机器人了。")
            self._await_feedback(rid,case,root,decoded)
        except InterruptedError:
            with self.cv:
                end=self.grip.ended if self.grip and not self.stop_flag.is_set() else None
                if end==HANDSET_TAKEOVER or (self.mode=="real" and self._handset_changed(self._robot_frame())):
                    self._finish(rid,"yielded","手柄已接管，本次未发出动作。",end=HANDSET_TAKEOVER,stopped=False)
                else: self._finish(rid,"cancelled","按住已结束，未发送动作。" if end else "这次刺激已停止，未发送动作。",end=end)
        except Exception as e:
            with self.cv:
                if dispatched:
                    (case/self.stop_marker).touch(); (root/"shutdown").touch()
                    # Seal this failed round and retire its worker. A paired kiosk
                    # admits a NEW press only after the next PC2 session reports ready
                    # (idle player, standing and fresh odometry). Never unlatch manual Stop.
                    if not self.pc2_client: self.state["halted"]=True
                    self._sim_status("closing" if self.proc and self.proc.poll() is None else "error","动作反馈未确认，需要重新连接")
                self._finish(rid,"failed",str(e),**({"end":"link_lost"} if isinstance(e,WirelessOutcomeUnknown) else {}))
        finally:
            with self.cv:
                cur=self.state["current"]
                ordinary=(self.grip and self.grip.ended=="release" and cur.get("input_cause") in NORMAL_RELEASES
                          and (cur.get("result") or {}).get("end")!="arena_boundary"
                          and cur["phase"] in ("released","neutral","completed","cancelled","stopped") and not self.stop_flag.is_set())
                if ordinary:
                    self.last_direction=(rid,self.grip.key,self.state["session"],self.press_generation,self.press_pc2,
                                         time.monotonic()+SWITCH_WINDOW)
                else: self._drop_change()
                self.spoken_round=self.agent_drive=None
                self.active=None; self.case=None; self.grip=None; self.press_generation=self.press_pc2=None; self.last_use=time.monotonic()
                self._advance_change()
                self.cv.notify_all()

    def _await_feedback(self,rid,case,root,decoded):
        deadline=time.monotonic() + (DANCE_LIMIT+15 if decoded in DANCES else 47)
        last=None
        # The monitor may reap this worker concurrently, but cannot replace a live round.
        proc=self.proc
        while not (case/"done.json").is_file():
            gone=proc is None or proc.poll() is not None
            if gone and (case/"done.json").is_file(): break  # Published between the path check and exit.
            if gone and self.pc2_client and self.press_pc2 and (root/"failure.json").exists():
                # Never reconnect control here. This separate authenticated lane
                # can only look up the old, sealed session's terminal receipt.
                peer=self.press_pc2; sid=self.state["session"]
                until=time.monotonic()+8.5
                while not self.closing.is_set() and time.monotonic()<until:
                    d=self.media.request(sid,"receipt",peer=peer,id=rid)
                    if isinstance(d,dict) and (d.get("session"),d.get("request_id"),d.get("target"))==(peer,rid,"real"):
                        atomic(case/"done.json",{**d,"session":sid,"pc2_session":peer,"receipt_recovered":True})
                        break
                    self.closing.wait(.30)
                if (case/"done.json").is_file(): break
                raise WirelessOutcomeUnknown("无线连接中断，未收到本次动作的最终回执。连接恢复后请重新点选。")
            if time.monotonic()>deadline or gone:
                raise RuntimeError("未收到本次动作的终态")
            if (case/"feedback.json").exists():
                msg=load(case/"feedback.json")
                if msg["request_id"]!=rid: raise RuntimeError("动作反馈编号不一致")
                if last!=msg["t"]:
                    last=msg["t"]
                    with self.cv:
                        cur=self.state["current"]; cur["feedback"]=msg
                        if msg.get("drive_end")==HEADING_GUARD:
                            if not self.grip or decoded not in ("forward","backward") or not heading_tripped(msg.get("trip_yaw_rad")):
                                raise RuntimeError("本次偏航保护反馈无效")
                            if not self.stop_flag.is_set():
                                self._end_drive(HEADING_GUARD)  # revoke the held input while braking
                        if msg.get("drive_end") in (TURN_STALLED,LINEAR_STALLED):
                            if decoded not in DIRECTIONS or msg["drive_end"]!=stall_reason(decoded) or not self.grip:
                                raise RuntimeError("本次方向收步反馈无效")
                            if not self.stop_flag.is_set(): self._end_drive(msg["drive_end"])
                        self._tick_agent_drive(renew=False)
                        if self.grip and not self.grip.ended and not self.stop_flag.is_set():
                            deadline=time.monotonic()+47  # only fresh bridge feedback extends supervision
                        moved=(msg.get("measured",False) if self.mode=="real" or decoded in PRESETS else
                               self._arc_moved(decoded,msg.get("body_forward_m",0.),msg["yaw_deg"]) if decoded in CHORDS else
                               msg["forward_m"]>.015 if decoded=="forward" else
                               msg["forward_m"]<-.015 if decoded=="backward" else
                               msg["yaw_deg"]>2 if decoded=="left" else
                               msg["yaw_deg"]< -2 if decoded=="right" else False)
                        if moved:
                            if decoded in DIRECTIONS:
                                cur["movement_seen"] = True
                            if cur["phase"]=="sent": cur["phase"]="measured"
                        self._event("feedback",rid,phase=cur["phase"],**{k:v for k,v in msg.items() if k!="request_id"})
            time.sleep(.06)
        done=load(case/"done.json")
        if done["request_id"]!=rid: raise RuntimeError("动作终态编号不一致")
        with self.cv:
            if self.mode=="real":
                if (done.get("target")!="real" or done.get("session")!=self.state["session"]
                        or (self.pc2_client and done.get("pc2_session")!=self.press_pc2)):
                    raise RuntimeError("真机回执场次不匹配")
                phase=done["phase"]
                if (getattr(self,"free_round",None)==rid and decoded in PRESETS and phase=="completed"
                        and done.get("end")=="preset_played" and done.get("stopped") is False):
                    self._finish(rid,phase,done["message"],end="preset_played",stopped=False);return
                if phase=="neutral":
                    self._neutral_result(rid,done)
                    return
                if phase=="yielded":
                    gen=done.get("handset_generation")
                    if (done.get("end")!=HANDSET_TAKEOVER or done.get("stopped") is not False
                            or type(gen) is not int or self.press_generation is None or gen<=self.press_generation):
                        raise RuntimeError("无效的手柄接管回执")
                    self._end_drive(HANDSET_TAKEOVER)
                    self._finish(rid,phase,done["message"],end=HANDSET_TAKEOVER,stopped=False,handset_generation=gen)
                    return
                if done.get("end")=="arena_boundary":
                    if (phase not in ("cancelled","not_started") or done.get("stopped") is not False
                            or not (decoded in DIRECTIONS or decoded in PRESETS or decoded in DANCES)):
                        raise RuntimeError("活动区回执不匹配")
                    self._end_drive("arena_boundary")
                    self._finish(rid,phase,done["message"],end="arena_boundary",stopped=False)
                    return
                if decoded in DANCES and phase not in ("cancelled","failed"):
                    expected = {"not_started":("dance_rejected",False), "accepted":("dance_accepted",False),
                                "completed":("dance_played",True)}
                    if (phase not in expected or done.get("end") != expected[phase][0]
                            or done.get("stopped") is not expected[phase][1]):
                        raise RuntimeError("舞蹈回执不匹配")
                    self._finish(rid,phase,done["message"],end=done["end"],stopped=done["stopped"])
                    return
                if phase in ("released","accepted","not_started"):
                    finish=done.get("end")
                    if (getattr(self,"free_round",None)==rid and phase=="not_started"
                            and finish=="body_busy" and done.get("stopped") is False):
                        self._finish(rid,phase,done["message"],end=finish,stopped=False);return
                    allowed=({"released":{"release"},"not_started":{"no_gait"}} if decoded in DIRECTIONS else
                             {"accepted":{"preset_accepted"},"not_started":{"preset_rejected"}} if decoded in PRESETS else {})
                    if (self.environment!="production" or finish not in allowed.get(phase,()) or done.get("stopped") is not False
                            or (phase=="released" and (not self.grip or self.grip.ended!="release"))):
                        raise RuntimeError("动作指令回执不匹配")
                    if phase=="released" and auto_right(decoded,getattr(self,"free_round",None)==rid):
                        phase,end,msg=right_turn_result(None)  # An older receiver only acknowledged neutral input.
                        self._finish(rid,phase,msg,end=end,stopped=False);return
                    if phase=="released" and getattr(self,"free_round",None)==rid and done.get("measured") is not True:
                        self._finish(rid,"not_started","未观测到所请求方向的移动。",end="no_gait",stopped=False);return
                    self._finish(rid,phase,done["message"],end=finish,stopped=False,
                                 **({"measured":done.get("measured") is True} if phase=="released" else {}))
                    return
                if phase=="failed": raise RuntimeError(done["message"])
                if phase not in ("completed","stopped","cancelled") or (phase!="cancelled" and done.get("stopped") is not True):
                    raise RuntimeError("真机未确认停稳")
                if auto_right(decoded,getattr(self,"free_round",None)==rid) and phase in ("completed","stopped") and (
                        phase=="completed" or done.get("end") in ("turn_target_reached","turn_target_missed")):
                    angle=done.get("yaw_deg")
                    verdict,end,msg=right_turn_result(angle)
                    if verdict=="completed" and (phase!="completed" or done.get("end")!="turn_target_reached"):
                        verdict,end,msg=right_turn_result(None)  # Never promote a stopped or contradictory receipt.
                    self._finish(rid,verdict,msg,end=end,stopped=True,
                                 **({"yaw_deg":angle} if end!="turn_unverified" else {}),
                                 **({"receipt_recovered":True} if done.get("receipt_recovered") else {}));return
                self._finish(rid,phase,done["message"],stopped=done.get("stopped",False),end=done.get("end"),
                             **({"receipt_recovered":True} if done.get("receipt_recovered") else {}))
                return
            if (not done["started"] and self.grip and not self.stop_flag.is_set()
                    and done.get("drive_end") in ("release","expired")):
                if getattr(self,"free_round",None)==rid:
                    self._finish(rid,"not_started","本次没有起步。",end="no_gait",stopped=False);return
                self._finish(rid,"cancelled","按住已结束，未发送运动指令。",end=done["drive_end"]); return
            if not done["started"] and self.stop_flag.is_set():
                self._finish(rid,"cancelled","这次动作在发出前已停止。"); return
            if decoded in PRESETS:
                self._preset_result(rid,case,decoded,done)
                return
            if not (case/"base-feedback.json").is_file(): raise RuntimeError("缺少本次仿真身体反馈")
            body=load(case/"base-feedback.json")
            if body.get("request_id")!=rid: raise RuntimeError("动作身体回执编号不一致")
            interrupted=(body["interrupted"] or
                         (self.grip and body.get("drive_end") in ("release","expired")))
            if self.stop_flag.is_set() and interrupted and (body["final_stop"] or not body["sent_motion"]):
                self._finish(rid,"stopped","仿真里程计与运控已确认停稳。" if body["final_stop"]
                             else "停止已生效，本次没有发出运动指令。",stopped=body["final_stop"]);return
            if decoded in DIRECTIONS:
                self._drive_result(rid,decoded,done,body)
                return
            rows=body["actions"]
            if (done["exit_code"]!=0 or body["failure"] or not body["final_stop"] or len(rows)!=1
                    or rows[0]["skill"]!=BASE[decoded]["skill"] or not rows[0]["passed"] or not rows[0]["stopped"]):
                raise RuntimeError("仿真未确认动作完成："+str(body.get("failure") or "无终态"))
            r=rows[0]; forward=r["forward_m"]; yaw=math.degrees(r["yaw_rad"])
            summary=f"我保持静止，停稳观测期间平面漂移 {math.hypot(forward,r['lateral_m'])*1000:.1f} 毫米。"
            self._finish(rid,"completed",summary,forward_m=forward,yaw_deg=yaw,stopped=True)

    @staticmethod
    def _arc_moved(key,distance,yaw_deg):
        linear,turn=CHORDS[key]
        return (distance if linear=="forward" else -distance)>.015 and (yaw_deg if turn=="left" else -yaw_deg)>2

    def _drive_result(self,rid,key,done,body):
        end=body.get("drive_end")
        if (end=="arena_boundary" and done["exit_code"]==0 and not body["failure"] and
                body.get("request_id")==rid and (not body["sent_motion"] or body["final_stop"])):
            self._end_drive(end)
            self._finish(rid,"cancelled" if body["sent_motion"] else "not_started",
                         "已到活动区边界，请松开方向键",end=end,stopped=bool(body["sent_motion"]));return
        if body.get("drive_end")=="direction_change" and done["exit_code"]==0 and not body["failure"]:
            self._neutral_result(rid,body);return
        if (end=="release" and body.get("input_released") is True and done["exit_code"]==0 and not body["failure"]
                and body["request_id"]==rid and self.grip and self.grip.ended=="release"):
            if auto_right(key,getattr(self,"free_round",None)==rid):
                phase,reason,msg=right_turn_result(None)
                self._finish(rid,phase,msg,end=reason,stopped=False);return
            if getattr(self,"free_round",None)==rid:
                rows=body["actions"]
                if not body["sent_motion"] or len(rows)!=1:
                    self._finish(rid,"not_started","本次未确认起步。",end="no_gait",stopped=False);return
                row,=rows
                f,angle=row["forward_m"],math.degrees(row["yaw_rad"])
                if row["skill"]!=BASE[key]["skill"] or not all(map(math.isfinite,(f,angle))):
                    raise RuntimeError("无效的本轮移动记录")
                signed={"forward":f,"backward":-f,"left":angle,"right":-angle}[key]
                if signed <= (.015 if key in ("forward","backward") else 2.):
                    self._finish(rid,"not_started","未观测到所请求方向的移动。",end="no_gait",stopped=False);return
                self._finish(rid,"released","已观测到本次移动，方向输入已结束。",end=end,
                             measured=True,forward_m=f,yaw_deg=angle,stopped=False);return
            self._finish(rid,"released","方向输入已结束。",end=end,stopped=False);return
        if (done["exit_code"]!=0 or body["failure"] or end not in ("release","expired","gait_transition_rejected",HEADING_GUARD,stall_reason(key))
                or body.get("request_id")!=rid or (body["sent_motion"] and not body["final_stop"])):
            raise RuntimeError("仿真未确认收步："+str(body["failure"] or "缺少停稳反馈"))
        if end==HEADING_GUARD and (key not in ("forward","backward") or done.get("started") is not True
                or body["sent_motion"] is not True or body["final_stop"] is not True
                or not heading_tripped(body.get("trip_yaw_rad"))):
            raise RuntimeError("本次偏航保护缺少有效的里程计证据")
        if end in (TURN_STALLED,LINEAR_STALLED,"gait_transition_rejected") and (not done.get("started") or not body["sent_motion"]):
            raise RuntimeError("缺少本次方向收步的运动记录")
        if not body["sent_motion"]:
            if getattr(self,"free_round",None)==rid:
                self._finish(rid,"not_started","本次没有发出运动指令。",end="no_gait",stopped=False);return
            self._finish(rid,"cancelled","没有发出运动指令。",end=end); return
        row,=body["actions"]
        if row["skill"]!=BASE[key]["skill"] or row["stopped"] is not True:
            raise RuntimeError("方向或停稳回执不匹配")
        f,side,yaw=row["forward_m"],row["lateral_m"],math.degrees(row["yaw_rad"])
        if not all(math.isfinite(x) for x in (f,side,yaw)): raise RuntimeError("无效的里程计反馈")
        metrics=dict(end=end,stopped=True,forward_m=f,lateral_m=side,yaw_deg=yaw)
        if end=="gait_transition_rejected":
            self._finish(rid,"stopped","运控未接受本次步态切换，仿真已停稳。",**metrics);return
        if end=="release" and auto_right(key,getattr(self,"free_round",None)==rid):
            phase,metrics["end"],msg=right_turn_result(yaw)
            self._finish(rid,phase,msg,**metrics);return
        if end==stall_reason(key):
            self._finish(rid,"stopped","未确认持续移动，仿真已停稳。请松开方向键。",**metrics); return
        if end==HEADING_GUARD:
            self._finish(rid,"stopped","偏航保护已收步，运控和里程计已确认停稳。",
                         **metrics,trip_yaw_rad=body["trip_yaw_rad"]); return
        if end=="expired":
            # A short stride may sway the other way during braking. A lost grip is
            # not a successful direction claim, and is not loss of the simulator.
            self._finish(rid,"stopped","按住信号已中断，仿真已确认停稳。",**metrics); return
        if key in CHORDS:
            distance=row["body_forward_m"]
            if not math.isfinite(distance): raise RuntimeError("无效的弧线里程计反馈")
            moved=self._arc_moved(key,distance,yaw)
            self._finish(rid,"completed" if moved else "stopped",
                         "里程计已确认弧线移动和停稳。" if moved else "仿真已停稳，未确认两个方向的位移。",
                         body_forward_m=distance,**metrics)
            return
        signed={"forward":f,"backward":-f,"left":yaw,"right":-yaw}[key]
        noise=.015 if key in ("forward","backward") else 2.
        if signed < -noise:
            self._finish(rid,"failed","仿真已停稳，但运动方向与读出不一致。",**metrics); return
        if signed<=noise:
            self._finish(rid,"stopped","按住结束，仿真已停稳。",**metrics); return
        self._finish(rid,"completed","里程计已确认运动方向和停稳。",**metrics)

    def _neutral_result(self,rid,receipt):
        if (receipt.get("request_id")!=rid or receipt.get("next_id")!=self.issued_change or not self.issued_change
                or receipt.get("stopped") is not False or not self.grip or self.grip.ended!="release"):
            raise RuntimeError("换向交接回执不匹配")
        self._finish(rid,"neutral","上一方向已回中。",end="direction_change",stopped=False)

    def _preset_result(self,rid,case,key,done):
        if not (case/"preset-feedback.json").is_file():
            raise RuntimeError("缺少预设的关节与播放器回执")
        body=load(case/"preset-feedback.json")
        p=PRESETS[key]
        if (body["request_id"]!=rid or body["key"]!=key or (body["motion"],body["area"])!=(p["motion"],p["area"])
                or body["asset_sha256"]!=p["sha256"] or body["failure"] or done["exit_code"]!=0):
            raise RuntimeError("预设未确认："+str(body.get("failure") or "回执不匹配"))
        if body["outcome"]=="arena_boundary" and body["sent_at"] is None and not body["ack"]:
            self._finish(rid,"not_started",body["arena_message"],end="arena_boundary",stopped=False);return
        if body["outcome"]=="body_busy" and getattr(self,"free_round",None)==rid and body["sent_at"] is None and not body["ack"]:
            self._finish(rid,"not_started","机身尚未空闲，本次没有发送。",end="body_busy",stopped=False);return
        if body["outcome"]=="not_sent" and self.stop_flag.is_set() and body["sent_at"] is None:
            self._finish(rid,"cancelled","已停止。本次预设没有发出。");return
        ack=body["ack"]
        if (body["outcome"]=="played" and getattr(self,"free_round",None)==rid and ack
                and ack.get("request_id")==rid and (ack["code"],ack["state"])==(0,400)
                and body.get("playing_at") is not None and body.get("idle_at") is not None
                and body["sent_at"] <= body["playing_at"] < body["idle_at"]
                and body.get("final_player") and body["final_player"][1]==0):
            self._finish(rid,"completed","本次动作已播放完毕。",end="preset_played",stopped=False);return
        if body["outcome"] in ("accepted","rejected") and ack and ack.get("request_id")==rid:
            if body["outcome"]=="accepted" and (ack["code"],ack["state"])==(0,400):
                self._finish(rid,"accepted","运控已接受本次动作。",end="preset_accepted",stopped=False);return
            if body["outcome"]=="rejected" and ack["code"]!=0:
                self._finish(rid,"not_started","运控未接受本次动作。",end="preset_rejected",stopped=False);return
        if not ack or ack["code"]!=0 or ack["state"]!=400 or not body["settled"]:
            raise RuntimeError("只有服务应答，未获得归稳的身体证据")
        peak=max(body["measured_peak_rad"].values())
        metrics=dict(motion=p["motion"],area=p["area"],joint_peak_rad=peak,
                     pose_error_rad=body["pose_error_rad"],stopped=True)
        if (body["outcome"]=="stopped" and self.stop_flag.is_set() and body["cancel_ack"]
                and body["interrupt_at"] is not None):
            self._finish(rid,"stopped",f"已中断「{p['label']}」；播放器已空闲，关节已停稳。",**metrics)
        elif (body["outcome"]=="completed" and body["playing_at"] is not None and body["matched"]
                and body["idle_at"] is not None and body["joint_readings"]>0):
            self._finish(rid,"completed",f"我做了「{p['label']}」。仿真关节最大位移 {peak:.2f} rad，动作已结束。",**metrics)
        else:
            raise RuntimeError("未确认预设播放、目标关节运动或停止")

    def _finish(self,rid,phase,message,**metrics):
        if self.mode=="real" and phase=="yielded":
            # The terminal can beat the next status tick. Never admit a new press
            # using a still-fresh "ready" snapshot from before this takeover.
            self.rearm_generation=max(self.rearm_generation,metrics.get("handset_generation",(self.press_generation or 0)+1))
            self._refresh_robot_status()
        cur=self.state["current"]
        if cur.get("input_cause"): metrics["input_cause"]=cur["input_cause"]
        if rid==getattr(self,"free_round",None):
            reason=cur.get("operation_exit")
            if reason: metrics["operation_exit"]=reason
            if metrics.get("end")=="arena_boundary":
                message="已到活动区边界，本次自主指令已结束。"
            elif reason and phase in ("cancelled","stopped","not_started") and metrics.get("end") in (None,"expired","release"):
                # Record *why* an autonomous request ended, without inventing a stop
                # acknowledgement or relabeling an interrupted action as completed.
                message=("已交还人工，本次自主指令已结束。" if reason=="manual" else
                         "自主授权已收回，本次指令已结束。")
        cur.update(phase=phase,result=dict(message=message,**metrics))
        self._event("terminal",rid,phase=phase,message=message,**metrics)
        cue = cur.get("decoded")
        event = body_event(cue, phase, metrics, movement_seen=cur.get("movement_seen") is True)
        if event and event["kind"] == "movement":
            end_position = position(self, self.state.get("session"))
            if end_position is not None:
                event["end_position"] = end_position
        self._message(rid, result_line(self.mode, phase, cue, message, metrics,
                                       halted=self.state.get("halted")), robot_event=event)

    def _media_session(self, sid):
        return (self.media is not None and sid and sid == self.state["session"] and
                not self.closing.is_set() and self.proc is not None and self.proc.poll() is None
                and not (self.simroot/"shutdown").exists())

    def audio_session(self):
        # Audio cannot start a robot session and loses its epoch when that session ends.
        with self.cv:
            sid=self.state.get("session")
            return sid if self._media_session(sid) else None

    def real_camera(self, sid):
        with self.cv:
            if not self._media_session(sid): return None
        # Never block the movement lock on camera/TLS or the head-screen service.
        frame = self.media.request(sid, "frame")
        received=time.monotonic()
        with self.cv:
            if frame and self._media_session(sid):
                left=frame[1]-math.ceil((time.monotonic()-received)*1000)
                if left>0: return frame[0],left
            return None

    def _expire_face(self):
        # The four public head-screen clips are each 3 seconds, played once.
        if self.state.get("face_busy") and time.monotonic()>=self.face_until:
            self.state["face_busy"]=False
            self._event("system",face_busy=False)

    def set_speech_language(self, language):
        if language not in ("zh","en"): raise ValueError("unsupported speech language")
        with self.speech_language_lock:
            self.speech_language = language
            if self.media is None: return True
            sid = self.audio_session()
            if not sid and not self.pc2_client: return False
            # Only a preference crosses this lane. It cannot grant capture or move the robot.
            return self.media.request(sid,"language",language=language) is True

    def expression(self, face, sid, language=None):
        with self.cv:
            self._reserve_face(face, sid)
        return self._play_reserved_face(face, sid, language)

    def _reserve_face(self, face, sid):
        if getattr(self, "calibrating", False): raise Unavailable(center.NOT_IDLE)
        if not isinstance(face,str) or face not in FACES: raise ValueError("无效表情")
        if self.state["halted"]:
            raise Unavailable("需现场确认，表情没有发送。")
        if sid!=self.state["session"] or (self.mode=="real" and not self._media_session(sid)):
            raise Unavailable("连接已更新，表情没有发送。请等控制页就绪。")
        if (self.active and not self._released_input()) or self.change or self.state.get("face_busy"):
            raise Unavailable("当前互动尚未结束，请稍后再试。")
        # Reserve before the network call. Keep the gate through playback,
        # including when a delivered command may have lost its acknowledgment.
        self.face_until=math.inf
        self.state["face_busy"]=True
        self._event("system",face_busy=True)

    def _play_reserved_face(self, face, sid, language=None):
        try:
            if self.mode=="dev": return {"status":"preview"}
            receipt=self.media.request(sid,"face",face=face,voice_receipt=True,language=language or self.speech_language)
            accepted=receipt.get("accepted") if isinstance(receipt,dict) else receipt
            with self.cv:
                if not self._media_session(sid) or accepted is not True:
                    raise Unavailable("没收到播放回执，请先看一下机器人头屏。")
            return {"status":"accepted","speech_accepted":isinstance(receipt,dict) and receipt.get("speech_accepted") is True}
        finally:
            with self.cv: self.face_until=time.monotonic()+3.

    def _free_body_idle(self, link):
        if self.mode == "real":
            return link.get("free_body_idle") is True
        try:
            return sim_idle(load(self.simroot/"arena-view.json"), self.state["session"], time.time())
        except (OSError, TypeError, ValueError):
            return False

    def _awaiting_walk_link(self):
        # Only the startup default can be open without a bound link.
        return self.state.get("walking_mode")=="open" and self.walk_stamp is None

    def _walking_stamp(self, link):
        return self.state["session"], link.get("pc2_session"), link.get("handset_generation")

    def _restore_boundary(self, *, notify=True):
        if self.state.get("walking_mode")!="open": return
        self.walk_ticket=self.walk_stamp=None
        self.open_grips.clear()
        self.state.update(walking_mode="bounded",walking_revision=self.state["walking_revision"]+1)
        if notify:
            self._event("system",walking_mode="bounded",walking_revision=self.state["walking_revision"])

    def _require_center(self, session):
        if not self.arena_frame(session)["pose"]:
            raise Unavailable(center.NEEDS_CENTER)

    def set_walking_mode(self, session, version, mode, *, notify=True):
        with self.cv:
            if (not session or session!=self.state["session"] or type(version) is not int or
                    version!=self.state.get("walking_revision",0)):
                raise Unavailable(center.EXPIRED)
            if mode not in ("open","bounded"): raise ValueError("无效行走模式")
            if self.calibrating or self.active or self.change:
                raise Unavailable("请等待当前互动结束")
            if mode=="bounded":
                self._require_center(session)
                self._restore_boundary()
                return {"walking_mode":"bounded"}
            link=self._robot_frame() if self.mode=="real" else {}
            if self.state.get("walking_mode")=="open" or not self._available(link) or self.state["halted"]:
                raise Unavailable("执行端暂不可用")
            if self.mode=="real" and link.get("manual_open_walk") is not True:
                raise Unavailable("接收器不支持自由行走")
            self._forget_suggestion()
            self.last_direction=self.issued_change=self.unstarted_key=None
            self.walk_stamp=self._walking_stamp(link)
            self.walk_ticket=uuid.uuid4().hex
            self.open_grips.clear()
            self.state.update(walking_mode="open",walking_revision=version+1)
            if notify:
                self._event("system",walking_mode="open",walking_revision=version+1)
            return {"walking_mode":"open","walk_ticket":self.walk_ticket}

    def calibrate_origin(self, session):
        with self.cv:
            if not session or session != self.state["session"] or not self.simroot:
                raise Unavailable(center.EXPIRED)
            link = self._robot_frame() if self.mode == "real" else {}
            if not self._available(link) or self.state["halted"]:
                raise Unavailable(center.NOT_READY)
            if self.calibrating or self.active or self.change or self.state.get("face_busy"):
                raise Unavailable(center.NOT_IDLE)
            self.calibrating = True
            try:
                if self.mode == "dev":
                    frame = load(self.simroot / "arena-view.json")
                    now = time.time()
                    if (frame.get("session") != session or frame.get("calibration_version") != 2 or
                            not 0 < (frame.get("raw_until") or 0)-now <= .451):
                        raise Unavailable(center.NOT_READY)
                    if not sim_idle(frame, session, now):
                        raise Unavailable(center.NOT_IDLE)
                    center.save_center(self.simroot / "arena-center.json", session, frame["boot_origin"], frame["raw_pose"])
                else:
                    if not self.pc2_client or not isinstance(link.get("center_frame"), list) or len(link["center_frame"])!=3 or link.get("next_only"):
                        raise Unavailable(center.NOT_READY)
                    if not self._free_body_idle(link):
                        raise Unavailable(center.NOT_IDLE)
                    self._request_board_center(session, link)
                # A still-live map frame may predate this translation. The Agent must
                # not describe it as relative to the new origin while the map refreshes.
                self.agent_pose_valid_after = time.monotonic() + DISPLAY_TTL
                self.last_direction = self.issued_change = self.unstarted_key = None
            except Unavailable:
                raise
            except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
                raise Unavailable(center.NOT_READY) from exc
            finally:
                self.calibrating = False
                self.cv.notify_all()

    def _request_board_center(self, session, link):
        root, rid = self.simroot, uuid.uuid4().hex
        now = time.monotonic()
        atomic(root / "center-request.json", dict(id=rid, session=session, peer=link["pc2_session"],
               generation=link["handset_generation"], frame=link["center_frame"], until=now+.75))
        while time.monotonic() < now+2:
            if session != self.state["session"] or self.closing.is_set():
                break
            try:
                receipt = load(root / "center-reply.json")
            except FileNotFoundError:
                receipt = {}
            if receipt.get("id") == rid:
                if receipt.get("ok") is True:
                    return
                raise Unavailable(center.NOT_IDLE if receipt.get("error") == center.NOT_IDLE else center.NOT_READY)
            self.cv.wait(.04)
        raise Unavailable(center.UNKNOWN)

    def arena_frame(self, sid):
        # A read cannot start a session, extend its idle life, or renew an input.
        with self.cv:
            pose, needs_center = None, False
            if (sid and sid == self.state["session"] and self.simroot and self.proc
                    and self.proc.poll() is None and not self.closing.is_set()
                    and not (self.simroot/"shutdown").exists()):
                if self.mode == "real":
                    report = self._robot_report()
                    ref = report.get("center_frame")
                    if isinstance(ref,list) and len(ref)==3:
                        pose = to_wire(report.get("arena"), time.monotonic())
                        needs_center = report.get("needs_center") is True
                else:
                    # The simulator may run in a Linux VM on Mac. Its monotonic clock
                    # is not the host's: a short UTC deadline fails closed on skew.
                    try:
                        view = load(self.simroot/"arena-view.json")
                        if view["session"] == sid and view.get("calibration_version") == 2:
                            now = time.time()
                            pose = to_wire(view["arena"], now)
                            needs_center = not pose and 0 < (view.get("raw_until") or 0)-now <= .451
                    except (OSError, KeyError, ValueError, TypeError):
                        pass
            return {"session": self.state["session"], "pose": pose, "needs_center": bool(needs_center)}

    def camera(self):
        with self.cv:
            if self.mode=="real" or not self._available(): return None
            p=self.simroot/"frame.png"
            return p.read_bytes() if p.is_file() and time.time()-p.stat().st_mtime<2 else None

    def close(self):
        with self.cv:
            self.closing.set(); self.stop_flag.set()
            if self.case: (self.case/self.stop_marker).touch()
            if self.simroot: (self.simroot/"shutdown").touch()
            worker, proc, root = self.worker, self.proc, self.simroot
            self.cv.notify_all()
        if worker: worker.join(timeout=35)
        if proc:
            try: proc.wait(timeout=20)
            except subprocess.TimeoutExpired: proc.terminate(); proc.wait(timeout=8)
            self._note_reaped(root, proc.returncode)
        self.monitor.join(timeout=2); self.boot.join(timeout=20)
        if self.media: self.media.close()
        if self.stream: self.stream.close()
        self.journal.close()

def msg_without_id(msg):
    return {k:v for k,v in msg.items() if k!="request_id"}
