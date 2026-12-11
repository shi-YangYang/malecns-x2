#!/usr/bin/env bash
# Install or manage the exhibit HOST. Never logs into or provisions X2.
set -euo pipefail
repo=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
mode=${1:-}; action=${2:-up}
unit=malecns-x2.service
die() { printf '%s\n' "$*" >&2; exit 1; }
usage() { echo "用法：$0 pc2 [up|build|pack|status|logs|down] 或 $0 wired [up|status|logs|down]"; }
case "$mode/$action" in
  -h/*|--help/*) usage; exit 0;;
  pc2/up|pc2/build|pc2/pack|pc2/status|pc2/logs|pc2/down|wired/up|wired/status|wired/logs|wired/down) ;;
  *) usage >&2; exit 2;;
esac
[[ $# -le 2 ]] || { usage >&2; exit 2; }
screens() { printf '触摸板首页：http://127.0.0.1:8765/display\n壁挂大屏：http://127.0.0.1:8765/wall\n'; }
check_host() {
  [[ $(uname -s) == Linux && $(uname -m) == x86_64 && $EUID != 0 ]] ||
    die "请在 Ubuntu x86-64 展台主机上用普通用户运行。打包镜像可在 Mac 上用 pc2 build。"
}
free_port() {
  python3 -c 'import socket; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1); s.bind(("127.0.0.1",8765)); s.close()' 2>/dev/null ||
    die "本机 8765 端口已占用（或缺少 python3）。请先确认并正常退出旧展台。"
}

if [[ $mode == pc2 ]]; then
  export VENUE_UID VENUE_GID VENUE_REFERENCE VENUE_STATE VENUE_PAIR VENUE_AGENT_ENV
  VENUE_AGENT_ENV=/dev/null
  if [[ -e "$repo/.env" ]]; then VENUE_AGENT_ENV="$repo/.env"; fi
  VENUE_UID=$(id -u); VENUE_GID=$(id -g)
  VENUE_REFERENCE=${VENUE_REFERENCE:-$repo/data/malecns_v2/full_reference.npz}
  VENUE_STATE=${VENUE_STATE:-$HOME/.local/state/malecns-x2/pc2-screens}
  VENUE_PAIR=${VENUE_PAIR:-$HOME/.config/malecns-x2/wifi}
  # Pin the project name regardless of the caller's current directory/Compose project.
  # Treat the visitor guide's .env as a literal read-only file, not as Compose settings.
  compose=(docker compose --env-file /dev/null -p malecns-x2-venue -f "$repo/deploy/compose.venue.yaml")
  if [[ -n ${VENUE_VOICE_BUNDLE:-} ]]; then
    [[ "$VENUE_VOICE_BUNDLE" == /* && -r "$VENUE_VOICE_BUNDLE/dialogue.json" ]] || die "请指定本机离线 Linux 语音包的绝对目录。"
    export VENUE_VOICE_BUNDLE
    compose+=(-f "$repo/deploy/compose.voice.yaml")
  fi
  # A Docker SSH/TCP context is not the exhibit host. Do not send it this build or stop its services.
  if [[ -n ${DOCKER_CONTEXT:-} || -z ${DOCKER_HOST:-} ]]; then
    endpoint=$(docker context inspect "$(docker context show)" --format '{{.Endpoints.docker.Host}}')
  else
    endpoint=$DOCKER_HOST
  fi
  [[ "$endpoint" == unix://* ]] || die "请切到本机 Docker context（Unix socket），不要使用远程引擎。"
  case "$action" in
    build) [[ -f "$repo/scripts/start_exhibit.py" ]] || die "构建请在完整仓库内进行。"; exec "${compose[@]}" build screens;;
    pack)
      [[ -f "$repo/scripts/start_exhibit.py" ]] || die "打包请在完整仓库内进行。"
      "${compose[@]}" build screens  # Export this checkout, not whichever image last held the tag.
      mkdir -p "$repo/dist"
      tmp=$(mktemp -d "$repo/dist/.venue.XXXXXX")
      trap 'rm -rf -- "$tmp"' EXIT
      kit="$tmp/malecns-venue"
      mkdir -p "$kit/deploy"
      cp -p "$repo/deploy/"{venue.sh,compose.venue.yaml,compose.voice.yaml,install-venue-kiosk.sh,venue-kiosk.py,venue-gestures.js,venue_watch.py,venue-backend-watch.py,install-venue-watch.sh} "$kit/deploy/"
      cp -p "$repo/run" "$repo/package.json" "$kit/"
      cp -p "$repo/.env.example" "$kit/"  # Only the empty template travels with the kit.
      docker image inspect --format '{{.Id}}' malecns-x2-venue:local > "$kit/venue-image.id"
      python3 "$repo/scripts/stage_venue_nodes.py" "$kit/nodes"
      docker save -o "$kit/venue-image.tar" malecns-x2-venue:local
      COPYFILE_DISABLE=1 tar -C "$tmp" -czf "$tmp/package.tgz" malecns-venue
      name=malecns-x2-venue-linux-amd64.tgz
      python3 - "$tmp/package.tgz" "$name" > "$tmp/checksum" <<'PYHASH'
import hashlib, sys
h=hashlib.sha256()
with open(sys.argv[1], 'rb') as f:
    for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
print(h.hexdigest()+'  '+sys.argv[2])
PYHASH
      mv -f -- "$tmp/package.tgz" "$repo/dist/$name"
      mv -f -- "$tmp/checksum" "$repo/dist/$name.sha256"
      echo "$repo/dist/malecns-x2-venue-linux-amd64.tgz"; exit 0;;
    status) exec "${compose[@]}" ps --all;;
    logs) exec "${compose[@]}" logs -f --tail=80 screens;;
    down) exec "${compose[@]}" down;;
  esac
  check_host
  engine=$(docker info --format '{{.OperatingSystem}} {{json .SecurityOptions}}')
  [[ "$engine" != *"Docker Desktop"* && "$engine" != *"rootless"* ]] ||
    die "生产主机请用本机标准 Linux Docker Engine，以便浏览器使用宿主回环地址。"
  [[ "$VENUE_REFERENCE" == /* && "$VENUE_PAIR" == /* && "$VENUE_STATE" == /* ]] || die "模型、配对和状态目录请用绝对路径。"
  [[ -s "$VENUE_REFERENCE" && -r "$VENUE_REFERENCE" ]] || die "请从 9000p 复制已验证的 full_reference.npz 至 $VENUE_REFERENCE，或设置 VENUE_REFERENCE。"
  [[ -s "$VENUE_PAIR/site.json" ]] || die "请将配对输出的 9000p/ 内容放入 $VENUE_PAIR（不是 pc2/）。"
  if systemctl --user is-active --quiet "$unit" || systemctl --user is-enabled --quiet "$unit"; then
    die "有线展台服务已启动或已启用。请在停展时先执行 $0 wired down，再切换。"
  fi
  running=$("${compose[@]}" ps --status running -q screens)
  [[ -n "$running" ]] || free_port
  umask 077; mkdir -p -- "$VENUE_STATE"
  image_id=$(docker image inspect --format '{{.Id}}' malecns-x2-venue:local 2>/dev/null || :)
  if [[ -e "$repo/venue-image.id" || -e "$repo/venue-image.tar" ]]; then
    [[ -s "$repo/venue-image.tar" && -r "$repo/venue-image.id" ]] || die "离线包缺少镜像或版本标识，请重新解压。"
    expected=$(cat "$repo/venue-image.id")
    [[ "$expected" =~ ^sha256:[0-9a-f]{64}$ ]] || die "离线包镜像标识有误。"
    if [[ -n "$running" && $(docker inspect --format '{{.Image}}' "$running") != "$expected" ]]; then
      die "旧版展台仍在运行，请在停展时 pc2 down 后再升级。"
    fi
    if [[ "$image_id" != "$expected" ]]; then
      docker load -i "$repo/venue-image.tar"
      [[ $(docker image inspect --format '{{.Id}}' malecns-x2-venue:local) == "$expected" ]] || die "镜像版本与离线包不符。"
    fi
  elif [[ -z "$image_id" ]]; then
    [[ -f "$repo/scripts/start_exhibit.py" ]] || die "没有本地镜像，请使用完整离线包。"
    "${compose[@]}" build screens
  fi
  # Never replace an in-use control session. Updating version/config requires an explicit down.
  "${compose[@]}" up -d --no-recreate --no-build --pull never --wait --wait-timeout 240 screens
  screens; exit 0
fi

check_host
case "$action" in
  status) exec systemctl --user status "$unit";;
  logs) exec journalctl --user -u "$unit" -f;;
  down) exec systemctl --user disable --now "$unit";;
esac
# Use the installed native unit conventions and the site's previously commissioned SDK.
[[ "$repo" -ef "$HOME/project/malecns-x2" ]] || die "有线服务使用 ~/project/malecns-x2；请在这个位置检出仓库。"
state=$HOME/.local/state/malecns-x2
envfile=$HOME/.config/malecns-x2/venue.env
[[ -s "$repo/data/malecns_v2/full_reference.npz" && -s "$state/venue-network.json" && -s "$state/.x2-mc-wire.json" ]] ||
  die "请先准备参考图、venue-network.json 和已核验的 .x2-mc-wire.json，见 docs/展厅部署.md。"
ros=/usr/bin/python3
if [[ -e "$envfile" ]]; then
  [[ -s "$envfile" ]] || die "venue.env 为空，请填写 X2_ROS_PYTHON=/绝对路径。"
  # Same one-line literal as the site's EnvironmentFile. Do not source shell input.
  IFS= read -r line < "$envfile" || [[ -n "$line" ]]
  [[ "$line" == X2_ROS_PYTHON=/* && $(awk 'END{print NR}' "$envfile") == 1 ]] ||
    die "venue.env 应为单行 X2_ROS_PYTHON=/绝对路径（无引号）。"
  ros=${line#X2_ROS_PYTHON=}
fi
[[ -x "$ros" ]] || die "未找到现场 ROS/AimDK Python 包装器：$ros"
if command -v docker >/dev/null && docker ps -aq --filter label=com.docker.compose.project=malecns-x2-venue --filter label=com.docker.compose.service=screens 2>/dev/null | grep -q .; then
  die "PC2 展台容器仍在。请在停展时先执行 $0 pc2 down，再切换。"
fi
dest=$HOME/.config/systemd/user/$unit
if [[ -e "$dest" || -L "$dest" ]]; then
  cmp -s "$repo/deploy/$unit" "$dest" || die "现有用户服务与仓库模板不同，保留原文件，请先核对。"
fi
if systemctl --user is-active --quiet "$unit"; then
  echo "展台服务已在运行，未重新启动。"; screens; exit 0
fi
free_port
[[ -x "$repo/.venv/bin/python" ]] || python3 -m venv "$repo/.venv"
if ! "$repo/.venv/bin/python" -c 'import numpy, scipy; from tokenizers import Tokenizer; from langgraph.graph import StateGraph' >/dev/null 2>&1; then
  "$repo/.venv/bin/python" -m pip install --disable-pip-version-check -e "$repo"
fi
"$ros" "$repo/scripts/check_real_x2.py" --read-only --venue-state-dir "$state"
mkdir -p -- "$(dirname "$dest")"
[[ -e "$dest" ]] || install -m 644 "$repo/deploy/$unit" "$dest"
systemctl --user daemon-reload
systemctl --user enable --now "$unit"
screens
