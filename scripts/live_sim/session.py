"""One supervised, loopback-only MC/MuJoCo instance. Only fresh decoded requests can move it."""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess as sp
import sys
import time
from contextlib import ExitStack

SIM = Path("/workspace/sim_mujoco/bin/aima-sim-app")
MC = Path("/workspace/mc/bin/aima-mc-app-main")
BINARIES = {SIM: "289092f1faa2f042fda0491231f55eb59524c08d12c793f6931b7e119ae81d47",
            MC: "698865d7c86270269f5b8c77c5977c2a9e5d428e0914f34478feb4b72083c63e"}

def read(p):
    return json.loads(p.read_text())

def atomic(p, obj):
    tmp = p.with_suffix(".part")
    tmp.write_text(json.dumps(obj, allow_nan=False))
    tmp.replace(p)

def require(value, why):
    if not value:
        raise RuntimeError(why)

def run(root):
    require(root.parent == Path("/agibot/data/var") and socket.if_nameindex() == [(1, "lo")]
            and os.uname().machine == "x86_64" and not os.getenv("AGIBOT_SOFTWARE_HOME")
            and os.getenv("ROS_DOMAIN_ID") == "47" and os.getenv("ROS_LOCALHOST_ONLY") == "1",
            "Not an isolated simulator")
    reg = read(root/"bridge_registration.json")
    require(reg["simulation_only"] and reg["mode"] == "interactive" and reg["run_id"] == root.name,
            "Wrong session")
    sys.path.insert(0, "/")
    from exhibit.contract import CATALOG, PRESETS, read_decision
    from exhibit.drive import DIRECTIONS, SimPermit
    from malecns_lab.experiments import x2_preset_identity as abi
    abi.verify_build(abi.LINUX_ROOT)
    assets = {str(Path(CATALOG["source"]["asset_directory"]) / a["asset"]): a["sha256"]
              for a in PRESETS.values()}
    for manifest, directory in ((BINARIES, Path("/")), (assets, Path("/")),
            (read(Path("/transport/transport_manifest.json")), Path("/transport/transport_src/malecns_lab")),
            (read(Path("/transport/official_assets.json"))["sha256"], Path("/workspace"))):
        for path, digest in manifest.items():
            require(hashlib.sha256((directory/path).read_bytes()).hexdigest() == digest,
                    f"Simulation asset mismatch: {path}")
    (root/"pidns").write_text(os.readlink("/proc/self/ns/pid"))
    tasks = []
    files = ExitStack()
    active = None

    def alive():
        return not (root/"shutdown").exists() and time.time()-(root/"heartbeat").stat().st_mtime < 3

    def spawn(label, args, *, cwd=None, select=False):
        log = files.enter_context((root/(label+".log")).open("xb"))
        p = sp.Popen(args, cwd=cwd, stdout=log, stderr=sp.STDOUT, start_new_session=True,
                     stdin=sp.PIPE if select else sp.DEVNULL)
        tasks.append(p)
        if select:
            p.stdin.write(b"0\n"); p.stdin.close()
        return p

    def wait(check, timeout, why):
        end = time.monotonic()+timeout
        while not check():
            require(alive() and time.monotonic()<end, why)
            time.sleep(.08)

    try:
        display = spawn("display", ["/native-deps/usr/bin/Xvfb",":99","-screen","0","1280x800x24","-nolisten","tcp","+extension","GLX"])
        wait(lambda: sp.run(["xdpyinfo"], stdout=sp.DEVNULL, stderr=sp.DEVNULL).returncode==0, 8,"Xvfb not ready")
        sim = spawn("sim", ["./start_sim.sh","-s"], cwd=SIM.parent, select=True)
        mc = spawn("mc", ["./em_run.sh"], cwd=MC.parent, select=True)
        def has_window():
            require(all(p.poll() is None for p in (display,sim,mc)), "Official simulator or MC exited")
            return "MuJoCo" in sp.check_output(["xwininfo","-root","-tree"],text=True)
        wait(has_window,35,"Official window missing")
        require("[SIM] Environment detected." in (root/"mc.log").read_text(errors="replace"), "Not simulation MC")
        for n in range(1,7):
            require(alive(),"Owner stopped")
            reply=sp.run(["/workspace/aimdk/install/py_examples/lib/py_examples/set_mc_action","SD"],
                         capture_output=True,text=True,timeout=15)
            msg=reply.stdout+reply.stderr; (root/f"stand-{n}.log").write_text(msg)
            if reply.returncode==0 and "Robot mode set successfully" in msg:
                break
            require(reply.returncode==0 and "Failed (code=" in msg,"Stand service unavailable")
            time.sleep(1.5)
        else:
            raise RuntimeError("MC did not enter standing mode")
        reset=spawn("reset",["python3","/scripts/live_sim/reset_window.py","--execute","--sim-only","--output",str(root)])
        require(reset.wait(timeout=32)==0,"Failed to verify upright reset; see reset.log")
        start = read(root/"sim_startup.json")
        require(start["status"]=="ready" and start["process_identity"]["translated"] is False
                and start["process_identity"]["executable"]==str(SIM) and start["session_id"]==reg["session_id"],
                "Foreign simulator")
        spawn("arena-view",["python3","/scripts/live_sim/arena_view.py",str(root)])
        cap=spawn("camera",["python3","/scripts/capture_sim.py",str(root),"--latest"])
        wait(lambda: (root/"frame.png").is_file(),5,"No camera frame")
        atomic(root/"ready.json",dict(session=reg["session_id"],pid=start["simulator_pid"],sim_only=True))
        # The host publishes at most one request. No stale request queue or replay at startup.
        while alive():
            require(all(p.poll() is None for p in (sim, mc, display, cap)),"Live simulation resource exited")
            if (root/"next.json").is_file():
                envelope=read(root/"next.json"); (root/"next.json").unlink()
                rid=envelope["request_id"]
                require(re.fullmatch("[0-9a-f]{32}",rid) and envelope["session"]==reg["session_id"],"Invalid command envelope")
                case=root/"requests"/rid; decision=read(case/"decision.json")
                if (case/"sim-stop").exists() or not 0 <= time.monotonic()-decision["created_mono"] < 5:
                    atomic(case/"done.json",dict(request_id=rid,started=False,exit_code=None,drive_end="expired")); continue
                decision,case=read_decision(root,rid)
                grip=SimPermit(case,rid) if decision["decoded"] in DIRECTIONS else None
                if grip and not grip.read():
                    atomic(case/"done.json",dict(request_id=rid,started=False,exit_code=None,drive_end=grip.ended)); continue
                preset=decision["decoded"] in PRESETS
                runner="/scripts/live_sim/preset.py" if preset else "/scripts/sim_base.py"
                with (case/("preset.log" if preset else "base.log")).open("xb") as log:
                    active=sp.Popen(["python3",runner,str(root),"--request",rid],
                                    stdout=log,stderr=sp.STDOUT,start_new_session=True)
                    end=time.monotonic()+32
                    while active.poll() is None and alive() and time.monotonic()<end:
                        if grip and grip.read() and (case/"feedback.json").exists():
                            sample=read(case/"feedback.json")
                            now=time.monotonic()
                            if sample["request_id"]==rid and 0 <= now-sample["t"] < 1.:
                                end=now+32  # healthy held round; stalled worker still times out
                        time.sleep(.05)
                    if active.poll() is None:
                        (case/"sim-stop").touch()
                    require(active.wait(timeout=17) in (0,1), "Motion subprocess failed")
                atomic(case/"done.json",dict(request_id=rid,started=True,exit_code=active.returncode))
                active=None
            time.sleep(.035)
    finally:
        (root/"capture-stop").touch()
        if active is not None and active.poll() is None:
            active.terminate()
            try: active.wait(timeout=16)
            except sp.TimeoutExpired: active.kill()
        for child in reversed(tasks):
            if child.poll() is None:
                try:
                    os.killpg(child.pid,signal.SIGTERM); child.wait(timeout=2)
                except sp.TimeoutExpired:
                    os.killpg(child.pid,signal.SIGKILL); child.wait(timeout=2)
                except ProcessLookupError: pass
        files.close()

if __name__ == "__main__":
    root=Path(sys.argv[1]).resolve(strict=True)
    try: run(root)
    except Exception as e:
        atomic(root/"failure.json",{"error":str(e)})
        raise
