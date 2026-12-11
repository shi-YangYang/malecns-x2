#!/bin/sh
# Explicit host administrator install, independent of the robot and of Docker image builds.
set -eu
[ "$(id -u)" = 0 ] || { echo "Run this installer as root on the exhibit host." >&2; exit 2; }
# Only opt in the specified, already active Wi-Fi profile. Do not bounce it.
if [ "$#" -gt 0 ]; then
    [ "$#" = 1 ] && [ "$(nmcli -g GENERAL.TYPE device show "$1")" = wifi ] || {
        echo "Expected the active Wi-Fi interface name." >&2; exit 2;
    }
    uuid=$(nmcli -g GENERAL.CON-UUID device show "$1")
    [ -n "$uuid" ] && [ "$uuid" != -- ] || { echo "No active Wi-Fi profile." >&2; exit 2; }
    nmcli connection modify uuid "$uuid" connection.autoconnect yes connection.autoconnect-retries 0
fi
dir=/usr/local/libexec/malecns-x2
install -d -m 755 "$dir" /etc/opt/chrome/policies/managed
install -m 644 "$(dirname "$0")/venue-backend-watch.py" "$dir/venue-backend-watch.py"
cat >/etc/opt/chrome/policies/managed/90-malecns-kiosk.json <<'POLICY'
{
  "TranslateEnabled": false,
  "DefaultBrowserSettingEnabled": false,
  "PromotionalTabsEnabled": false,
  "DefaultNotificationsSetting": 2,
  "PasswordManagerEnabled": false
}
POLICY
cat >/etc/systemd/system/malecns-venue-watch.service <<'UNIT'
[Unit]
Description=Recover the local MaleCNS exhibit after persistent health failures
After=docker.service
ConditionPathExists=/run/docker.sock

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I /usr/local/libexec/malecns-x2/venue-backend-watch.py
TimeoutStartSec=150
NoNewPrivileges=true
ProtectHome=true
ProtectSystem=strict
PrivateTmp=true
ReadWritePaths=/run
UMask=0077
UNIT
cat >/etc/systemd/system/malecns-venue-watch.timer <<'UNIT'
[Unit]
Description=Check the local MaleCNS screens container

[Timer]
OnBootSec=180
OnUnitInactiveSec=20
AccuracySec=2

[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now malecns-venue-watch.timer
