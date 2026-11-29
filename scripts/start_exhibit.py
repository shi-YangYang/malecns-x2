#!/usr/bin/env python3
"""Run the two screens locally. Production uses wired X2 or an explicitly paired PC2."""
import argparse
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend/src"), str(ROOT / "src")]
from malecns_backend.application import serve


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
    serve(arguments(), ROOT)


if __name__ == "__main__":
    main()
