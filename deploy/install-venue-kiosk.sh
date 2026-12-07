#!/bin/sh
# Install for the signed-in GNOME user: touch connector first, wall connector second.
set -eu
[ "$#" = 2 ] && [ "$1" != "$2" ] || { echo 'usage: install-venue-kiosk.sh TOUCH_OUTPUT WALL_OUTPUT' >&2; exit 2; }
for port in "$@"; do case "$port" in ''|*[!A-Za-z0-9_-]*) echo 'Invalid display connector' >&2; exit 2;; esac; done
dir="$HOME/.local/libexec/malecns-x2"
units="$HOME/.config/systemd/user"
mkdir -p "$dir" "$units"
install -m 644 "$(dirname "$0")/venue-kiosk.py" "$dir/venue-kiosk.py"
cat >"$units/malecns-kiosk.service" <<EOF
[Unit]
Description=Fruit fly exhibit fullscreen touch and wall displays
PartOf=graphical-session.target
After=graphical-session-pre.target

[Service]
ExecStart=/usr/bin/python3 %h/.local/libexec/malecns-x2/venue-kiosk.py $1 $2
Environment=GTK_IM_MODULE=ibus XMODIFIERS=@im=ibus
KillMode=mixed
Restart=on-failure
RestartSec=5
TimeoutStopSec=10

[Install]
WantedBy=graphical-session.target
EOF
systemctl --user daemon-reload
systemctl --user enable malecns-kiosk.service
systemctl --user restart malecns-kiosk.service
