#!/bin/bash
# PID 1 in the project-owned PC2 container; do not start an exhibit or an SDK session.
set -e
umask 077
case "$#:${1-}" in 0:|1:--check) ;; *) echo "expected no arguments or --check" >&2; exit 2;; esac
# ROS/colcon setup scripts may legitimately reference unset shell variables.
source /opt/ros/humble/setup.bash
source "${PC2_AIMDK_SETUP:?missing commissioned AimDK setup}"
if [[ ${1-} == --check ]]; then
    # Imports only: catch an incompatible or missing SDK before enabling the unit.
    /usr/bin/python3 -B -c 'import rclpy; from aimdk_msgs.msg import McCommonState, McLocomotionVelocity; from aimdk_msgs.srv import SetMcInputSource, SetMcPresetMotion; from nav_msgs.msg import Odometry'
fi
exec /usr/bin/python3 -B /opt/malecns-x2/scripts/pc2_service.py --config /etc/malecns-pc2/site.json "$@"
