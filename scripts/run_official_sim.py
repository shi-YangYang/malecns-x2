#!/usr/bin/env python3
"""Send decoded brain intents to the locally installed official MC/MuJoCo compatibility runner.

Run with the private simulator installation's Python environment (psutil, ROS assets and
Lighter). The brain stays in this project; the old behavior policy is never loaded.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time
import uuid

SKILLS = {("advance", 1): "ADVANCE", ("turn", 1): "TURN_LEFT", ("turn", -1): "TURN_RIGHT",
          ("wave", 1): "WAVE_RIGHT", ("hold", 0): "HOLD"}


def run(args):
    # Import ONLY the simulator harness from the supplied local installation.
    root = args.sim_install.resolve()
    sys.path.insert(0, str(root / "src"))
    from malecns_lab.runtime.x2 import desktop, skills
    from malecns_lab.runtime.x2.behavior import BehaviorRuntime

    # Extend the per-process transport list BEFORE the harness publishes its immutable
    # manifest. The older standalone runner omitted a lazy import from SkillExecutor.
    skills.TRANSPORT = tuple(dict.fromkeys((*skills.TRANSPORT, "control/x2_skill_profile.py",
                                            "experiments/x2_sim_startup.py")))
    receipt = json.loads(args.brain.read_text())
    if root != desktop.ROOT or receipt.get("schema") != "malecns-x2.brain-actions.v1" or not receipt["all_matched"]:
        raise ValueError("Wrong simulator installation or unqualified brain readout")
    # Selection is by decoded motor intent only, never by the requested button.
    selected = [SKILLS[tuple(row["intent"])] for row in receipt["results"]]
    wave = args.group == "wave"
    selected = [s for s in selected if (s == "WAVE_RIGHT") == wave]
    stop_test = args.group == "stop-check"
    if stop_test:
        if "ADVANCE" not in selected:
            raise ValueError("Stop probe needs a decoded advance")
        selected = ["ADVANCE"]
    skills.validate_skills(selected)
    if wave and selected != ["WAVE_RIGHT"]:
        raise ValueError("The official preset compatibility probe must run in isolation")

    out = skills.output_directory(root / "data/x2_sim/agibot/data/var" /
        (time.strftime("skills-%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:10]))
    cmds = desktop.Commands(sys.stdin)
    class ExhibitSim(skills.SkillRuntime):
        automatic_start = True

        def prepare_transport(self):
            super().prepare_transport()
            self.run_id, self.session_id = out.name, uuid.uuid4().hex
            self.protocol.atomic(out / "bridge_registration.json", dict(
                simulation_only=True, run_id=self.run_id, session_id=self.session_id,
                brain_sha256=hashlib.sha256(args.brain.read_bytes()).hexdigest(), decoded_skills=selected,
                stop_test=stop_test))
            (out / "capture_sim.py").write_bytes(Path(__file__).with_name("capture_sim.py").read_bytes())
            (out / "sim_base.py").write_bytes(Path(__file__).with_name("sim_base.py").read_bytes())

        def prepare_simulator_ui(self):
            # Actual pause, reset, upright/odometry check and resume; no blind continue.
            if not BehaviorRuntime.prepare_simulator_ui(self):
                raise RuntimeError("Simulation did not start")
            self.protocol.atomic(out / "continue.json", {"command": "continue"})
            self.capture = self.spawn(self.docker + ["exec", desktop.CONTAINER, "python3",
                                      self.remote + "/capture_sim.py", self.remote], "capture.log")
            return True

        def execute_base(self):
            self.log_directory = out
            reason = None
            try:
                self.preflight()
                self.prepare_transport()
                self.start_simulator()
                command = ("source /opt/ros/humble/setup.bash && source /workspace/aimdk/install/local_setup.bash && "
                           "ROS_DOMAIN_ID=47 ROS_LOCALHOST_ONLY=1 PYTHONPATH="
                           + shlex.quote(self.remote+"/transport_src") + ":$PYTHONPATH python3 "
                           + shlex.quote(self.remote+"/sim_base.py") + " " + shlex.quote(self.remote))
                self.bridge = self.spawn(self.docker+["exec", desktop.CONTAINER, "bash", "-lc", command], "base.log")
                while self.bridge.poll() is None:
                    self.guard()
                    if stop_test and (out/"measured-moving.json").is_file() and not (out/"sim-stop").exists():
                        (out/"sim-stop").touch(exist_ok=False)
                    time.sleep(.1)
                feedback = self.protocol.read(out/"base-feedback.json")
                if stop_test:
                    interrupt = feedback["interrupted"] or {}
                    if (self.bridge.returncode != 1 or "independent_sim_stop" not in str(feedback["failure"])
                            or interrupt.get("state") != "FORWARD" or not feedback["final_stop"]):
                        raise RuntimeError("Active motion interruption not confirmed: " + str(feedback))
                elif (self.bridge.returncode or feedback["failure"] or not feedback["final_stop"]
                        or [r["skill"] for r in feedback["actions"]] != selected
                        or not all(r["passed"] and r["stopped"] for r in feedback["actions"])):
                    raise RuntimeError(str(feedback["failure"] or "Incomplete base feedback"))
            except Exception as error:
                reason = repr(error)
            finally:
                if self.bridge is not None and self.bridge.poll() is None:
                    (out/"sim-stop").touch()
                    try:
                        self.bridge.wait(timeout=16)
                    except subprocess.TimeoutExpired:
                        reason = reason or "Independent stop unconfirmed"
                self.cleanup()
            result = dict(state="completed" if not reason and self.resources_stopped and not self.errors else "failed",
                          reason=reason, resources_stopped=self.resources_stopped, errors=self.errors)
            self.protocol.atomic(out/"host_summary.json", result)
            return result

        def cleanup(self):
            try:
                if getattr(self, "capture", None):
                    (out / "capture-stop").touch()
                    try:
                        self.capture.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        self._kill_command(self.capture)
            finally:
                super().cleanup()

    def event(value):
        with (out / "lifecycle.jsonl").open("a") as stream:
            stream.write(json.dumps(value, ensure_ascii=False) + "\n")
        print(value["state"], value.get("skill", ""), value["message"], flush=True)

    with desktop.desktop_lock(root), skills.numerical_exclusion(root):
        out.mkdir()
        with args.receipt.open("x") as stream:
            json.dump({"installation": str(root), "official_run": str(out), "decoded": selected}, stream, indent=2)
        runtime = ExhibitSim(out, root, cmds, event, ui_timeout=180, wall_timeout=360, command_seconds=2)
        previous = {s: signal.signal(s, lambda n, f: cmds.request_stop("signal")) for s in (signal.SIGTERM, signal.SIGINT)}
        try:
            result = runtime.execute_skills(selected, wave, None) if wave else runtime.execute_base()
        finally:
            for s, h in previous.items():
                signal.signal(s, h)
    print(result["state"], result["reason"], out, flush=True)
    return 0 if result["state"] == "completed" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sim-install", type=Path, required=True)
    parser.add_argument("--brain", type=Path, required=True)
    parser.add_argument("--group", choices=["locomotion", "wave", "stop-check"], required=True)
    parser.add_argument("--receipt", type=Path, required=True, help="New local pointer to the official feedback")
    raise SystemExit(run(parser.parse_args()))
