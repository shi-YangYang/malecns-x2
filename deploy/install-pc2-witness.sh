#!/bin/bash
# Commission once from the PC2 host (never from the exhibit PC or a vendor container).
set -eu -o pipefail
umask 077
[[ ( $# = 1 || ( $# = 2 && $2 = --upgrade-probe ) ) && $1 == SHA256:* && $(id -u) != 0 && $(uname -m) == aarch64 ]] || { echo '用法：在 PC2 上运行 install-pc2-witness.sh 已核对的SOC0主机指纹 [--upgrade-probe]'; exit 2; }
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
base="$HOME/.local/share/malecns-x2"; units="$HOME/.config/systemd/user"
mkdir -p "$base" "$units" "${XDG_RUNTIME_DIR:?}/malecns-writer-proof"
# Fail before enrolling if an unrelated installation already occupies either path.
if [[ -e "$base/writer-witness" || -L "$base/writer-witness" ]]; then [[ $(readlink -f "$base/writer-witness") == "$root" ]]; fi
if [[ -e "$units/malecns-pc2-witness.service" ]]; then cmp "$root/deploy/malecns-pc2-witness.service" "$units/malecns-pc2-witness.service"; fi
/usr/bin/python3 -B "$root/scripts/commission_pc2_witness.py" "$@"
/usr/bin/python3 -B "$root/scripts/pc2_verify_publishers.py" --enroll "$1"
[[ -L "$base/writer-witness" ]] || ln -s "$root" "$base/writer-witness"
install -m 0600 "$root/deploy/malecns-pc2-witness.service" "$units/malecns-pc2-witness.service"
systemctl --user daemon-reload
systemctl --user enable --now malecns-pc2-witness.service
if [[ ${2-} == --upgrade-probe ]]; then systemctl --user restart malecns-pc2-witness.service; fi
