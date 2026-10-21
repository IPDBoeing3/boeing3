#!/usr/bin/env bash
# One command for the drone swarm: start it, fly missions, add and remove drones, and test the network.
#
#   bash network/swarm.sh up [N]       start ground control and drones 1..N on the ground (default 3, max 5)
#   bash network/swarm.sh missions     list the missions you can fly
#   bash network/swarm.sh start [NAME] take off and fly a mission (default: square)
#   bash network/swarm.sh watch        live table of what every drone is doing (Ctrl+C stops watching only)
#   bash network/swarm.sh add N        add drone N; if a mission is running it takes off and joins the formation
#   bash network/swarm.sh remove N     remove drone N (it disappears, even mid-flight)
#   bash network/swarm.sh land         stop the mission: every drone flies home and lands
#   bash network/swarm.sh status       who can hear whom on the network
#   bash network/swarm.sh link-off N   cut drone N's radio (100% packet loss)
#   bash network/swarm.sh link-on N    give drone N its radio back
#   bash network/swarm.sh ping         every device pings every other device
#   bash network/swarm.sh capture [S]  record S seconds of network traffic with tcpdump (default 20)
#   bash network/swarm.sh check        run the network tests and print PASS/FAIL
#   bash network/swarm.sh logs [NAME]  follow one container's log (gcs, drone1, ...)
#   bash network/swarm.sh down         stop everything
set -o pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
FILES=(-f docker-compose.yml -f docker-compose.network.yml)
DC=(docker compose "${FILES[@]}" --profile network)
MAX_DRONES=5
NAMES=(gcs drone1 drone2 drone3 drone4 drone5)
IPS=(172.28.0.10 172.28.0.11 172.28.0.12 172.28.0.13 172.28.0.14 172.28.0.15)

need_id() {
    if [[ ! "$1" =~ ^[0-9]+$ ]] || (( $1 < 1 || $1 > MAX_DRONES )); then
        echo "Give a drone number from 1 to $MAX_DRONES" >&2
        exit 2
    fi
}

is_running() { [[ -n "$("${DC[@]}" ps -q "$1" 2> /dev/null)" ]]; }

running_ids() {
    local ids="" i
    for ((i = 1; i <= MAX_DRONES; i++)); do
        if is_running "drone$i"; then ids="$ids,$i"; fi
    done
    echo "${ids#,}"
}

in_gcs() { "${DC[@]}" exec -T gcs "$@"; }

# Codespaces run an older firewall (iptables-legacy) that drops traffic between containers, so let boeing3_net through.
# Docker Desktop on Mac/Windows has no such firewall, so this does nothing there.
allow_bridge_traffic() {
    command -v iptables-legacy > /dev/null 2>&1 || return 0
    sudo -n true 2> /dev/null || return 0
    local br
    br="br-$(docker network inspect boeing3_net -f '{{.Id}}' 2> /dev/null | cut -c1-12)"
    [[ "$br" != "br-" ]] || return 0
    sudo iptables-legacy -C FORWARD -i "$br" -o "$br" -j ACCEPT 2> /dev/null \
        || sudo iptables-legacy -I FORWARD -i "$br" -o "$br" -j ACCEPT
    if sudo iptables -L DOCKER-USER -n > /dev/null 2>&1; then
        sudo iptables -C DOCKER-USER -i "$br" -o "$br" -j ACCEPT 2> /dev/null \
            || sudo iptables -I DOCKER-USER -i "$br" -o "$br" -j ACCEPT
    fi
}

# Writes /data/network/mission.json, which every drone reads once a second.
set_mission() {
    in_gcs python3 - "$@" << 'PY'
import json, os, sys, time
action, name = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "")
path = "/data/network/mission.json"
if action == "start":
    missions = json.load(open("/opt/network/missions.json"))
    if name not in missions:
        sys.exit(f"No mission called '{name}'. Choose one of: {', '.join(missions)}")
    state = {"active": True, "name": name, "params": missions[name], "started": time.strftime("%H:%M:%S")}
else:
    try:
        state = json.load(open(path))
    except (OSError, ValueError):
        state = {}
    state.update({"active": False, "reason": name})
state["id"] = f"{time.time():.3f}"
with open(path + ".tmp", "w") as f:
    json.dump(state, f, indent=2)
os.replace(path + ".tmp", path)
PY
}

cmd_up() {
    local n="${1:-3}" services=() i
    need_id "$n"
    for ((i = 1; i <= n; i++)); do services+=("drone$i"); done
    # --pull never: always use the image built on this machine.
    if ! "${DC[@]}" up -d --pull never gcs; then
        echo "Could not start. Build the image first: docker compose build base" >&2
        return 1
    fi
    # A fresh swarm starts on the ground, even if a mission was running when it was last stopped.
    if [[ -z "$(running_ids)" ]]; then set_mission stop "network started" > /dev/null; fi
    "${DC[@]}" up -d --pull never "${services[@]}" || return 1
    allow_bridge_traffic
    echo
    echo "Ground control and ${services[*]} are up. Give them about 60 s to get GPS, then:"
    echo "  bash network/swarm.sh start      # fly the default mission"
    echo "  bash network/swarm.sh watch      # see what each drone is doing"
}

cmd_add() {
    need_id "$1"
    "${DC[@]}" up -d --pull never "drone$1" || return 1
    allow_bridge_traffic
    if in_gcs python3 -c 'import json,sys; sys.exit(0 if json.load(open("/data/network/mission.json")).get("active") else 1)' 2> /dev/null; then
        echo "drone$1 added. A mission is running, so it will take off and join the formation once it has GPS (about 60 s)."
    else
        echo "drone$1 added. It will fly with the swarm on the next: bash network/swarm.sh start"
    fi
}

cmd_remove() {
    need_id "$1"
    "${DC[@]}" stop -t 2 "drone$1" > /dev/null && "${DC[@]}" rm -f "drone$1" > /dev/null
    echo "drone$1 removed."
}

cmd_missions() {
    in_gcs python3 - << 'PY'
import json
for name, m in json.load(open("/opt/network/missions.json")).items():
    print(f"  {name:12} {m.get('description', '')}")
    print(f"  {'':12} {m['laps']} laps, {m['size_m']:.0f} m, {m['altitude_m']:.0f} m high, {m['speed_ms']:.0f} m/s")
PY
    echo "Fly one with: bash network/swarm.sh start NAME"
}

cmd_start() {
    local name="${1:-square}"
    set_mission start "$name" || return 1
    echo "Mission '$name' started. Drones take off within a few seconds; follow along with: bash network/swarm.sh watch"
}

cmd_watch() {
    while true; do
        clear
        date "+%H:%M:%S   (Ctrl+C stops watching; the drones keep flying)"
        in_gcs python3 /opt/network/status.py --flight
        sleep 2
    done
}

status() { in_gcs python3 /opt/network/status.py "$@"; }

cmd_ping() {
    local ok=0 src dst
    for src in 0 1 2 3 4 5; do
        is_running "${NAMES[$src]}" || continue
        for dst in 0 1 2 3 4 5; do
            [[ $src == "$dst" ]] && continue
            is_running "${NAMES[$dst]}" || continue
            if "${DC[@]}" exec -T "${NAMES[$src]}" sudo ping -c 1 -W 2 "${IPS[$dst]}" > /dev/null 2>&1; then
                echo "  ${NAMES[$src]} -> ${NAMES[$dst]} (${IPS[$dst]}): reachable"
            else
                echo "  ${NAMES[$src]} -> ${NAMES[$dst]} (${IPS[$dst]}): NOT reachable"
                ok=1
            fi
        done
    done
    return $ok
}

cmd_capture() {
    local secs="${1:-20}" expect="${IPS[0]}" i
    for i in ${2:-$(running_ids | tr , ' ')}; do expect="$expect ${IPS[$i]}"; done
    CAPTURE_SECONDS="$secs" EXPECT_IPS="$expect" docker compose "${FILES[@]}" --profile capture run --rm capture
}

link() {
    need_id "$1"
    if [[ $2 == off ]]; then
        "${DC[@]}" exec -T "drone$1" sudo tc qdisc replace dev eth0 root netem loss 100%
        echo "drone$1: radio OFF (everything it sends is dropped)"
    else
        "${DC[@]}" exec -T "drone$1" sudo tc qdisc del dev eth0 root 2> /dev/null
        echo "drone$1: radio ON"
    fi
}

cmd_check() {
    local results=() stamp
    run_test() {
        local name="$1"; shift
        echo; echo "=== $name"
        if "$@"; then results+=("PASS  $name"); else results+=("FAIL  $name"); fi
    }

    echo "=== Starting ground control and 3 drones"
    cmd_up 3 || exit 1

    run_test "Ground control hears every drone" status --expect 1,2,3 --check gcs --wait 180
    run_test "Every drone pair exchanges messages" status --expect 1,2,3 --check peers --wait 60
    run_test "Every device can reach the others (ping)" cmd_ping
    run_test "Recording shows ground control and all 3 drones" cmd_capture 15 "1 2 3"

    echo; echo "=== Turning off drone3's radio"
    link 3 off
    run_test "Only drone3 is lost when its radio is off" status --expect 1,2 --lost 3 --wait 30
    link 3 on
    run_test "drone3 comes back when its radio returns" status --expect 1,2,3 --wait 60

    echo; echo "=== Removing drone3, then adding it back"
    cmd_remove 3
    run_test "Removing drone3 leaves drones 1 and 2 working" status --expect 1,2 --lost 3 --wait 30
    "${DC[@]}" up -d --pull never drone3 > /dev/null 2>&1
    run_test "Adding drone3 back rejoins the swarm" status --expect 1,2,3 --wait 180

    stamp="$(date +%Y%m%d_%H%M%S)"
    printf '%s\n' "Network check, $stamp" "${results[@]}" \
        | in_gcs bash -c "mkdir -p /data/network/check-$stamp && cp /data/network/*.json /data/network/check-$stamp/ && cat > /data/network/check-$stamp/summary.txt"

    echo; echo "================ RESULTS ================"
    printf '%s\n' "${results[@]}"
    echo "Saved in the runs volume: /data/network/check-$stamp/"
    ! printf '%s\n' "${results[@]}" | grep -q '^FAIL'
}

case "${1:-}" in
    up)        cmd_up "${2:-3}" ;;
    missions)  cmd_missions ;;
    start|fly) cmd_start "${2:-square}" ;;
    watch)     cmd_watch ;;
    add)       cmd_add "${2:-}" ;;
    remove)    cmd_remove "${2:-}" ;;
    land)      set_mission stop "land command" && echo "Landing: every drone is flying home." ;;
    status)    ids="$(running_ids)"; status --expect "${ids:-1,2,3}" ;;
    link-off)  link "${2:-}" off ;;
    link-on)   link "${2:-}" on ;;
    ping)      cmd_ping ;;
    capture)   cmd_capture "${2:-20}" ;;
    check)     cmd_check ;;
    logs)      "${DC[@]}" logs -f --tail 50 "${2:-gcs}" ;;
    down)      "${DC[@]}" down ;;
    *)         sed -n '2,19p' "$0"; exit 2 ;;
esac
