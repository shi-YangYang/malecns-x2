"""PC2-only paired Wi-Fi receiver. Listening never registers a control source or moves the X2."""
import argparse
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from malecns_lab.exhibit.boot_identity import BootWireProfile
from malecns_lab.exhibit.live import atomic, load
from malecns_lab.exhibit.media_ros import media_lane
from malecns_lab.exhibit.pc2_board import board_environment, closed_receipt, serve_peer
from malecns_lab.exhibit.pc2_wire import paired, site, tls, tx_lock
from malecns_lab.exhibit.robot_link import RobotLink
from malecns_lab.exhibit.robot_session import registration, RobotSession


def worker_env():
    # Only the isolated motion worker uses the board's complete message package.
    # No changes to the parent, media, odometry observer or installed SDK.
    env = os.environ.copy()
    common = Path("/agibot/software/common")
    bindings = common / f"local/lib/python{sys.version_info.major}.{sys.version_info.minor}/dist-packages"
    if all((bindings/"aimdk_msgs/srv"/f"_{name}.py").is_file() for name in ("get_mc_motions", "set_mc_motion")):
        for name, folder in (("PYTHONPATH", bindings), ("LD_LIBRARY_PATH", common/"lib"), ("AMENT_PREFIX_PATH", common)):
            env[name] = os.pathsep.join(filter(None, (str(folder), env.get(name))))
    return env


def sdk_worker(cfg,root):
    try:
        r=load(root/"bridge_registration.json");sid=registration(root)
        if (root.parent.parent!=cfg["state_dir"] or r.get("transport")!="pc2-local" or
                r["environment"]!="production" or r["graph_sha256"]!=cfg["graph_sha256"]):
            raise ValueError("不是 PC2 本地的展厅会话")
        link=RobotLink(sid,cfg["state_dir"],wire_profile=BootWireProfile())
        try:
            session=RobotSession(root,sid,link,tx_fence=lambda:tx_lock(root))
            def stop(*_): session.running=False
            for sig in (signal.SIGTERM,signal.SIGINT): signal.signal(sig,stop)
            session.run()
        finally: link.close()
    except Exception as exc:
        atomic(root/"failure.json",{"error":str(exc)})
        raise


def listen(listener,cfg,ctx,launch):
    # No second SDK source while an earlier worker is still running or settling.
    while True:
        conn,_=listener.accept()
        with conn:
            try:
                conn.settimeout(3);conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                with ctx.wrap_socket(conn,server_side=True) as sock:
                    paired(sock,cfg)
                    serve_peer(sock,cfg["state_dir"],cfg["graph_sha256"],launch)
            except (EOFError,OSError,ValueError,KeyError,TypeError,RuntimeError) as exc:
                print(f"无线场次结束：{exc}",file=sys.stderr,flush=True)


@contextmanager
def boot_observer(config):
    proc=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),"--config",str(config),"--observe-arena"],
                          stdin=subprocess.DEVNULL)
    try: yield proc
    finally:
        proc.terminate()
        try: proc.wait(timeout=3)
        except subprocess.TimeoutExpired: proc.kill();proc.wait()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config",type=Path,required=True)
    g=p.add_mutually_exclusive_group();g.add_argument("--check",action="store_true");g.add_argument("--worker",type=Path,help=argparse.SUPPRESS)
    g.add_argument("--observe-arena",action="store_true",help=argparse.SUPPRESS)
    args=p.parse_args();cfg=site(args.config)
    os.umask(0o077)
    board_environment(cfg)
    if args.observe_arena:
        from malecns_lab.exhibit.arena_observer import observe_boot
        return observe_boot(cfg["state_dir"])
    if args.worker: return sdk_worker(cfg,args.worker.resolve(strict=True))
    ctx=tls(cfg,server=True)
    if args.check:
        print("PC2 机型、配对配置、模型指纹格式和机内 DDS 配置通过；未建立 SDK 连接。");return
    def stop(*_): raise SystemExit(0)
    for sig in (signal.SIGTERM,signal.SIGINT): signal.signal(sig,stop)
    def launch(root,log):
        return subprocess.Popen([sys.executable,str(Path(__file__).resolve()),"--config",str(args.config.resolve()),"--worker",str(root)],
                                stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True,env=worker_env())
    with boot_observer(args.config.resolve()) as observer, socket.socket(socket.AF_INET,socket.SOCK_STREAM) as s:
        # Do not lose the boot pose just because the venue Wi-Fi is not up yet.
        s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        while True:
            try: s.bind((cfg["ip"],cfg["port"]));break
            except OSError as exc:
                if exc.errno!=errno.EADDRNOTAVAIL or observer.poll() is not None: raise
                time.sleep(1)
        s.listen(1)
        print(f"PC2 等待已配对控制端：{s.getsockname()}",flush=True)
        with media_lane(cfg=cfg, context=ctx, receipt=lambda sid,rid:closed_receipt(cfg["state_dir"],sid,rid)):
            listen(s,cfg,ctx,launch)


if __name__=="__main__": main()
