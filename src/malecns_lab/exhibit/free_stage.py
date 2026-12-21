"""Adapter to the existing round/lease/face APIs. The model never sees device handles."""
import math
from .agent_drive import DIRECTIONS
from .arena import HALF_EXTENTS, BODY_RADIUS, PRESET_RADIUS
from .contract import PRESETS
from .face_catalog import FACES
from .live import Unavailable


def fresh_pose(pose):
    if not isinstance(pose, dict):
        return False
    values = [pose.get(k) for k in ("forward_m", "left_m", "yaw_deg", "ttl_ms")]
    return all(type(n) in (int, float) and math.isfinite(n) for n in values) and 0 < values[-1] <= 950


def in_room(pose, cue):
    if not fresh_pose(pose):
        return False
    x, y, yaw = (pose[k] for k in ("forward_m", "left_m", "yaw_deg"))
    radius = PRESET_RADIUS if cue in PRESETS else BODY_RADIUS
    # Check current footprint and look ahead before offering a translation.
    # The receiver independently reserves speed-dependent braking distance each SDK tick.
    # A two-second walk in the reference simulator exceeded .75 m forward; reserve
    # some coasting and allow for heading error before offering a full fixed-duration step.
    # This is a conservative menu preview, not a distance promise or a receiver override.
    step = {"forward":1., "backward":-.70}.get(cue, 0)
    a = math.radians(yaw)
    drift = abs(step)*2*math.sin(math.radians(12)/2)
    return all(max(abs(n), abs(n+v*step)+drift)+radius+.1 < half
               for n,v,half in zip((x,y),(math.cos(a),math.sin(a)),HALF_EXTENTS))


class FreeStage:
    def __init__(self, app):
        self.app = app

    def view(self):
        a = self.app
        with a.cv:
            real = a.mode == "real"
            report = a._robot_report() if real else {}
            link = a._motion_frame(report) if real else {}
            observed = report.get("owner_observed", True) is True
            # A fresh paired transport is independent of permission to dispatch.
            sid = a.state["session"]
            stamp = (sid, report.get("handset_generation") if observed else None, report.get("pc2_session"))
            tracking = a.arena_frame(sid)
            pose = tracking["pose"]
            live = bool(sid and not a.closing.is_set() and a.proc and a.proc.poll() is None
                        and a.simroot and not (a.simroot/"shutdown").exists() and
                        (bool(report) if real else a.state["sim"] in ("ready", "waiting")))
            # Speech uses the media channel, not the locomotion readiness bit.
            can_narrate = bool(live and observed and (not real or link) and a.state["brain"]=="ready"
                               and not (a.state["halted"] or a.active or a.change or a.state.get("face_busy")))
            quiet = can_narrate and a._available(link) and a._free_body_idle(link)
            cur = a.state.get("current") or {}
            result = cur.get("result") or {}
            receipt = None
            if result and cur.get("id") and cur["id"]==getattr(a,"free_round",None):
                receipt = dict(id=cur["id"],cue=cur.get("decoded"),phase=cur["phase"])
                for key in ("end","stopped","measured","forward_m","yaw_deg","operation_exit"):
                    if result.get(key) is not None: receipt[key] = result[key]
            allowed = {r["key"] for r in a.state["catalog"]}
            return dict(stamp=stamp, live=live, owner_observed=observed, needs_center=tracking.get("needs_center") is True, pose=pose,
                        idle=quiet, can_narrate=can_narrate, phase=cur.get("phase"), body_result=receipt,
                        playing_gesture=(cur.get("id") if cur.get("id")==a.active and cur.get("id")==getattr(a,"free_round",None)
                            and (cur.get("feedback") or {}).get("preset_playing") is True else None),
                        moves=sorted(k for k in DIRECTIONS & allowed if in_room(pose,k)),
                        gestures={k:r["label"] for k,r in PRESETS.items() if k in allowed and in_room(pose,k)
                                  and (a.mode!="real" or link.get("presets_ready") is True)}, faces=FACES)

    def start(self, stamp, name, key):
        a = self.app
        with a.cv:
            v = self.view()
            if not (v["idle"] and stamp == v["stamp"]
                    and (name == "expression" or in_room(v["pose"],key))
                    and key in v[{"move":"moves","gesture":"gestures","expression":"faces"}[name]]
                    and a._agent_origin(key) == stamp):
                raise Unavailable("场地或执行端状态已变，未执行")
            if name != "expression":
                result = a._begin_agent_move(key, stamp, autonomous=True)
                return result["request_id"]
            a._reserve_face(key, stamp[0])
        a._play_agent_face(key, stamp[0])
        return None

    def stop_body(self, reason=None):
        a = self.app
        with a.cv:
            if a.active and a.active == getattr(a, "free_round", None):
                cur = a.state.get("current") or {}
                if cur.get("id")==a.active and reason in ("manual","authority_lost"):
                    cur["operation_exit"] = reason
                if a.grip: a._end_drive("expired")
                a.stop_flag.set()
                if a.case: (a.case/a.stop_marker).touch()
                a.cv.notify_all()

    def revoke(self, reason=None):
        with self.app.cv:
            self.stop_body(reason)
            if reason == "authority_lost":
                # FreeMode publishes the new manual profile with its ownership revision.
                self.app._set_walk_profile("open", notify=False)
