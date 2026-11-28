"""9000p's production sender. No ROS imports, velocity topic or robot admin credentials."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from malecns_lab.exhibit.live import atomic
from malecns_lab.exhibit.pc2_host import run_client
from malecns_lab.exhibit.pc2_wire import site

if __name__=="__main__":
    root=Path(sys.argv[1]).resolve(strict=True)
    try: run_client(root,site(sys.argv[2]))
    except Exception as exc:
        atomic(root/"failure.json",{"error":f"PC2 无线连接已结束，旧按压不会恢复：{exc}"})
        raise
