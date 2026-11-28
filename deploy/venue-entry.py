"""Validate the local client bundle, then start the manual-connect PC2 exhibit."""
import os
from pathlib import Path
import sys

from malecns_lab.exhibit.media import media_port
from malecns_lab.exhibit.pc2_wire import site, tls

pair = Path("/run/venue-pair")
graph = Path("/data/full_reference.npz")
state = Path("/var/lib/malecns-x2")
os.umask(0o077)
try:
    cfg = site(pair / "site.json")
    if "state_dir" in cfg or not cfg.get("server_name"):
        raise ValueError("请挂载配对输出的 9000p/，不是 pc2/")
    if any(cfg[k].parent != pair for k in ("cert", "key", "ca")):
        raise ValueError("配对证书与私钥须放在同一个只读挂载目录")
    tls(cfg, server=False)  # Local certificate and private-key check; opens no socket.
    media_port(cfg)
    if not graph.is_file() or not graph.stat().st_size or not os.access(graph, os.R_OK):
        raise ValueError("缺少可读的完整参考图")
    if not state.is_dir() or not os.access(state, os.W_OK | os.X_OK):
        raise ValueError("展台用户需要对会话目录有写权限")
except (OSError, KeyError, TypeError, ValueError) as exc:
    sys.exit(f"展台配置有误：{exc}")

os.execv(sys.executable, [sys.executable, "scripts/start_exhibit.py", "--environment", "production",
                          "--pc2-client", str(pair / "site.json"), "--reference", str(graph), "--state-dir", str(state)])
