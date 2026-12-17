#!/bin/bash
# Commission a separate, rootless receiver container. Never alters a vendor container.
set -eu -o pipefail
umask 077
die() { printf '%s\n' "$*" >&2; exit 1; }
[[ $# == 3 ]] || die "用法：$0 本机已核验的镜像 SDK目录 机内DDS配置.xml"
[[ $(uname -s) == Linux && $(uname -m) == aarch64 && $(id -u) != 0 ]] ||
    die "请在 PC2 宿主机上使用有 rootless Podman 的二开用户运行。"
grep -Fq 'Jetson Orin NX' /proc/device-tree/model || die "未识别到现场 PC2。"
[[ $(loginctl show-user "$(id -u)" --property=Linger --value) == yes ]] ||
    die '请管理员先为此二开用户启用 loginctl enable-linger；否则只有登录后才会启动。'
systemctl --user show-environment >/dev/null || die "二开用户的 systemd 尚未就绪。"
pod=(/usr/bin/podman --remote=false)
[[ ${1:0:1} != - ]] || die "需要本地镜像名称或 ID。"
image=$("${pod[@]}" image inspect "$1" | python3 -c 'import json,sys; i=json.load(sys.stdin)[0]; print(i.get("Id") or i["ID"])')
[[ $image =~ ^(sha256:)?[0-9a-f]{64}$ ]] || die "需要已核验的本地镜像。"
image=${image#sha256:}
repo=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
sdk=$(realpath -e -- "$2"); dds=$(realpath -e -- "$3")
[[ -r $sdk/install/local_setup.bash && -f $dds ]] || die "未找到已构建的 SDK 或机内 DDS 配置。"
unit=malecns-pc2-receiver.service; name=malecns-pc2-receiver
conf="$HOME/.config/malecns-x2"; unitdir="$HOME/.config/systemd/user"
pair="$conf/wifi"; pin="$conf/pc2-container.env"
[[ ! -e $pin && ! -L $pin && ! -e $unitdir/$unit && ! -L $unitdir/$unit ]] ||
    die "已配置接收器；未改动。日常启停请用 systemctl --user。"
if systemctl --user cat "$unit" >/dev/null 2>&1; then die "同名服务已存在；未改动。"; fi
witness="$conf/witness/public"
[[ -r "$witness/enrollment.json" ]] || die "请先完成一次本机运控板来源登记。"
runtime="${XDG_RUNTIME_DIR:?}/malecns-writer-proof"; mkdir -p "$runtime"
state=$(python3 - "$pair/site.json" <<'PY'
import json, os, sys
from pathlib import Path
p=Path(json.loads(Path(sys.argv[1]).read_text())["state_dir"])
# Mount only the dedicated private directory, never e.g. an entire home or system tree.
if (not p.is_absolute() or p != p.resolve() or not p.is_dir() or
        p.stat().st_uid != os.getuid() or p.stat().st_mode & 0o077 or
        p in (Path("/"), Path.home()) or
        ":" in str(p) or "\n" in str(p)):
    raise SystemExit("site.json 的 state_dir 须是已核验的私有状态目录（0700）。")
print(p)
PY
)
# Bind only our code, public system libraries, commissioned SDK and device description
# read-only. Only this receiver's state survives reboots. No GPU, devices, or Podman socket.
args=(--pull=never --network=host --ipc=host --cap-drop=all
      --security-opt=no-new-privileges --read-only '--tmpfs=/tmp:rw,nosuid,nodev'
      --volume="$repo/scripts:/opt/malecns-x2/scripts:ro" --volume="$repo/src:/opt/malecns-x2/src:ro"
      --volume="$repo/deploy/pc2-receiver-entrypoint.sh:/opt/pc2-entrypoint.sh:ro"
      --volume="$witness:/etc/malecns-writer-pin:ro" --volume="$runtime:/run/malecns-writer-proof:ro"
      --volume="$pair:/etc/malecns-pc2:ro" --volume="$state:$state:rw"
      --volume="$sdk:$sdk:ro" --volume=/opt/ros:/opt/ros:ro
      --volume=/usr/lib/aarch64-linux-gnu:/host-libs/aarch64-linux-gnu:ro
      --volume=/sys/firmware/devicetree/base/model:/run/malecns-pc2-device-model:ro
      --volume="$dds:/etc/ros_dds_configuration.xml:ro"
      --env="PC2_AIMDK_SETUP=$sdk/install/local_setup.bash"
      --env=FASTRTPS_DEFAULT_PROFILES_FILE=/etc/ros_dds_configuration.xml
      --env=LD_LIBRARY_PATH=/usr/local/lib:/opt/ros/humble/lib:/host-libs/aarch64-linux-gnu
      --env=ROS_LOG_DIR=/tmp/ros-log --stop-signal=SIGTERM --entrypoint=/bin/bash)
# The public g14fe2e8 SDK lacks GetMcMotions/SetMcMotion. Keep OEM bindings on PC2.
if [[ -r /agibot/software/common/share/aimdk_msgs/srv/SetMcMotion.srv && -r /agibot/software/common/share/aimdk_msgs/srv/GetMcMotions.srv ]]; then
    args+=(--volume=/agibot/software/common:/agibot/software/common:ro)
fi
# Neither this check nor podman create opens the listener or touches a control source.
"${pod[@]}" run --rm "${args[@]}" "$image" /opt/pc2-entrypoint.sh --check
cid=$("${pod[@]}" create --restart=no --name="$name" --label=io.malecns.role=pc2-receiver "${args[@]}" "$image" /opt/pc2-entrypoint.sh)
[[ $cid =~ ^[0-9a-f]{64}$ ]] || die "未取得接收器专属容器 ID。"
enabling=0
cleanup_on_error() {
    rc=$?
    (( rc )) || return 0
    trap - EXIT
    if (( enabling )); then
        # Keep the pin if a running service could not be stopped.
        systemctl --user disable --now "$unit" || exit "$rc"
    fi
    rm -f -- "$pin" "$unitdir/$unit"
    systemctl --user daemon-reload || :
    "${pod[@]}" rm "$cid" >/dev/null || :  # never force removal or address a vendor name
    exit "$rc"
}
trap cleanup_on_error EXIT
mkdir -p -- "$unitdir"
printf 'PC2_CONTAINER_ID=%s\n' "$cid" > "$pin"
install -m 644 "$repo/deploy/$unit" "$unitdir/$unit"
systemctl --user daemon-reload
# Enable for boot; do not restart an existing service or issue a movement on install.
enabling=1
systemctl --user enable --now "$unit"
printf '已配置接收器开机启动。查看监听状态：journalctl --user -u %s -b\n' "$unit"
