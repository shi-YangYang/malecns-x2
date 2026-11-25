#!/bin/bash
# Host side of the native Ubuntu simulator. No host network, robot devices or desktop input.
set -euo pipefail
base=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
prefix=$(realpath -e -- "$1")
out=$(realpath -e -- "$2")
name=${out##*/}
[[ $(uname -sm) == "Linux x86_64" && "$name" =~ ^live-[a-f0-9]{32}$ && -f "$out/bridge_registration.json" ]]
deps="$prefix/ros-deps"
[[ -r "$prefix/transport/transport_manifest.json" && -d "$prefix/syslib" && -r "$deps/opt/ros/humble/setup.bash" ]] || { echo 'Missing prepared native simulation runtime or private transport prefix.' >&2; exit 1; }
exec 9>"$prefix/run.lock"; flock -n 9 || { echo 'The official simulation installation is in use.' >&2; exit 1; }
exec bwrap --unshare-all --die-with-parent --new-session --cap-drop ALL \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --ro-bind /etc /etc --ro-bind /sys /sys --proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --dir /tmp/home \
  --ro-bind /usr/lib/x86_64-linux-gnu /native-hostlib --ro-bind /usr/lib/python3/dist-packages /native-hostpy \
  --ro-bind "$deps" /native-deps --ro-bind "$prefix/syslib" /usr/lib/x86_64-linux-gnu \
  --ro-bind "$prefix/pylib" /usr/lib/python3/dist-packages --ro-bind "$deps/opt/ros" /opt/ros \
  --bind "$prefix/workspace" /workspace --ro-bind "$base" /scripts --ro-bind "$base/../src/malecns_lab/exhibit" /exhibit --ro-bind "$prefix/transport" /transport \
  --dir /agibot/data/var --bind "$out" "/agibot/data/var/$name" --clearenv \
  --setenv HOME /tmp/home --setenv LANG C.UTF-8 --setenv PATH /usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin \
  --setenv DISPLAY :99 --setenv ROS_DOMAIN_ID 47 --setenv ROS_LOCALHOST_ONLY 1 --setenv RMW_IMPLEMENTATION rmw_fastrtps_cpp \
  --setenv LIBGL_ALWAYS_SOFTWARE 1 --setenv GALLIUM_DRIVER llvmpipe --setenv LP_NUM_THREADS 4 \
  --setenv OPENBLAS_NUM_THREADS 1 --setenv OMP_NUM_THREADS 2 --setenv PYTHONDONTWRITEBYTECODE 1 \
  --chdir /tmp/home /bin/bash --noprofile --norc -ec \
  'source /opt/ros/humble/setup.bash; source /workspace/aimdk/install/local_setup.bash; export PYTHONPATH="/transport/transport_src:$PYTHONPATH"; exec /usr/bin/python3 -u /scripts/live_sim/session.py "$1"' -- "/agibot/data/var/$name"
