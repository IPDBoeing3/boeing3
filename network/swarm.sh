#!/usr/bin/env bash
# Sprint 2 network: one command to start, check, grow, shrink and cut links on the drone network.
#
#   bash network/swarm.sh up [N]       start ground control and drones 1..N (default 3)
#   bash network/swarm.sh status       who hears whom
#   bash network/swarm.sh add N        start drone N
#   bash network/swarm.sh remove N     stop and remove drone N
#   bash network/swarm.sh link-off N   cut drone N's network link (100% packet loss)
#   bash network/swarm.sh link-on N    restore drone N's link
#   bash network/swarm.sh ping         every device pings every other device
#   bash network/swarm.sh capture [S]  record S seconds of traffic with tcpdump (default 20)
#   bash network/swarm.sh check        run every Sprint 2 network test and print PASS/FAIL
#   bash network/swarm.sh logs [NAME]  follow the logs of one service (gcs, drone1, ...)
#   bash network/swarm.sh down         stop everything
set -uo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
FILES=(-f docker-compose.yml -f docker-compose.network.yml)
DC=(docker compose "${FILES[@]}" --profile network)
MAX_DRONES=3
IPS=([0]=172.28.0.10 [1]=172.28.0.11 [2]=172.28.0.12 [3]=172.28.0.13)
NAMES=([0]=gcs [1]=drone1 [2]=drone2 [3]=drone3)

need_id() {
    if [[ ! "${1:-}" =~ ^[0-9]+$ ]] || (( $1 < 1 || $1 > MAX_DRONES )); then
        echo "Give a drone number from 1 to $MAX_DRONES" >&2
        exit 2
    fi
}

running_ids() {
    local found=() i
    for ((i = 1; i <= MAX_DRONES; i++)); do
        if [[ -n "$("${DC[@]}" ps -q "drone$i" 2>/dev/null)" ]]; then found+=("$i"); fi
    done
    local IFS=,
    echo "${found[*]}"
}

status() { "${DC[@]}" exec -T gcs python3 /opt/network/status.py "$@"; }

# Codespaces also run an older firewall (iptables-legacy) that drops traffic between containers, so allow boeing3_net through it; Docker Desktop has no such firewall and skips this.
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

cmd_up() {
    local n="${1:-3}" services=(gcs) i
    need_id "$n"
    for ((i = 1; i <= n; i++)); do services+=("drone$i"); done
    "${DC[@]}" up -d "${services[@]}"
    allow_bridge_traffic
    echo "Started ${services[*]}. Drones need about 30 seconds to start talking; then run: bash network/swarm.sh status"
}

cmd_ping() {
    local ok=0 src dst
    for src in 0 1 2 3; do
        [[ -n "$("${DC[@]}" ps -q "${NAMES[$src]}" 2>/dev/null)" ]] || continue
        for dst in 0 1 2 3; do
            [[ $src == "$dst" ]] && continue
            [[ -n "$("${DC[@]}" ps -q "${NAMES[$dst]}" 2>/dev/null)" ]] || continue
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
    for i in ${2:-$(running_ids | tr , ' ')}; do expect+=" ${IPS[$i]}"; done
    CAPTURE_SECONDS="$secs" EXPECT_IPS="$expect" \
        docker compose "${FILES[@]}" --profile capture run --rm capture
}

link() {
    local id="$1" action="$2"
    need_id "$id"
    if [[ $action == off ]]; then
        "${DC[@]}" exec -T "drone$id" sudo tc qdisc replace dev eth0 root netem loss 100%
        echo "drone$id: link OFF (all packets it sends are dropped)"
    else
        "${DC[@]}" exec -T "drone$id" sudo tc qdisc del dev eth0 root 2> /dev/null || true
        echo "drone$id: link ON"
    fi
}

cmd_check() {
    local results=() name rc
    record() { results+=("$(printf '%-4s  %s' "$2" "$1")"); }
    run_test() {
        name="$1"; shift
        echo; echo "=== $name"
        if "$@"; then record "$name" PASS; else record "$name" FAIL; fi
    }

    echo "=== Starting ground control and 3 drones"
    cmd_up 3 || { echo "Could not start the network"; exit 1; }

    run_test "Ground control hears every drone" status --expect 1,2,3 --check gcs --wait 180
    run_test "Every drone pair exchanges messages" status --expect 1,2,3 --check peers --wait 60
    run_test "Every device can reach the others (ping)" cmd_ping
    run_test "Recording shows ground control and all 3 drones" cmd_capture 15 "1 2 3"

    echo; echo "=== Turning off drone3's link"
    link 3 off
    run_test "Only drone3 is lost when its link is off" status --expect 1,2 --lost 3 --wait 30
    link 3 on
    run_test "drone3 comes back when its link returns" status --expect 1,2,3 --wait 60

    echo; echo "=== Removing drone3, then adding it back"
    "${DC[@]}" stop drone3 > /dev/null 2>&1; "${DC[@]}" rm -f drone3 > /dev/null 2>&1
    run_test "Removing drone3 leaves drones 1 and 2 working" status --expect 1,2 --lost 3 --wait 30
    "${DC[@]}" up -d drone3 > /dev/null 2>&1
    run_test "Adding drone3 back rejoins the swarm" status --expect 1,2,3 --wait 180

    local stamp; stamp="$(date +%Y%m%d_%H%M%S)"
    {
        echo "Sprint 2 network check, $stamp"
        printf '%s\n' "${results[@]}"
    } > "/tmp/network-check-$stamp.txt"
    "${DC[@]}" exec -T gcs bash -c "mkdir -p /data/network/check-$stamp && cp /data/network/*.json /data/network/check-$stamp/ && cat > /data/network/check-$stamp/summary.txt" < "/tmp/network-check-$stamp.txt"

    echo; echo "================ RESULTS ================"
    printf '%s\n' "${results[@]}"
    echo "Saved in the runs volume: /data/network/check-$stamp/"
    rc=0; printf '%s\n' "${results[@]}" | grep -q '^FAIL' && rc=1
    return $rc
}

case "${1:-}" in
    up)        cmd_up "${2:-3}" ;;
    status)    up_ids="$(running_ids)"; status --expect "${up_ids:-1,2,3}" ;;
    add)       need_id "${2:-}"; "${DC[@]}" up -d "drone$2"; allow_bridge_traffic ;;
    remove)    need_id "${2:-}"; "${DC[@]}" stop "drone$2" && "${DC[@]}" rm -f "drone$2" ;;
    link-off)  link "${2:-}" off ;;
    link-on)   link "${2:-}" on ;;
    ping)      cmd_ping ;;
    capture)   cmd_capture "${2:-20}" ;;
    check)     cmd_check ;;
    logs)      "${DC[@]}" logs -f --tail 50 "${2:-gcs}" ;;
    down)      "${DC[@]}" down ;;
    *)         sed -n '2,15p' "$0"; exit 2 ;;
esac
