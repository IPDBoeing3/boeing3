#!/usr/bin/env bash
# Sprint 2 network: starts one drone container - the ArduCopter simulator plus the agent that shares its position with the other drones.
set -euo pipefail

: "${SYSID:?SYSID must be set}"
GCS_IP="${GCS_IP:-172.28.0.10}"
HOME_LOCATION="${HOME_LOCATION:-37.22960,-80.41390,634,0}"
ARDUPILOT_HOME="${ARDUPILOT_HOME:-/opt/ardupilot}"
DIR="/data/drone$SYSID"
mkdir -p "$DIR" /data/network
cd "$DIR"

# Telemetry goes to ground control on serial0 and to this container's swarm agent on serial1.
LINKS=(--serial0 "udpclient:$GCS_IP:14550" --serial1 "udpclient:127.0.0.1:14560")

# A third copy goes straight to QGroundControl on the laptop, when the laptop can be reached.
# QGC_IP="$(getent ahostsv4 host.docker.internal 2>/dev/null | awk 'NR==1 {print $1}')"
# if [[ "${QGC:-auto}" != "off" && -n "$QGC_IP" ]]; then
#    LINKS+=(--serial2 "udpclient:$QGC_IP:14550")
#    echo "drone$SYSID: also sending to QGroundControl at $QGC_IP:14550"
# fi

# QGC=off disables the copy; QGC=host[:port] sets its destination.
# Otherwise, use Docker's host gateway when available.
QGC_TARGET="${QGC:-auto}"
if [[ "$QGC_TARGET" == auto ]]; then
    QGC_TARGET="$(getent ahostsv4 host.docker.internal 2>/dev/null | awk 'NR==1 {print $1}')"
fi
if [[ "$QGC_TARGET" != off && -n "$QGC_TARGET" ]]; then
    if [[ "$QGC_TARGET" == *:* ]]; then
        QGC_IP="${QGC_TARGET%:*}"
        QGC_PORT="${QGC_TARGET##*:}"
    else
        QGC_IP="$QGC_TARGET"
        QGC_PORT=14550
    fi
    LINKS+=(--serial2 "udpclient:$QGC_IP:$QGC_PORT")
    echo "drone$SYSID: also sending to QGroundControl at $QGC_IP:$QGC_PORT"
fi

arducopter --model + --speedup 1 -I0 --sysid "$SYSID" --home "$HOME_LOCATION" \
    --defaults "$ARDUPILOT_HOME/Tools/autotest/default_params/copter.parm" \
    "${LINKS[@]}" > "$DIR/arducopter.log" 2>&1 &
SITL_PID=$!

python3 -u /opt/network/swarm_link.py &
LINK_PID=$!

# Stop both processes together so `docker compose stop` removes the drone in about a second.
trap 'kill "$SITL_PID" "$LINK_PID" 2>/dev/null || true; exit 0' TERM INT
wait -n "$SITL_PID" "$LINK_PID"
echo "drone$SYSID: a process stopped (see $DIR/arducopter.log); shutting down" >&2
kill "$SITL_PID" "$LINK_PID" 2>/dev/null || true
exit 1
