#!/usr/bin/env bash
# Full-mission test (3.1.6 and 2.1.3). Its runs are also the acceptance log for 3.1.12 and the clean
# baseline that attack runs (#106) are compared against. One command that:
#   1. starts a clean swarm (the same clean start as the follow test)
#   2. checks ground control sees every drone on the ground: position, GPS and battery
#   3. flies a whole mission: takeoff, formation, FLY_S seconds of the route, landing
#   4. records the network for CAPTURE_S seconds while the swarm flies, and checks every drone shows up on
#      the radio and at ground control (network/radio_check.py)
#   5. checks ground control tracked every drone from takeoff to landing, and saw them all land
#   6. prints PASS/FAIL and saves a report in ./mission-test-results/
#   7. (Sprint 4) writes run-summary.json/.md for the run, and checks it against the clean baseline
#      (mission-test-results/baseline.json) when there is one: baseline-check.json/.md
#
#   bash network/mission_test.sh              one run, about 6 minutes
#   RUNS=3 bash network/mission_test.sh       three runs in a row, then baseline.md comparing them
#   bash network/mission_test.sh summary      rebuild baseline.md from every saved run
#
# Optional settings:
#   MISSION=square       the mission to fly (square, uavlnq or sensor-follow)
#   FLY_S=90             seconds to fly the route after the followers are in formation
#   CAPTURE_S=60         seconds of network capture, started when the followers are in formation
#   RADIO=direct         fly without the ns-3 radio
#
# The pass rules live in network/mission_test.py. Like the follow test, this only uses swarm.sh's own
# commands and does not change how the swarm works.
set -o pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
FILES=(-f docker-compose.yml -f docker-compose.network.yml)
DC=(docker compose "${FILES[@]}" --profile network)
IMAGE="${BOEING3_BASE_IMAGE:-boeing3-base:local}"
RUNS="${RUNS:-1}"
MISSION="${MISSION:-square}"
FLY_S="${FLY_S:-90}"
CAPTURE_S="${CAPTURE_S:-60}"
OUT_DIR="mission-test-results"
LABEL=radio
[[ $MISSION == sensor-follow ]] && LABEL=sensor

swarm() { bash network/swarm.sh "$@"; }
helper() { "${DC[@]}" exec -T gcs python3 /opt/network/mission_test.py "$@"; }
say() { echo; echo "=== $*"; }

if ! docker info > /dev/null 2>&1; then
    echo "Docker is not running. Start Docker Desktop, wait for 'Engine running', then try again." >&2
    exit 1
fi
if ! docker image inspect "$IMAGE" > /dev/null 2>&1; then
    echo "The image $IMAGE is not built yet. Build it first: docker compose build base" >&2
    exit 1
fi

# Runs a Python script from network/ in a one-off container, with the saved results at /results.
results_py() {
    mkdir -p "$OUT_DIR"
    docker run --rm -v "$PWD/$OUT_DIR:/results" -v "$PWD/network:/opt/network:ro" "$IMAGE" python3 "$@"
}

summary() {
    results_py /opt/network/mission_test.py summary /results
}

# Sprint 4: every saved run gets one summary file, and is checked against the clean baseline if there is one.
post_run() {
    local run="$1"
    results_py /opt/network/run_summary.py "/results/$run" > /dev/null \
        && echo "Saved: $OUT_DIR/$run/run-summary.md"
    if [[ -f $OUT_DIR/baseline.json ]]; then
        results_py /opt/network/check_baseline.py "/results/$run" /results/baseline.json | sed -n '3p'
        echo "Saved: $OUT_DIR/$run/baseline-check.md"
    else
        echo "No baseline yet: RUNS=3 with no attack builds $OUT_DIR/baseline.json; later runs are checked against it."
    fi
}

if [[ ${1:-} == summary ]]; then
    summary
    exit $?
fi

fly_mission() {
    say "Flying the '$MISSION' mission"
    helper set "$TEST_DIR" mission "$MISSION"
    helper set "$TEST_DIR" label "$LABEL"
    helper mark "$TEST_DIR" mission_start
    helper mark "$TEST_DIR" "${LABEL}_start"
    # Ground control's view, once a second, from takeoff to landing (stops when mission_landed is marked).
    "${DC[@]}" exec -T gcs python3 /opt/network/mission_test.py track "$TEST_DIR" &
    local tracker=$!
    if ! swarm start "$MISSION" > /dev/null; then
        helper fail "$TEST_DIR" follow "could not start the mission '$MISSION'"
    else
        echo "Mission started; waiting for the followers to get into formation..."
        if helper follow "$TEST_DIR" "$LABEL" 240; then
            local caplog
            caplog="$(mktemp)"
            echo "Flying the route for ${FLY_S} s and recording the network for ${CAPTURE_S} s..."
            swarm capture "$CAPTURE_S" > "$caplog" 2>&1 &
            local cap=$!
            helper fly "$TEST_DIR" "$FLY_S"
            wait "$cap"
            local pcap
            pcap="$(grep -o '/data/network/capture-[0-9_]*\.pcap' "$caplog" | tail -1)"
            [[ -z $pcap ]] && { echo "The capture did not save a file:"; cat "$caplog"; }
            helper capture "$TEST_DIR" "${pcap:-none}" "$CAPTURE_S"
            rm -f "$caplog"
        fi
    fi
    helper mark "$TEST_DIR" "${LABEL}_land"
    swarm land > /dev/null
    echo "Landing..."
    helper landed "$TEST_DIR" "$LABEL" 300
    sleep 3  # one more ground-control update after touchdown
    helper mark "$TEST_DIR" mission_landed
    wait "$tracker"
}

run_once() {
    STAMP="$(date -u +%Y%m%d_%H%M%S)"
    TEST_DIR="/data/network/mission-test-$STAMP"
    say "Run $1 of $RUNS: starting a clean swarm"
    swarm down > /dev/null 2>&1
    # The clean-up runs before the swarm starts, in a one-off container on the shared runs volume.
    if ! docker run --rm -v boeing3_runs:/data -v "$PWD/network:/opt/network:ro" "$IMAGE" \
            python3 /opt/network/mission_test.py clean "$TEST_DIR"; then
        echo "Could not clear the last run's files" >&2
        return 1
    fi
    if ! swarm up 3; then
        echo "Could not start the swarm" >&2
        return 1
    fi
    if helper ready "$TEST_DIR" 3 240 && helper gcs-ground "$TEST_DIR" 3 60; then
        fly_mission
    fi
    say "Report"
    helper report "$TEST_DIR"
    local rc=$?
    mkdir -p "$OUT_DIR"
    if "${DC[@]}" cp "gcs:$TEST_DIR" "$OUT_DIR/" > /dev/null 2>&1; then
        echo "Saved: $OUT_DIR/mission-test-$STAMP/  (open report.md)"
        post_run "mission-test-$STAMP"
    else
        echo "The results are in the runs volume: $TEST_DIR"
    fi
    return $rc
}

failed=0
for ((n = 1; n <= RUNS; n++)); do
    run_once "$n" || failed=$((failed + 1))
done
if (( RUNS > 1 )); then
    say "Baseline from every saved run"
    summary
fi
echo
echo "$((RUNS - failed)) of $RUNS runs passed every check."
echo "The swarm is still up (all drones on the ground). Stop it with: bash network/swarm.sh down"
exit $(( failed > 0 ))
