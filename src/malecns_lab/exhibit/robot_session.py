"""Physical execution adapter. The browser, brain decision and grip lease are shared with dev mode."""
import math
from contextlib import nullcontext
from pathlib import Path
import re
import time

from .arena import ArenaBlocked, chest_forward_xy
from .agent_drive import PREPARE_SECONDS, RightTurnServo, auto_right, fresh_arm, quarter_turn_rate, right_turn_result
from .contract import PRESETS, read_robot_decision
from .dances import DANCES, perform
from .drive import DIRECTIONS, DrivePermit, SWITCH_WINDOW, heading_tripped, stall_reason, switch_ticket
from .live import atomic, load
from .handoff import RoutineWait, ACK_WINDOW, FRESH, HANDSET_TAKEOVER, STILL_FOR, WALK_ENTRY_WINDOW, heading_delta
from .joystick import BodyTravel, DriveStick


# The observed native walk -> stand transition lasted 2.99 s. Allow one bounded
# low-stick bridge for a fresh hold; never extend normal cold-start or ownership deadlines.
REPRESS_WINDOW = 3.5 + WALK_ENTRY_WINDOW


def registration(root):
    reg = load(root/"bridge_registration.json")
    sid = reg["session_id"]
    if (not re.fullmatch("[0-9a-f]{32}", sid) or root.name != "robot-"+sid
            or reg.get("run_id") != root.name or reg.get("target")!="real"
            or reg.get("environment") not in ("production","commissioning")
            or reg.get("mode")!="interactive" or reg.get("simulation_only") is not False):
        raise ValueError("不是实机场次")
    return sid


def result(phase, message, **kwargs):
    return dict(phase=phase, message=message, stopped=phase in ("completed","stopped"), **kwargs)

class HandsetTakeover(Exception):
    """Expected manual preemption, not a robot failure or a stop confirmation."""

class _StopObservation:
    """Read-only tail of a round. A delayed native transition never renews a command."""
    # Give the first confirmed transition room for sensor settling and several MC
    # samples, even when it lands at the end of the original wait. Bounded, once.
    TAIL_SECONDS = 2.

    def __init__(self, deadline, hold):
        self.deadline, self.hold = deadline, hold
        self.returned_at = self.first = self.last = None
        self.span = 0.

    def returned(self, now):
        if self.returned_at is None:
            self.returned_at = now
            self.deadline = max(self.deadline, now + self.TAIL_SECONDS)

    def confirmed(self, now, stamps, quiet):
        if (not quiet or self.returned_at is None or min(stamps)<self.returned_at
                or any(not 0<=now-t<=FRESH for t in stamps)):
            self.first = self.last = None
            self.span = 0.
            return False
        if self.last is None or any(not 0<=t-prev<=FRESH for t,prev in zip(stamps,self.last)):
            self.first = stamps
        self.last = stamps
        # Only the overlapping interval of both actual sample streams counts.
        self.span = max(0., min(stamps)-max(self.first))
        return self.span >= self.hold


class RobotSession:
    def __init__(self, root, sid, link, *, clock=time.monotonic, tx_fence=nullcontext):
        self.root, self.sid, self.link, self.clock = root, sid, link, clock
        self.tx_fence=tx_fence
        self.last_status = self.last_sample = -math.inf
        self.running = True
        self.seen = set()
        self.case = self.permit = None
        self.gate = "standby"
        self.venue=load(root/"bridge_registration.json").get("environment")=="production"
        self.epoch = None
        self.press_generation = None
        self.walk_ticket=None
        self.panel_epoch=None  # only after our own acknowledged preset or ordinary release
        self.last_release=None  # same session / handset, never a runnable request
        self.warm_start=False
        self.reported_ready=False;self.reported_generation=None

    def alive(self):
        return (self.running and not (self.root/"shutdown").exists()
                and -.5 <= time.time()-(self.root/"heartbeat").stat().st_mtime < 1.5)

    def end(self):
        if not self.alive() or (self.case/"stop").exists(): return "stop"
        if self.permit and not self.permit.read(): return self.permit.ended or "expired"
        return None

    def panel_input(self):
        return self.venue and self.panel_epoch==(self.link.rc.epoch,self.link.rc.handset_generation)

    def free_body_idle(self, now):
        link = self.link
        return bool(link.mc and link.odom and all(0 <= now-t <= .20 for t in (link.mc[0], link.odom[0]))
                    and link.mc[1].motion_status.player_state.value == 0 and link.stationary()
                    and now >= getattr(link, "preset_until", math.inf))

    def tick(self):
        self.link.spin()
        now = self.clock()
        gen=self.link.rc.handset_generation
        if now-self.last_status >= .18 or (self.reported_ready and gen!=self.reported_generation):
            panel_idle=self.case is None and self.panel_input()
            player = getattr(self.link, "dance_player", None)
            dances = player.poll(now) if self.venue and player else []
            why = self.link.reason(idle=self.case is None and not panel_idle,
                                   gate="panel_input" if panel_idle else self.gate)
            standing_ready=self.case is None and not why
            next_only=None
            if self.case is None and self.walk_ticket:
                if self._warm_allowed() and why:
                    next_only=self.walk_ticket[0];why=None
                else: self.walk_ticket=None
            if self.epoch is not None and self.epoch != self.link.rc.epoch:
                why = "手柄或运控状态已变更，本次按住已结束"
            atomic(self.root/"link.json",dict(mode="real",session=self.sid,t=now,ready=not why,
                   reason=why,free_wait=isinstance(why,RoutineWait),handset_generation=gen,
                   free_body_idle=standing_ready and not why and self.free_body_idle(now),
                   dances=dances, prepared_hold=True, panel_turn_handoff=True, center_calibration=True, manual_open_walk=True, manual_open_action=True,
                   arena_identity=(getattr(getattr(self.link,"wire_profile",None),"arena_identity",None)
                                   if getattr(self.link,"profile_ok",False) else None),
                   next_only=next_only, direction_transfer=True,
                   presets_ready=standing_ready and not why and (self.venue or self.link.owns())))
            self.reported_ready,self.reported_generation=not why,gen
            self.last_status = now

    def feedback(self, measured, **metrics):
        now = self.clock()
        if now-self.last_sample >= .1:
            atomic(self.case/"feedback.json",dict(request_id=self.case.name,t=now,measured=measured,**metrics))
            self.last_sample=now

    def guard(self, idle=False):
        self.check_handset()
        why=self.link.reason(idle=idle,gate=self.gate)
        if self.epoch is not None and self.epoch != self.link.rc.epoch:
            why=(why or "手柄或运控状态已变更")+"；本次不会重新启动"
        if why: self.reject(why,idle=idle)

    def check_handset(self):
        if self.press_generation is not None and self.link.rc.handset_generation != self.press_generation:
            raise HandsetTakeover()

    def reject(self, why, *, idle=False, observation=None):
        atomic(self.case/"guard-rejection.json",dict(request_id=self.case.name, gate=self.gate,
               idle=idle, t=self.clock(), reason=why, frame=self.link.rejection_frame(),
               **({"settle":observation} if observation is not None else {})))
        raise RuntimeError(why)

    def before_send(self, d):
        self.check_handset()
        if self.end(): raise InterruptedError()
        if not 0 <= self.clock()-d["created_mono"] < 5: raise RuntimeError("动作决定已过期")
        if self.warm_start:
            if not self._warm_allowed() or self.walk_ticket[0]!=self.case.name:
                self.reject("换向时的行走反馈已变化")
            self.guard()
        else: self.guard(idle=self.gate!="panel_input")

    def _healthy_gait(self):
        now=self.clock()
        return (self.link.registered and self.link.owns() and self.link.mc and self.link.odom and
                all(0<=now-t<=.20 for t in (self.link.mc[0],self.link.odom[0])) and
                (self.link.moving_confirmed() or self.link.entering_walk()) and
                self.link.reason(idle=False,gate="drive_start") is None)

    def _warm_allowed(self):
        w=self.walk_ticket
        return (w and self.clock()<w[3] and w[1:3]==(self.link.rc.epoch,self.link.rc.handset_generation)
                and self.alive() and self._healthy_gait())

    def register(self, d):
        # The official example falls back to ENABLE only after an explicit ADD rejection.
        # Never replay a timed-out service request.
        ops=self.link.Op
        attempts=(ops.INPUTACTION_ENABLE,) if self.link.registered else (ops.INPUTACTION_ADD,ops.INPUTACTION_ENABLE)
        for op in attempts:
            with self.tx_fence():
                self.before_send(d)
                future=self.link.registration(op)
            deadline=self.clock()+1.2
            while not future.done() and self.clock()<deadline:
                self.tick()
            if not future.done(): raise RuntimeError("真机控制源应答超时")
            if future.result().response.header.code==0:
                self.link.registered=True
                self.check_handset()
                return
        raise RuntimeError("真机未接受此控制源")

    def may_stop_own_command(self):
        return (self.press_generation == self.link.rc.handset_generation and
                self.epoch == self.link.rc.epoch and self.link.can_brake())

    def publish_held(self,forward,turn):
        with self.tx_fence():
            self.check_handset()
            if self.end(): return False
            applied=self.link.velocity(forward,turn)
            return (forward,turn) if applied is None else applied

    def drive(self, key, d):
        self.before_send(d)
        if d.get("autonomous") is True and not self.free_body_idle(self.clock()):
            return result("not_started","自由模式未收到空闲反馈，本次没有发送。",end="body_busy")
        if d.get("autonomous") is True:
            # Registration only involved the SDK control source; no velocity can be
            # sent until the operator host explicitly arms this freshly observed round.
            grant=self.case/"agent-arm.json"
            while True:
                if (d.get("agent_prepare") is not True or self.end()
                        or self.clock()-d["created_mono"]>=PREPARE_SECONDS):
                    return result("not_started","未收到本轮起步确认。",end="no_gait")
                self.check_handset()
                if not self.free_body_idle(self.clock()):
                    return result("not_started","机身尚未空闲。",end="body_busy")
                if grant.is_file():
                    if not fresh_arm(load(grant),self.case.name,self.clock()):
                        return result("not_started","本轮起步确认已过期。",end="no_gait")
                    break
                self.feedback(False,gate="prepared",yaw_deg=0.,nonzero_sent=0)
                self.tick()
            self.before_send(d)
        panel = self.venue and d.get("panel_hold") is True and not d.get("autonomous")
        attitude0,xy0=self.link.odom[3:5]
        try:
            stick=DriveStick(key,self.link.mc[1],panel=panel)
            axis=chest_forward_xy(attitude0) if stick.straight or stick.arc else None
            forward,_,turn=stick.target(self.clock(),self.link.mc,self.link.odom[0],False,0.,0.,claim=True)
        except ValueError as exc: self.reject(str(exc))
        servo=RightTurnServo() if auto_right(key,d.get("autonomous")) else None
        stalled=stall_reason(key)
        previous_yaw=yaw=0.
        path=BodyTravel(xy0)
        def travel():
            nonlocal previous_yaw,yaw
            pose=self.link.odom
            angle=heading_delta(attitude0,pose[3])
            yaw+=math.remainder(angle-previous_yaw, math.tau)
            previous_yaw=angle
            if stick.arc: return path.sample(pose[4],chest_forward_xy(pose[3]))
            if axis is None: return 0.
            return sum((v-p)*a for v,p,a in zip(pose[4],xy0,axis))
        frame=self.link.mc[0]; first=self.clock(); limit=first+ACK_WINDOW
        released,self.last_release=self.last_release,None
        repeat=(self.panel_input() and released is not None and released[:2]==(self.epoch,self.press_generation)
                and 0 <= first-released[2] <= REPRESS_WINDOW and self.link.owns())
        return_seen=False; last_bridge_frame=None
        entry_until=first+WALK_ENTRY_WINDOW
        offered_during_playback=self.panel_input() and self.link.mc[1].motion_status.player_state.value in (1,2)
        end=None; measured=False; saw_entry=False; sent=0; zero_sent=False
        if self.end(): raise InterruptedError()
        try:
            # DDS arbitration needs a nonzero command. Only the visitor's live, decoded
            # direction may supply it. Never probe at startup or retry against the RC.
            if not self.publish_held(forward,turn): raise InterruptedError()
            self.walk_ticket=None;self.warm_start=False
            sent+=1
            self.gate="panel_input" if self.panel_input() else "await_owner"
            while True:
                self.tick()
                self.check_handset()
                end=end or self.end()
                if self.venue and end=="release": break
                if self.clock() >= limit:
                    if offered_during_playback:
                        self.guard()
                        return result("not_started","运控未确认起步。",end="no_gait")
                    self.reject("首条指令未收到本场控制源确认，本次不重发")
                if self.link.mc and self.link.mc[0] > frame and self.link.owns():
                    self.gate="drive_start"
                    break
                self.guard()   # listen only; not seeing our name is not permission to keep sending
            while True:
                end=end or self.end()
                if end: self.gate="drive_settle"
                if self.venue and end=="release": break
                # A preset can still own the physical player. Offer only the initial
                # leased input; no ramp until the MC actually reports a running gait.
                if (offered_during_playback and self.gate in ("panel_input","drive_start") and not saw_entry and not end
                        and self.link.mc and self.link.mc[1].motion_status.player_state.value in (1,2)):
                    self.gate="panel_input";self.guard()
                    if self.clock()-first>=WALK_ENTRY_WINDOW:
                        return result("not_started","运控未确认起步。",end="no_gait")
                    self.tick();continue
                if self.gate=="panel_input" and not end: self.gate="drive_start"
                if servo and servo.coast is not None and not self.link.moving_confirmed():
                    # Native gait has already ended during the observation. Never
                    # restart it to correct an error; confirm or reject the final yaw.
                    end="release"; self.gate="drive_settle"; break
                self.guard()
                progress=travel()
                displaced=stick.measured(progress,yaw)
                if stick.straight and heading_tripped(yaw):
                    self.reject("检测到偏航，已停止发送速度")
                walking=self.gate=="drive"
                if panel and self.gate=="drive_start":
                    # This grip already owns the SDK source. A native gait change is
                    # telemetry, not a failed command. Keep the admission gate on the
                    # owned transition so tick() also reports it consistently.
                    walking=self.link.moving_confirmed()
                    if not walking:
                        if self.link.mc[0]==last_bridge_frame:
                            self.tick();continue
                        last_bridge_frame=self.link.mc[0]
                    offered_during_playback=False
                elif self.gate=="drive_start":
                    returning = repeat and not saw_entry and self.link.returning_to_stand()
                    if returning and not return_seen:
                        return_seen=True
                        entry_until=first+REPRESS_WINDOW
                    if self.clock() >= entry_until:
                        if self.panel_input() and not self.link.moving_confirmed():
                            return result("not_started","运控未确认起步。",end="no_gait")
                        self.reject("未在起步时限内确认持续行走，本轮已结束")
                    if self.link.moving_confirmed():
                        self.gate="drive"
                        walking=True
                        self.guard()
                    elif self.link.entering_walk():
                        # Native LOCOMOTION is already running. It needs this same
                        # held input to survive until the slower FSM reports MOVING.
                        saw_entry=True
                    elif (return_seen and not saw_entry and
                          (returning or self.link.standing_confirmed())):
                        # Same source has ACKed the *new* first velocity. Renew only
                        # the entry deflection on fresh MC frames and a still-live grip.
                        if not returning:
                            entry_until=min(entry_until,self.clock()+WALK_ENTRY_WINDOW)
                        if self.link.mc[0]==last_bridge_frame:
                            self.tick();continue
                        last_bridge_frame=self.link.mc[0]
                    elif saw_entry:
                        self.reject("机器人已退出起步状态，本轮不再续发")
                    else:
                        self.tick()
                        continue
                if walking and displaced and (not forward or self.link.odom[1]>.035):
                    measured=True
                if end: break
                try: target=stick.target(self.clock(),self.link.mc,self.link.odom[0],walking,progress,yaw,
                                        neutral=bool(servo and servo.coast is not None))
                except ValueError as exc: self.reject(str(exc))
                if target is None:
                    end=stalled
                    self.gate="drive_settle"
                    break
                linear,_,angular=target
                if d.get("autonomous") is True and key in ("left","right"):
                    angular=(servo.command(self.clock(),yaw,angular) if servo else quarter_turn_rate(key,angular,yaw))
                    if angular is None:
                        end="release"; self.gate="drive_settle"; break
                # Never publish a ramp step after a release, expiry or stop.
                end=self.end()
                if end:
                    self.gate="drive_settle"
                    break
                applied=self.publish_held(linear,angular)
                if not applied:
                    end=self.end() or "expired";self.gate="drive_settle";break
                sent+=1
                self.feedback(measured,gate="drive" if walking else self.gate,nonzero_sent=sent,forward_m_s=applied[0],angular_rad_s=applied[1],
                              travel_m=round(math.dist(xy0,self.link.odom[4]),4),yaw_deg=round(math.degrees(yaw),2))
                self.tick()
        except ArenaBlocked as exc:
            end="arena_boundary";self.walk_ticket=None
            return result("cancelled" if sent else "not_started", str(exc), end="arena_boundary")
        finally:
            with self.tx_fence():
                if sent and self.may_stop_own_command() and (self.venue or self.link.mc[1].motion_status.player_state.value==0):
                    self.link.velocity(0.,0.);zero_sent=True
                    if end=="arena_boundary" and self.venue:
                        self.panel_epoch=(self.epoch,self.press_generation)
                        self.last_release=(*self.panel_epoch,self.clock())
        # Do not keep publishing zero over somebody else's control. Confirm the
        # stop using independent fresh samples; no branch here can re-arm the grip.
        if self.venue and end=="release" and not servo:
            self.check_handset()
            if zero_sent:
                self.panel_epoch=(self.epoch,self.press_generation)
                self.last_release=(*self.panel_epoch,self.clock())
            if d.get("autonomous") is True and not measured:
                return result("not_started","未确认本次起步。",end="no_gait")
            return result("released","方向输入已结束。",end="release",measured=measured)
        stopped_at=self.clock(); stop=_StopObservation(stopped_at+8.,STILL_FOR)
        if end==stalled:
            atomic(self.case/"feedback.json",dict(request_id=self.case.name,t=stopped_at,measured=measured,
                   drive_end=stalled,gate=self.gate,nonzero_sent=sent,yaw_deg=round(math.degrees(yaw),2)))
        while self.clock()<stop.deadline:
            self.tick(); self.guard()
            displaced=stick.measured(travel(),yaw)
            sample=min(self.link.mc[0],self.link.odom[0])
            if not servo and end=="release" and zero_sent and sample>stopped_at:
                with self.tx_fence():
                    ticket=switch_ticket(self.case,self.clock())
                    if ticket and self.end()=="release" and self._healthy_gait():
                        self.walk_ticket=(ticket["next"],self.epoch,self.press_generation,self.clock()+SWITCH_WINDOW)
                        return result("neutral","上一方向已回中。",end="direction_change",next_id=ticket["next"])
            now=self.clock(); standing=self.link.standing_confirmed()
            if self.link.mc[0]>stopped_at and standing: stop.returned(now)
            if stop.confirmed(now,(self.link.mc[0],self.link.odom[0]),standing and self.link.stationary()):
                if self.end()=="stop":end="stop"
                if servo and end=="release" and measured and zero_sent:
                    angle=math.degrees(yaw)
                    phase,reason,message=right_turn_result(angle)
                    return result(phase,message,end=reason,yaw_deg=angle,measured=True)
                completed=end=="release" and measured and displaced and not servo
                message=("真机已反馈停稳。" if completed or end!="release" else
                         "已停稳，未确认持续位移。" if forward else "已停稳，未确认向所选方向转动。")
                if end==stalled: message="未确认持续向所选方向移动，已停稳。请松开方向键。"
                return result("completed" if completed else "stopped",message,end=end)
        self.reject("未确认真机停稳",observation=dict(standing_seen=stop.returned_at is not None,
                    quiet_seconds=stop.span, required_seconds=stop.hold, end=end))

    def panel_preset(self,key,d):
        # This is a command receipt, not a claim that the gesture has finished.
        with self.tx_fence():
            self.before_send(d)
            if d.get("autonomous") is True and not self.free_body_idle(self.clock()):
                return result("not_started","自由模式未收到空闲反馈，本次没有发送。",end="body_busy")
            reply=self.link.preset(PRESETS[key])
        deadline=self.clock()+2.
        while not reply.done():
            if self.clock()>=deadline: raise RuntimeError("预设应答超时")
            self.tick();self.check_handset()
            if not self.alive(): raise RuntimeError("连接已结束，未收到动作回执")
        ack=reply.result().response
        if ack.header.code!=0:
            return result("not_started","运控未接受本次动作。",end="preset_rejected")
        if ack.state.value!=400: raise RuntimeError("预设应答无效")
        self.check_handset()
        self.panel_epoch=(self.epoch,self.press_generation)
        if d.get("autonomous") is True:
            return self.observe_free_preset(PRESETS[key])
        return result("accepted","运控已接受本次动作。",end="preset_accepted")

    def observe_free_preset(self, row):
        """After the single Set, wait read-only for this player, not a timer or joint pose."""
        until = self.clock()+row["duration_ms"]/1000+5.
        names = {str(row["motion"]),row["asset"],Path(row["asset"]).stem}
        playing = None
        while self.clock() < until:
            self.tick()
            self.check_handset()
            if self.end():
                return result("accepted","运控已接受本次动作。",end="preset_accepted")
            mc = self.link.mc
            if not mc or not 0 <= self.clock()-mc[0] < FRESH:
                raise RuntimeError("缺少新鲜的运控播放器反馈")
            m = mc[1].motion_status
            if m.player_state.value in (1,2):
                if (m.control_area.value!=row["area"] or m.type.value!=1 or Path(m.motion).name not in names):
                    raise RuntimeError("运控正在播放其他动作")
                if m.player_state.value==2:
                    playing=mc[0]
                    self.feedback(True,preset_playing=True)
            elif m.player_state.value==0:
                if playing is not None and mc[0]>playing:
                    return dict(phase="completed",message="本次动作已播放完毕。",end="preset_played",stopped=False)
            else:
                raise RuntimeError("本次播放器已中断")
        raise RuntimeError("未观测到本次动作从播放回到空闲")

    def gesture(self, key, d):
        if self.venue: return self.panel_preset(key,d)
        row=PRESETS[key]; names=[j["joint"] for j in row["feedback"]]
        baseline=[p for p,_ in self.link.joint_values(names)]
        with self.tx_fence():
            self.before_send(d)
            reply=self.link.preset(row)  # interrupt=False; never replace an existing performance.
        self.gate="preset"
        started=self.clock(); stop=_StopObservation(started+row["duration_ms"]/1000+8,.5)
        cancel=None; cancel_at=None; interrupted_at=None; playing=moved=False
        saw_player_end=False
        def matches(m):
            return (m.control_area.value==row["area"] and m.type.value==1 and
                    Path(m.motion).name in (str(row["motion"]),row["asset"],Path(row["asset"]).stem))
        def interrupt():
            nonlocal cancel,cancel_at
            if cancel_at is None:
                mc=self.link.mc[1] if self.link.mc else None
                ack=reply.result().response if reply.done() else None
                if (not self.may_stop_own_command() or not mc or self.link.mc[0]<=started
                        or mc.motion_status.player_state.value not in (1,2) or not matches(mc.motion_status)
                        or not ack or ack.header.code!=0 or ack.state.value!=400 or not ack.task_id):
                    raise RuntimeError("展台已停发，未确认原厂动作中止")
                cancel_at=self.clock()   # never send an interrupt twice, even on timeout
                cancel=self.link.preset(row,cancel=True)
        try:
            while self.clock()<stop.deadline:
                self.tick()
                self.check_handset()
                if self.end() and cancel_at is None:
                    interrupt()
                self.guard()
                for future,since in ((reply,started),(cancel,cancel_at)):
                    if future is None: continue
                    if not future.done():
                        if self.clock()-since>2: raise RuntimeError("预设应答超时")
                    else:
                        ack=future.result().response
                        if ack.header.code!=0 or ack.state.value!=400: raise RuntimeError("真机未接受预设")
                m=self.link.mc[1].motion_status; player=m.player_state.value
                if player in (1,2):
                    if not matches(m):
                        raise RuntimeError("真机播放的不是本次预设")
                    playing |= player==2
                elif player==3 and (cancel_at is not None and self.link.mc[0]>=cancel_at and
                                     m.control_area.value==row["area"] and m.type.value==1 and m.motion=="0"):
                    interrupted_at=self.link.mc[0]
                elif player!=0:
                    raise RuntimeError("真机播放器状态异常")
                joints=self.link.joint_values(names)
                moved |= playing and any(abs(p-b)>.045 for (p,_),b in zip(joints,baseline))
                self.feedback(bool(moved))
                saw_player_end |= playing and moved and self.link.mc[0]>started and player==0
                ended=(player==0 and self.link.mc[0]>started and reply.done() and
                       ((interrupted_at is not None and cancel.done()
                         and cancel.result().response.task_id!=reply.result().response.task_id
                         and self.link.mc[0]>interrupted_at) or (cancel_at is None and playing and moved)))
                now=self.clock()
                if ended: stop.returned(now)
                joint_speed=max(abs(v) for _,v in joints)
                if stop.confirmed(now,(self.link.mc[0],self.link.odom[0]),
                                  ended and self.link.stationary() and joint_speed<.09):
                    return result("stopped" if cancel is not None else "completed",
                                  "播放器已结束，关节已停稳。")
            if saw_player_end:
                self.reject("动作已播放，未确认机器人停稳",observation=dict(player_ended=True,
                            quiet_seconds=stop.span,required_seconds=stop.hold,joint_speed=joint_speed))
            if playing and moved: raise RuntimeError("已检测到动作，未收到播放器结束反馈")
            raise RuntimeError("未确认真机预设结束")
        except BaseException:
            if self.may_stop_own_command():
                interrupt()  # scoped to this source and area; no mode switch or global stop
                self.link.spin()
            raise

    def handle(self, rid):
        d,case=read_robot_decision(self.root,rid)
        self.case=case
        self.link.autonomous = d.get("autonomous") is True
        key=d["decoded"]
        self.link.walking_mode = "open" if (key in DIRECTIONS and not self.link.autonomous
                                            and d.get("manual_open_walk") is True) else "bounded"
        self.link.manual_open_action = d.get("manual_open_action") is True
        if key not in DIRECTIONS: self.last_release=None
        self.permit=DrivePermit(case,rid) if key in DIRECTIONS else None
        self.gate="preset" if key in PRESETS and not self.venue else "standby"
        self.warm_start=bool(self.permit and self._warm_allowed() and self.walk_ticket[0]==rid)
        if key in DANCES:
            self.panel_epoch = None  # A warm turn/gesture handoff cannot admit a dance.
        if self.panel_input(): self.gate="panel_input"
        if self.warm_start: self.gate="drive_start"
        else: self.walk_ticket=None
        self.epoch=self.link.rc.epoch
        self.press_generation=d["handset_generation"]
        self.last_sample=-math.inf
        try:
            if self.link.autonomous and not self.free_body_idle(self.clock()):
                return result("not_started","自由模式未收到新的静止反馈，本轮没有执行。",end="body_busy")
            self.before_send(d)
            if key=="idle": return result("completed","真机保持静止。")
            if not (self.warm_start or (self.panel_input() and self.link.registered and self.link.owns())):
                self.register(d)
            if key in DANCES:
                return perform(self,key,d)
            return self.drive(key,d) if key in DIRECTIONS else self.gesture(key,d)
        except ArenaBlocked as exc:
            return result("not_started",str(exc),end="arena_boundary")
        except HandsetTakeover:
            return result("yielded","手柄已接管，展台已停止发送。",end=HANDSET_TAKEOVER,
                          handset_generation=self.link.rc.handset_generation)
        except InterruptedError:
            return result("cancelled","本次没有发出动作。",end=self.end())
        finally:
            self.link.autonomous = False
            self.link.manual_open_action = False
            self.link.walking_mode = "bounded"
            self.case=self.permit=None;self.warm_start=False
            self.gate="standby"; self.epoch=self.press_generation=None

    def run(self):
        while self.alive():
            self.tick()
            path=self.root/"next.json"
            if not path.exists(): continue
            msg=load(path);path.unlink()
            rid=msg["request_id"]
            if (msg["session"]!=self.sid or not re.fullmatch("[0-9a-f]{32}",rid)
                    or rid in self.seen): raise RuntimeError("无效或重复的实机请求")
            self.seen.add(rid)
            try: out=self.handle(rid)
            except Exception as exc: out=result("failed",str(exc))
            if self.venue and out["phase"] in ("released","accepted","not_started"):
                self.last_status=-math.inf;self.tick()
            atomic(self.root/"requests"/rid/"done.json",dict(request_id=rid,session=self.sid,target="real",**out))
            if out["phase"]=="failed":
                atomic(self.root/"failure.json",{"error":out["message"]})
                return   # reconnect explicitly; never replay a command
