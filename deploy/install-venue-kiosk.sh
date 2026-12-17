#!/bin/sh
# Install for the signed-in GNOME user: touch connector first, wall connector second.
set -eu
[ "$#" = 2 ] && [ "$1" != "$2" ] || { echo 'usage: install-venue-kiosk.sh TOUCH_OUTPUT WALL_OUTPUT' >&2; exit 2; }
for port in "$@"; do case "$port" in ''|*[!A-Za-z0-9_-]*) echo 'Invalid display connector' >&2; exit 2;; esac; done
dir="$HOME/.local/libexec/malecns-x2"
units="$HOME/.config/systemd/user"
if [ ! -f "$HOME/.config/malecns-x2/displays.json" ]; then
  /usr/bin/python3 "$(dirname "$0")/venue-kiosk.py" --bind "$1" "$2"
fi
mkdir -p "$dir" "$units"
install -m 644 "$(dirname "$0")/venue_watch.py" "$dir/venue_watch.py"
install -m 644 "$(dirname "$0")/venue-kiosk.py" "$dir/venue-kiosk.py"
# Shell 42 discovers new extensions at login. The running session also has
# an OverviewActive fallback in venue-kiosk.py, so no forced logout is needed.
if gnome-shell --version 2>/dev/null | grep -Eq ' 42[.]'; then
  ext="$HOME/.local/share/gnome-shell/extensions/kiosk@malecns.local"
  mkdir -p "$ext"
  install -m 644 "$(dirname "$0")/venue-gestures.js" "$ext/extension.js"
  cat >"$ext/metadata.json" <<'META'
{"uuid":"kiosk@malecns.local","name":"MaleCNS Kiosk","description":"Keep exhibit gestures inside the touchscreen app","shell-version":["42"]}
META
  /usr/bin/python3 - <<'PYTHON'
from gi.repository import Gio
settings = Gio.Settings.new("org.gnome.shell")
uuid = "kiosk@malecns.local"
enabled = settings.get_strv("enabled-extensions")
disabled = settings.get_strv("disabled-extensions")
if uuid in disabled:
    settings.set_strv("disabled-extensions", [e for e in disabled if e != uuid])
if uuid not in enabled:
    settings.set_strv("enabled-extensions", enabled + [uuid])
Gio.Settings.sync()
PYTHON
fi
cat >"$units/malecns-kiosk.service" <<EOF
[Unit]
Description=Fruit fly exhibit fullscreen touch and wall displays
PartOf=graphical-session.target
After=graphical-session-pre.target

[Service]
ExecStart=/usr/bin/python3 %h/.local/libexec/malecns-x2/venue-kiosk.py
Environment=GTK_IM_MODULE=ibus XMODIFIERS=@im=ibus
KillMode=mixed
Restart=always
RestartSec=5
TimeoutStopSec=10

[Install]
WantedBy=graphical-session.target
EOF
systemctl --user daemon-reload
systemctl --user enable malecns-kiosk.service
systemctl --user restart malecns-kiosk.service
