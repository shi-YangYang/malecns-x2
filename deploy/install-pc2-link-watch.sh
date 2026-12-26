#!/bin/bash
# Install on the registered PC2 host only, never in the SDK container.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
src=$(cd "$(dirname "$0")" && pwd -P)
unit=malecns-pc2-link-watch.service
bin=/usr/local/libexec/malecns-x2
target=/etc/systemd/system/$unit
nic=/sys/class/net/develop0/device
[[ $EUID == 0 && $# == 0 && $(uname -m) == aarch64 && -d /run/systemd/system ]] || exit 2
[[ -d /home/run/.local/state/malecns-pc2 && -x /usr/bin/ping && -x /usr/sbin/ip ]]
[[ $(basename "$(readlink -f "$nic")") == 0009:04:00.0 && $(cat "$nic/vendor") == 0x10ec ]]
[[ $(basename "$(readlink -f "$nic/driver")") == r8125 && $(cat "$nic/device") == 0x8125 ]]
ip -o -4 addr show dev develop0 | grep -q ' inet 10.0.1.41/24 '
[[ ! -L "$bin" && ! -L "$target" && ! -L "$bin/pc2_link_watch.py" ]]
if [[ -e "$target" ]]; then
    grep -Fxq "ExecStart=/usr/bin/python3 -I -B -S $bin/pc2_link_watch.py" "$target"
else
    [[ ! -e "$bin/pc2_link_watch.py" ]]
fi
systemd-analyze verify "$src/$unit"
/usr/bin/python3 -I -B -S -c 'import ast, sys; ast.parse(open(sys.argv[1]).read())' "$src/pc2_link_watch.py"
install -d -o root -g root -m 0755 "$bin"
install -o root -g root -m 0644 "$src/pc2_link_watch.py" "$bin/"
install -o root -g root -m 0644 "$src/$unit" "$target"
systemctl daemon-reload
systemctl enable "$unit"
systemctl restart "$unit"
systemctl is-active "$unit"
