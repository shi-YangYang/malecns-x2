"""Operator-side X2 worker; no simulation imports, SSH commands or startup movement."""
from pathlib import Path
import signal
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from malecns_lab.exhibit.live import atomic, load
from malecns_lab.exhibit.media_ros import media_lane
from malecns_lab.exhibit.robot_link import RobotLink
from malecns_lab.exhibit.robot_session import RobotSession, registration
from malecns_lab.exhibit.venue import bind_wired_dds


def main(root):
    sid=registration(root)
    try:
        reg=load(root/"bridge_registration.json")
        if reg.get("transport","wired")!="wired": raise ValueError("不是有线执行场次")
        production=reg.get("environment")=="production"
        if production: bind_wired_dds(root.parent.parent,root)
        link=RobotLink(sid, root.parent.parent)
        link.require_rc_priority=production
        try:
            session=RobotSession(root,sid,link)
            def stop(*_):
                session.running=False
            signal.signal(signal.SIGTERM,stop)
            signal.signal(signal.SIGINT,stop)
            with media_lane(sid=sid):
                session.run()
        finally: link.close()
    except Exception as exc:
        atomic(root/"failure.json",{"error":str(exc)})
        raise


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
