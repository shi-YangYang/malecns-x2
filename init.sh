#!/usr/bin/env bash
# Prepare the full MaleCNS reference without starting training or hardware.
set -euo pipefail
cd "$(dirname "$0")"
venv="${MALECNS_VENV:-$PWD/.venv}"
python="${PYTHON:-python3}"
if [[ ! -x "$venv/bin/python" ]]; then
  "$python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "需要 Python 3.10+，可用 PYTHON 指定解释器。")'
  "$python" -m venv "$venv"
fi
# Re-running an interrupted download should not need PyPI again.
stamp="$venv/.malecns-project"
signature="$PWD:$("$venv/bin/python" -c 'import hashlib; print(hashlib.sha256(open("pyproject.toml","rb").read()).hexdigest())')"
if [[ ! -f "$stamp" || "$(<"$stamp")" != "$signature" ]]; then
  "$venv/bin/python" -m pip install --disable-pip-version-check -e .
  printf '%s\n' "$signature" > "$stamp"
fi
exec "$venv/bin/python" scripts/init_connectome.py "$@"
