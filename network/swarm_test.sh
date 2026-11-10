#!/usr/bin/env bash
# Automatic follow test. One command that:
#   1. starts a clean swarm (the last run's files are archived and every drone starts from default
#      parameters - backlog 2.2.5)
#   2. flies the radio mission ("square"), checks the followers get into the V and hold it, then cuts
#      the leader's radio: the followers must notice and fly home
#   3. flies the sensor mission ("sensor-follow") and does the same: this time the followers must keep
#      following, because they measure the leader with their own sensor
#   4. prints PASS/FAIL and saves a report with a chart of formation error in ./swarm-test-results/
#
#   bash network/swarm_test.sh        about 10 minutes
#
# Optional settings:
#   SETTLE_S=30       seconds of normal following to measure before the leader's radio is cut
#   LINK_CUT=ifdown   cut the radio by switching drone1's network interface off, for a Docker
#                     without tc/netem (the default, netem, is the same as: bash network/swarm.sh link-off 1)
#   RADIO=direct      fly without the ns-3 radio (swarm.sh picks ns-3 when the UAVLnQ image is built)
#
# The pass rules live in network/swarm_test.py. This script only uses swarm.sh's own commands
# (down, up, start, land, link-off, link-on) and does not change how the swarm works.
set -o pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
FILES=(-f docker-compose.yml -f docker-compose.network.yml)
DC=(docker compose "${FILES[@]}" --profile network)
IMAGE="${BOEING3_BASE_IMAGE:-boeing3-base:local}"
SETTLE_S="${SETTLE_S:-30}"
LINK_CUT="${LINK_CUT:-netem}"
STAMP="$(date -u +%Y%m%d_%H%M%S)"
TEST_DIR="/data/network/swarm-test-$STAMP"
OUT_DIR="swarm-test-results"

swarm() { bash network/swarm.sh "$@"; }
helper() { "${DC[@]}" exec -T gcs python3 /opt/network/swarm_test.py "$@"; }
say() { echo; echo "=== $*"; }

if ! docker info > /dev/null 2>&1; then
    echo "Docker is not running. Start Docker Desktop, wait for 'Engine running', then try again." >&2
    exit 1
fi
if ! docker image inspect "$IMAGE" > /dev/null 2>&1; then
    echo "The image $IMAGE is not built yet. Build it first: docker compose build base" >&2
    exit 1
fi

cut_radio() {
    if [[ $LINK_CUT == ifdown ]]; then
        docker exec boeing3-drone1 sudo ip link set eth0 down
    else
        swarm link-off 1 > /dev/null
    fi
}

# swarm.sh link-off prints "radio OFF" even if tc failed, so check that the cut really happened.
radio_is_cut() {
    if [[ $LINK_CUT == ifdown ]]; then
        docker exec boeing3-drone1 ip link show eth0 2> /dev/null | grep -q 'state DOWN'
    else
        docker exec boeing3-drone1 sudo tc qdisc show dev eth0 2> /dev/null | grep -q netem
    fi
}

restore_radio() {
    if [[ $LINK_CUT == ifdown ]]; then
        docker exec boeing3-drone1 sudo ip link set eth0 up
    else
        swarm link-on 1 > /dev/null
    fi
}

# fly_test LABEL MISSION TITLE
fly_test() {
    local label="$1" mission="$2"
    say "$3"
    helper mark "$TEST_DIR" "${label}_start"
    if ! swarm start "$mission" > /dev/null; then
        helper fail "$TEST_DIR" "${label}:follow" "could not start the mission '$mission'"
        return
    fi
    echo "Mission '$mission' started; waiting for drones 2 and 3 to get into formation..."
    if helper follow "$TEST_DIR" "$label" 240; then
        echo "Measuring normal following for ${SETTLE_S} s..."
        sleep "$SETTLE_S"
        helper mark "$TEST_DIR" "${label}_cut"
        cut_radio
        if radio_is_cut; then
            echo "Leader's radio cut; watching the followers..."
            helper after-cut "$TEST_DIR" "$label"
        else
            helper fail "$TEST_DIR" "${label}:cut" \
                "could not cut drone1's radio with LINK_CUT=$LINK_CUT (if this Docker has no netem, run with LINK_CUT=ifdown)"
        fi
        restore_radio
    fi
    helper mark "$TEST_DIR" "${label}_land"
    swarm land > /dev/null
    echo "Landing..."
    helper landed "$TEST_DIR" "$label" 300
}

say "Starting a clean swarm"
swarm down > /dev/null 2>&1
# The clean-up runs before the swarm starts, in a one-off container on the shared runs volume.
if ! docker run --rm -v boeing3_runs:/data -v "$PWD/network:/opt/network:ro" "$IMAGE" \
        python3 /opt/network/swarm_test.py clean "$TEST_DIR"; then
    echo "Could not clear the last run's files" >&2
    exit 1
fi
if ! swarm up 3; then
    echo "Could not start the swarm" >&2
    exit 1
fi
helper ready "$TEST_DIR" 3 240 \
    && fly_test radio square "Radio mission: followers hear the leader's position by radio" \
    && fly_test sensor sensor-follow "Sensor mission: followers find the leader with their own sensor"

say "Report"
helper report "$TEST_DIR"
rc=$?
mkdir -p "$OUT_DIR"
if "${DC[@]}" cp "gcs:$TEST_DIR" "$OUT_DIR/" > /dev/null 2>&1; then
    echo "Saved: $OUT_DIR/swarm-test-$STAMP/  (open report.md and formation.png)"
else
    echo "The results are in the runs volume: $TEST_DIR"
fi
echo "The swarm is still up (all drones on the ground). Stop it with: bash network/swarm.sh down"
exit $rc
