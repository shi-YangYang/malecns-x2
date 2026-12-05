"""Read only the exhibit's allowlisted provider and venue settings. Never execute or export .env."""
import os
from pathlib import Path

KEYS = ("X2_AGENT_CHAT_URL", "X2_AGENT_MODEL", "X2_AGENT_API_KEY", "X2_VENUE_NAME", "X2_VENUE_LATITUDE", "X2_VENUE_LONGITUDE")

def settings(path=None, *, keys=KEYS):
    values = {}
    if path is not None and Path(path).is_file():
        try:
            with Path(path).open("rb") as handle:
                raw = handle.read(16385)
            if len(raw) > 16384:
                raise ValueError("oversized configuration")
            for line in raw.decode("utf-8-sig").splitlines():
                key, sep, value = line.strip().partition("=")
                key, value = key.strip(), value.strip()
                if not sep or key not in keys:
                    continue
                if value.startswith(('"', "'")):
                    if len(value) < 2 or value[-1] != value[0]:
                        raise ValueError("unclosed quote")
                    value = value[1:-1]
                if key in values or any(ord(c)<32 for c in value):
                    raise ValueError("invalid setting")
                values[key] = value
        except FileNotFoundError:
            pass  # A fresh clone is a working offline guide.
        except (OSError, ValueError):
            # Don't start a partially configured cloud session or log any file contents.
            values.clear()
    return {k:os.environ.get(k, values.get(k,"")) for k in keys}
