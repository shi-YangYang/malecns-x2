#!/usr/bin/env python3
"""Run the two screens locally. Production uses wired X2 or an explicitly paired PC2."""
import argparse
from datetime import datetime
from pathlib import Path
import signal
import sys
import threading
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
from malecns_lab.exhibit.http import Server
from malecns_lab.exhibit.live import LiveExhibit

def arguments(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    profiles=p.add_mutually_exclusive_group()
    profiles.add_argument("--environment", choices=("development","production"), help="development (default): MuJoCo; production: supervised wired X2")
    profiles.add_argument("--mode", choices=("dev","real"), help="legacy: dev simulation or real on-site commissioning")
    p.add_argument("--ros-python", type=Path, default=Path("/usr/bin/python3"), help="ROS 2 Humble interpreter for real mode")
    p.add_argument("--pc2-client",type=Path,metavar="SITE.json",help="Production only: send decisions to the paired PC2 over mutual TLS instead of local DDS")
    p.add_argument("--reference",type=Path,default=ROOT/"data/malecns_v2/full_reference.npz")
    p.add_argument("--sim-prefix",type=Path,default=Path.home()/".local/share/malecns-x2/sim-20260522")
    p.add_argument("--port",type=int,default=8765)
    p.add_argument("--idle-seconds",type=int,default=300,help="Sleep simulator after inactivity; the control screen can reopen it.")
    logs=p.add_mutually_exclusive_group()
    logs.add_argument("--output",type=Path,default=None,help="New session log directory (development/commissioning)")
    logs.add_argument("--state-dir",type=Path,help="Parent of session logs and commissioned machine identity")
    a=p.parse_args(argv)
    a.environment=a.environment or ("commissioning" if a.mode=="real" else "development")
    a.mode="dev" if a.environment=="development" else "real"
    if a.pc2_client is not None and a.environment!="production": p.error("--pc2-client requires --environment production")
    if a.environment=="production" and a.output: p.error("Use --state-dir for persistent production identity and logs")
    a.state_dir=(a.state_dir or (Path.home()/".local/state/malecns-x2" if a.environment=="production" else ROOT/"runs")).resolve()
    if not 30<=a.idle_seconds<=1800 or not 1024<=a.port<=65535: p.error("Invalid timeout or port")
    return a


def main():
    a=arguments()
    out=(a.output or a.state_dir/("interactive-"+datetime.now().strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:6])).resolve()
    # Bind before starting threads/MC, so a second invocation cannot acquire robot resources.
    server=Server(a.port,None,agent_env=ROOT/".env")
    try:
        launcher=ROOT/("scripts/live_sim/start.sh" if a.mode=="dev" else
                       "scripts/pc2_client.py" if a.pc2_client else "scripts/real_x2.py")
        app=LiveExhibit(a.reference.resolve(),a.sim_prefix.resolve(),launcher,out,a.idle_seconds,
                        mode=a.mode,ros_python=a.ros_python,environment=a.environment,
                        auto_start=a.environment!="production",pc2_client=a.pc2_client)
        server.app=app
        for s in (signal.SIGTERM,signal.SIGINT):
            signal.signal(s,lambda *_: threading.Thread(target=server.shutdown,daemon=True).start())
        print(f"{a.environment} · {'MuJoCo' if a.mode=='dev' else 'X2 实机'}\nhttp://127.0.0.1:{server.server_port}/control\nhttp://127.0.0.1:{server.server_port}/display\n{out}",flush=True)
        try: server.serve_forever(poll_interval=.2)
        finally: app.close()
    finally: server.server_close()

if __name__=="__main__": main()
