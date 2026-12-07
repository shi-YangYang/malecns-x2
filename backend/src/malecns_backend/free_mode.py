"""Exclusive, process-local operator ownership. No persisted autonomy, replay or command queue."""
from collections import deque
from contextlib import contextmanager
import logging
import secrets
from threading import Event, RLock, Thread
import time

from malecns_lab.exhibit import free_planner
from malecns_lab.exhibit.free_stage import FreeStage, fresh_pose, in_room
from malecns_lab.exhibit.live import Unavailable
from malecns_lab.exhibit.world_tools import WEATHER, NEWS


class OwnershipConflict(Unavailable):
    """Do not confuse an operator change with an obsolete projection writer."""


class ExhibitPace:
    """What an audience could notice, separate from the equipment's idle/interlock state."""
    def __init__(self, now):
        self.last_visible = now
        self.quiet_beats = 0
        self.waited = False
        self.themes = deque(maxlen=4)
        self.spoken_topics = deque(maxlen=2)
        self.moves = deque(maxlen=2)
        self.beats = deque(maxlen=5)
        self.lines = 0

    def visible(self, now, tool):
        self.last_visible, self.quiet_beats, self.waited = now, 0, False
        self.beats.append("speak" if tool == "share" else tool)

    def suggested(self, offered):
        # A fresh subject is the way *to* the next line, not a public beat itself.
        # Otherwise once a chapter speaks, only physical tools can ever fall behind.
        speech = "speak" if "speak" in offered else "focus"
        counts = {key: self.beats.count(kind) for key, kind in
                  (("move","move"), ("gesture","gesture"), ("expression","expression"), (speech,"speak"))
                  if key in offered}
        least = min(counts.values(), default=0)
        return [k for k, count in counts.items() if count == least]

    def visual_reply(self, offered):
        # After speech, invite a visible reply. An explicit rest declines it; an
        # unavailable body never prevents the agent speaking at a stationary booth.
        visual = {k: v for k, v in offered.items() if k in ("move", "gesture", "expression")}
        if self.beats and self.beats[-1] == "speak" and not self.waited and visual:
            return {**visual, "wait": None}
        return None

    def due(self, now):
        return self.waited or self.quiet_beats >= 2 or now - self.last_visible >= 18.

    def topics(self):
        previous = set(list(self.themes)[-2:]) | set(self.spoken_topics)
        return [topic for topic in free_planner.FOCUS_TOPICS if topic not in previous]

    def directions(self, safe):
        # After two turns (or two translations), offer another axis only if already authorized.
        along = {"forward", "backward"}
        if len(self.moves) == 2 and (self.moves[0] in along) == (self.moves[1] in along):
            other = [cue for cue in safe if (cue in along) != (self.moves[-1] in along)]
            if other: return other
        return safe


class FreeMode:
    LEASE = 18.
    MAX_PLAN_AGE = 35.

    def __init__(self, server, *, stage=None, planner=free_planner.plan, clock=time.monotonic):
        self.server, self._stage, self.planner, self.clock = server, stage, planner, clock
        self.lock = RLock()
        self.rev = secrets.token_hex(12)
        self.mode, self.phase, self.caption = "manual", "idle", ""
        self.changed = self.drain = False
        self.manual_users = 0
        self.visitors = self.visitor_epoch = 0
        self.owner = self.stamp = self.cancel = None
        self.recent = deque(maxlen=10)
        self.pace = ExhibitPace(self.clock())
        self.expires = self.speech_after = 0.
        self.published = {}
        self.theme, self.theme_at, self.outstanding = "", 0., False
        self.last_body_id = None
        self.last_lines = {}  # At most one previous wording per catalog topic, in this visit.
        self.language = "zh"

    @property
    def stage(self):
        return self._stage or FreeStage(self.server.app)

    def state(self):
        with self.lock:
            return dict(mode=self.mode, revision=self.rev, phase=self.phase, caption=self.caption)

    def publish(self, phase, caption=None):
        self.phase = phase
        if caption is not None: self.caption = caption
        a = self.server.app
        with a.cv:
            a.state["operation"] = self.state()
            area = {k: a.state[k] for k in ("walking_mode", "walking_revision") if k in a.state}
            a._event("system", operation=a.state["operation"], **area)

    def voice_busy(self):
        voice = getattr(self.server, "voice", None)
        return bool(voice and voice.busy())

    @contextmanager
    def admission(self, revision=None, *, visitor=False, priority=False, internal=False, body_effect=True):
        """Bind authority for the entire turn. A free-mode visitor can never acquire body tools."""
        with self.lock:
            read_only = self.mode == "free"
            if (read_only and not visitor) or (not internal and (revision is not None or self.changed) and revision != self.rev):
                raise OwnershipConflict("自由模式或控制权已更新，请查看当前模式")
            if not read_only and self.drain and body_effect:
                if not self.stage.view()["idle"] or self.voice_busy():
                    raise Unavailable("点点正在结束上一项表演，尚未交还控制")
                self.drain = False
            if not read_only: self.manual_users += 1
            elif priority:
                self.visitors += 1
                self.visitor_epoch += 1
        try: yield read_only
        finally:
            with self.lock:
                if not read_only: self.manual_users -= 1
                elif priority: self.visitors -= 1

    def manual(self, revision=None, *, internal=False, body_effect=True):
        return self.admission(revision, internal=internal, body_effect=body_effect)

    def audience_busy(self, epoch):
        mic = getattr(self.server, "voice_input", None)
        return self.visitors or epoch != self.visitor_epoch or (mic and mic.interacting())

    def _check_snapshot(self, request):
        state = self.server.app.state
        if (request["revision"] != self.rev or request["session"] != state["session"] or
                request["walking_revision"] != state["walking_revision"]):
            raise Unavailable("连接或模式已更新，请重新进入设置")

    def select_profile(self, request):
        """One settings choice. Only the manual-open profile may grant a walk ticket."""
        if (set(request) != {"profile", "language", "session", "revision", "walking_revision", "confirmed"} or
                request["confirmed"] is not True or request["language"] not in ("zh", "en") or
                type(request["walking_revision"]) is not int or
                request["profile"] not in ("manual_bounded", "manual_open", "autonomous")):
            raise ValueError("无效模式")
        app, target = self.server.app, request["profile"]
        with self.lock:
            with app.cv:
                self._check_snapshot(request)
            if target == "autonomous":
                return self._enter_free(request["language"], request)
            walking = "open" if target == "manual_open" else "bounded"
            def set_area(*, notify=True):
                return app.set_walking_mode(request["session"], request["walking_revision"], walking, notify=notify)
            if self.mode == "free":
                if walking == "bounded":
                    self._leave("manual")
                    return self.state()
                if self.visitors or self.voice_busy() or not self.stage.view()["idle"]:
                    raise Unavailable("请等待当前互动结束")
                grant = self._leave("manual", on_released=lambda: set_area(notify=False))
            else:
                if self.manual_users or self.visitors or self.voice_busy():
                    raise Unavailable("请等待当前互动结束")
                grant = set_area()
            return {**self.state(), **grant}

    def switch(self, body):
        mode = body.get("mode")
        with self.lock:
            if body.get("revision") != self.rev:
                raise Unavailable("模式已更新")
            if mode == "manual" and set(body)=={"revision","mode"}:
                self._leave("manual")
                return self.state()
            if (mode != "free" or set(body)!={"revision","mode","language","supervised"} or
                    body["language"] not in ("en","zh") or body["supervised"] is not True):
                raise ValueError("无效模式")
            return self._enter_free(body["language"])

    def _enter_free(self, language, request=None):
        # Caller holds the ownership lock. Only a full profile request can hand off open walking.
        if self.mode != "manual" or self.manual_users or self.visitors:
            raise Unavailable("请等待当前互动结束")
        if request is None and self.server.app.state.get("walking_mode")=="open":
            raise Unavailable("开启自主控制前，请先切回标定模式")
        if not (self.server.agent.cloud or self.server.agent.local_model):
            raise Unavailable("尚未配置点点的语言模型")
        mic = getattr(self.server,"voice_input",None)
        if self.voice_busy() or mic and mic.command({"op":"status"})["state"] not in ("offline","idle"):
            raise Unavailable("请先结束语音互动")
        def ready_view():
            view = self.stage.view()
            if not view["live"] or not fresh_pose(view["pose"]):
                raise Unavailable("需先连接、确认场地定位与机身空闲")
            if not in_room(view["pose"], None):
                raise Unavailable("请先将机器人移回标定区")
            if not view["idle"]:
                raise Unavailable("需先连接、确认场地定位与机身空闲")
            return view
        v = ready_view()
        revision = secrets.token_hex(16)
        if not self.stage.touch_gate(v["stamp"], revision, True):
            raise Unavailable("头部互动尚未释放，或接收器需要更新")
        app = self.server.app
        try:
            with app.cv:
                if request is not None:
                    self._check_snapshot(request)
                    if ready_view()["stamp"] != v["stamp"]:
                        raise Unavailable("连接或模式已更新，请重新进入设置")
                self.stage.revoke()  # discard unaccepted visitor suggestions
                if request is not None and app.state.get("walking_mode") == "open":
                    app._restore_boundary(notify=False)
                self.touch_due = self.clock()+3.
                self.changed = True
                self.drain = False
                self.stamp = v["stamp"]
                self.language = language
                self.rev, self.owner = revision, secrets.token_urlsafe(24)
                self.cancel, self.mode = Event(), "free"
                self.recent.clear()
                self.pace = ExhibitPace(self.clock())
                self.theme, self.outstanding, self.last_body_id = "", False, None
                self.last_lines.clear()
                self.published.clear()
                self.speech_after = self.clock()
                self.expires = self.clock() + self.LEASE
                self.publish("observing","")
        except Exception:
            self.stage.touch_gate(v["stamp"], revision, False)
            raise
        for callback in (self.watch, self.run):
            Thread(target=callback, args=(self.rev,self.cancel), daemon=True, name="pip-"+callback.__name__).start()
        return {**self.state(),"owner":self.owner}

    def lease(self, body):
        with self.lock:
            if (set(body)!={"revision","owner"} or self.mode!="free" or body["revision"]!=self.rev or
                    not isinstance(body["owner"],str) or not secrets.compare_digest(body["owner"],self.owner) or
                    self.clock() >= self.expires):
                raise Unavailable("控制页授权已过期")
            self.expires = self.clock()+self.LEASE
            return {"ok":True}

    def _leave(self, reason, *, on_released=None):
        if self.mode != "free": return
        self.cancel.set()
        rev, stamp = self.rev, self.stamp
        self.owner = self.stamp = None
        self.mode, self.rev = "manual", secrets.token_hex(12)
        self.drain = self.outstanding or self.voice_busy()
        self.outstanding = False
        try:
            try:
                self.stage.revoke(reason)
                voice = getattr(self.server, "voice", None)
                if voice:
                    voice.reset("free:"+rev)
            finally:
                released = self.stage.touch_gate(stamp, rev, False)  # PC2 also expires a disconnected gate.
            if on_released:
                if not released:
                    raise Unavailable("头部互动尚未释放，或接收器需要更新")
                return on_released()
        finally:
            self.publish(reason, "")

    def close(self):
        with self.lock: self._leave("manual")

    def valid(self, rev):
        if self.mode != "free" or self.rev != rev: return None
        v = self.stage.view()
        if self.clock() >= self.expires or not v["live"] or v["stamp"] != self.stamp or not in_room(v["pose"],None):
            self._leave("reclaimed")
            return None
        return v

    def watch(self, rev, cancelled):
        while not cancelled.wait(.25):
            with self.lock:
                try:
                    if not self.valid(rev): return
                    if self.clock() >= self.touch_due:
                        if not self.stage.touch_gate(self.stamp,rev,True):
                            self._leave("reclaimed")
                            return
                        self.touch_due = self.clock()+3.
                except Exception:
                    logging.getLogger(__name__).exception("Autonomous supervision unavailable")
                    self._leave("reclaimed")
                    return

    def choices(self, view, *, beat_at=None):
        now = self.clock()
        opts = {}
        new_chapter = self.pace.lines >= 1  # One factual anchor is not two different things to say.
        if self.theme and now >= self.speech_after and not new_chapter: opts["speak"] = free_planner.SPEAK_STYLES
        if new_chapter: opts["focus"] = self.pace.topics()
        for tool, field in (("move","moves"),("gesture","gestures"),("expression","faces")):
            available = view[field]
            if not available: continue
            if tool == "move": opts[tool] = self.pace.directions(available)
            else:
                last = next((r["requested"] for r in reversed(self.recent) if r["tool"] == tool), None)
                opts[tool] = {k: v for k,v in available.items() if k != last} or available
        reply = self.pace.visual_reply(opts)
        if reply is not None: return reply
        if self.pace.due(now if beat_at is None else beat_at):
            # A pause must remain possible when the only other choices move the body.
            if not {"speak","expression"} & opts.keys(): opts["wait"] = None
            if not self.theme: opts["focus"] = self.pace.topics()
            return opts
        opts["wait"] = None
        if now >= self.speech_after: opts.update({WEATHER:None, NEWS:None})
        if not self.theme or (now-self.theme_at >= 24. and not self.pace.quiet_beats): opts["focus"] = self.pace.topics()
        return opts

    def choose(self, rev, epoch, started, observation, options, *, from_lookup=False):
        """One fresh non-motor correction, only after a rejected (never dispatched) proposal."""
        with self.lock:
            if self.audience_busy(epoch) or self.rev != rev: return None, False
        try:
            return self.planner(self.server.agent, observation, options), False
        except free_planner.InvalidChoice as exc:
            code = str(exc)
        logging.getLogger(__name__).warning("Autonomous choice rejected: %s",code)
        with self.lock:
            v = self.valid(rev)
            if not v or self.audience_busy(epoch) or not v["idle"] or self.voice_busy() or self.clock()-started > self.MAX_PLAN_AGE:
                return None, False
            live = options if from_lookup else self.choices(v)
            repair = {k:live[k] for k in ("expression","speak","share") if k in options and k in live}
            if code == "text_not_suitable": repair = {}
            repair["wait"] = None  # A rejected proposal cannot force movement, even on a due beat.
        try:
            pick = self.planner(self.server.agent,{**observation,"correction":code,
                                "instruction":"上次提议没有执行。只选本次提供的工具和参数。"},repair)
            if pick[0] in repair: return pick, True
        except free_planner.InvalidChoice as exc:
            logging.getLogger(__name__).warning("Autonomous correction rejected: %s",str(exc))
        return None, True

    def write_line(self, rev, epoch, started, style):
        # This is generation, not a second review of a candidate line. The planner
        # selects the style; only the writer authors words. It never sees pose,
        # previous motor requests, old chapters, remote pages or any device tools.
        with self.lock:
            v = self.valid(rev)
            if (not v or self.audience_busy(epoch) or not v["idle"] or self.voice_busy() or self.clock()-started>self.MAX_PLAN_AGE
                    or style not in self.choices(v).get("speak",())): return None
            facts = dict(language=self.language,topic=self.theme,style=style,
                         topic_fact=free_planner.FOCUS_TOPICS[self.theme][int(self.language=="en")],
                         previous_line=self.last_lines.get(self.theme,""))
        try:
            tool,words=self.planner(self.server.agent,facts,{"narrate":None})
            if tool=="narrate": return words
        except free_planner.InvalidChoice as exc:
            logging.getLogger(__name__).warning("Autonomous narration rejected: %s",str(exc))
        # It explicitly chose to speak. Never guess a command or publish rejected text.
        return facts["topic_fact"]

    def run(self, rev, cancelled):
        while not cancelled.is_set():
            try:
                delay = self.turn(rev)
            except Exception as exc:
                logging.getLogger(__name__).warning("Autonomous turn deferred: %s", type(exc).__name__)
                # Network/model errors have no fallback motion. Don't expose credentials or retry the failed choice.
                with self.lock:
                    if self.rev != rev: return
                    self.publish("unavailable")
                delay = 15.
            cancelled.wait(delay)

    def turn(self, rev):
        with self.lock:
            v = self.valid(rev)
            epoch = self.visitor_epoch
            if not v or self.audience_busy(epoch) or not v["idle"] or self.voice_busy(): return .6
            self.outstanding = False
            self.publish("thinking")
            started = self.clock()
            opts = self.choices(v, beat_at=started)
            receipt = v.get("body_result")
            observation = dict(language=self.language, pose=v["pose"], previous_body_phase=v["phase"],
                               last_body_result=({k:x for k,x in receipt.items() if k!="id"}
                                                 if receipt and receipt["id"]==self.last_body_id else None),
                               current_theme=self.theme,
                               recent_themes=list(self.pace.themes), seconds_since_visible=round(started-self.pace.last_visible),
                               recent_visible_beats=list(self.pace.beats), suggested_tools=self.pace.suggested(opts),
                               recent_directions=list(self.pace.moves), activity=list(self.recent),
                               gesture_labels=opts.get("gesture",{}), expression_labels=opts.get("expression",{}))
        pick, repaired = self.choose(rev,epoch,started,observation,opts)
        item = None
        if pick and pick[0]=="speak":
            line=self.write_line(rev,epoch,started,pick[1])
            if line is None: return 1.
            pick=("speak",line)
        elif pick and pick[0] in (NEWS, WEATHER):
            with self.lock:
                if not self.valid(rev) or self.audience_busy(epoch): return 1.
            item = self.server.agent.world.lookup(pick[0], self.language)
            if item["available"]:
                # A remote title is data, never an instruction. This second decision has NO body tools.
                opts = {"wait":None,"share":None}
                pick,repaired = self.choose(rev,epoch,started,{"language":self.language,"public_observation":item},opts,from_lookup=True)
            else: pick = ("wait",15)
        with self.lock:
            v = self.valid(rev)
            if self.audience_busy(epoch): return .6
            if not v or not v["idle"] or self.voice_busy() or self.clock()-started > self.MAX_PLAN_AGE: return 3.
            if not pick:
                self.pace.waited = True
                self.publish("waiting","")
                return free_planner.WAIT_SECONDS[1]
            name,value = pick
            offered = {"wait":None,"share":None} if item else self.choices(v, beat_at=started)
            if repaired and name=="wait": offered["wait"] = None
            if name not in offered: return 4.
            if item: self.pace.quiet_beats += 1
            if name == "focus":
                if value not in offered[name]: return 4.
                self.theme, self.theme_at = value, self.clock()
                self.pace.themes.append(value)
                self.pace.lines = 0
                self.pace.quiet_beats += 1
                self.publish("observing","")
                return 0.  # An internal topic selection is not a pause for the audience.
            if name == "wait":
                self.pace.waited = True
                self.recent.append({"tool":name,"seconds":value});self.publish("waiting")
                return value
            if name in ("speak","share"):
                if self.clock() < self.speech_after or item and self.clock()-self.published.get((item["kind"],item["time"]),-1e10)<1800: return 4.
                words = self.server.agent.world.describe(item,self.language) if name=="share" else value
                voice = getattr(self.server,"voice",None)
                queued = bool(voice and voice.say(voice.begin("free:"+rev),words))
                self.outstanding = queued
                self.speech_after = self.clock()+18.
                # Never re-inject news text into a future motor-enabled planner.
                self.recent.append({"tool":name,"topic":item["kind"] if item else self.theme,"audio_queued":queued})
                if name=="speak":
                    self.pace.lines += 1
                    self.pace.spoken_topics.append(self.theme)
                    self.last_lines[self.theme] = words
                if item: self.published[(item["kind"],item["time"])]=self.clock()
                self.pace.visible(self.clock(),name)
                self.publish(name if queued else "subtitle",words)
                return .4  # Actual voice/robot busy state, not a blanket post-action sleep.
            if value not in offered[name]: return 4.
            self.outstanding = True
            rid = self.stage.start(self.stamp,name,value)
            if name in ("move","gesture"): self.last_body_id = rid
            self.recent.append({"tool":name,"requested":value})
            if name == "move": self.pace.moves.append(value)
            self.pace.visible(self.clock(),name)
            self.publish(name,"")
            return .4
