"""Operator-side X2 worker; no simulation imports, SSH commands or startup movement."""
from pathlib import Path
import signal
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from malecns_lab.exhibit.live import atomic
from malecns_lab.exhibit.robot_link import RobotLink
from malecns_lab.exhibit.robot_session import RobotSession, registration


def main(root):
    sid=registration(root)
    try:
        link=RobotLink(sid, root.parent.parent)
        try:
            session=RobotSession(root,sid,link)
            def stop(*_):
                session.running=False
            signal.signal(signal.SIGTERM,stop)
            signal.signal(signal.SIGINT,stop)
            session.run()
        finally: link.close()
    except Exception as exc:
        atomic(root/"failure.json",{"error":str(exc)})
        raise


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
