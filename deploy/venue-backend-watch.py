"""Timer-driven recovery for the named exhibit container, never the robot or other services."""
import json
import subprocess
import time
from pathlib import Path

DOCKER = "/usr/bin/docker"
NAME = "malecns-x2-venue-screens-1"
STATE = Path("/run/malecns-venue-watch.json")


def inspect():
    # Narrow output: no environment, mounts, request data or health-check logs.
    fields = ('{{.Id}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} '
              '{{index .Config.Labels "com.docker.compose.project"}} {{index .Config.Labels "com.docker.compose.service"}}')
    run = subprocess.run([DOCKER, "inspect", "--format", fields, NAME], timeout=6, capture_output=True, text=True)
    return run.stdout.strip().split() if run.returncode == 0 else []


def failed_id(info):
    if len(info) == 5 and info[1:] == ["running", "unhealthy", "malecns-x2-venue", "screens"]:
        return info[0]
    return None


def advance(state, identity, now):
    if "failures" not in state or state.get("id") != identity or now - state.get("last", now) > 65:
        state.update(id=identity, failures=0)
    state.update(last=now, failures=state["failures"] + 1 if identity else 0)
    state["restarts"] = [n for n in state.get("restarts", []) if 0 <= now - n < 3600]
    return bool(identity and state["failures"] >= 3 and len(state["restarts"]) < 2
                and (not state["restarts"] or now - state["restarts"][-1] >= 300))


def main():
    try:
        state = json.loads(STATE.read_text())
    except (FileNotFoundError, ValueError):
        state = {"failures": 0}
    now = time.monotonic()
    identity = failed_id(inspect())
    restart = advance(state, identity, now)
    if restart and failed_id(inspect()) == identity:
        state["restarts"].append(now)
        state["failures"] = 0
        STATE.write_text(json.dumps(state))
        print("Persistent local health failure; restarting only the screens container", flush=True)
        subprocess.run([DOCKER, "restart", "--time", "90", identity], timeout=120, check=True)
    else:
        if state["failures"] == 3:
            print("Recovery deferred: maintenance or restart budget reached", flush=True)
        STATE.write_text(json.dumps(state))


if __name__ == "__main__":
    main()
