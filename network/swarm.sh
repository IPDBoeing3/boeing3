#!/usr/bin/env bash
# One command for the drone swarm: start it, fly missions, grow or shrink it, and test the network.
#
#   bash network/swarm.sh up [N]         start ground control and N drones on the ground (default 3)
#   bash network/swarm.sh size N         grow or shrink the swarm to exactly N drones (works mid-flight)
#   bash network/swarm.sh add [N]        add one drone (the next free number, or drone N)
#   bash network/swarm.sh remove [N]     remove one drone (the highest number, or drone N)
#   bash network/swarm.sh missions       list the missions you can fly
#   bash network/swarm.sh start [NAME]   take off and fly a mission (default: square)
#   bash network/swarm.sh watch          live table of what every drone is doing (Ctrl+C stops watching only)
#   bash network/swarm.sh land           stop the mission: every drone flies home and lands
#   bash network/swarm.sh status         who can hear whom on the network
#   bash network/swarm.sh link-off N     cut drone N's radio (100% packet loss)
#   bash network/swarm.sh link-on N      give drone N its radio back
#   bash network/swarm.sh ping           every device pings every other device
#   bash network/swarm.sh capture [S]    record S seconds of network traffic with tcpdump (default 20)
#   bash network/swarm.sh check          run the network tests and print PASS/FAIL
#   bash network/swarm.sh logs [NAME]    follow one container's log (gcs, air, drone1, drone2, ...)
#   bash network/swarm.sh demo           run the whole demo by itself
#   bash network/swarm.sh down           stop everything
#   bash network/swarm.sh attacks        list supported experiment attacks
#   bash network/swarm.sh run MISSION --attack ForceRTL --targets 1,3 --at SECONDS
#                                        run a managed experiment (clock starts at formation)
#
# The radio between the drones is UAVLnQ's ns-3 Wi-Fi mesh, running in an "air" container built from the
# UAVLnQ image (boeing3-uavlnq). If that image hasn't been built, the drones talk directly instead.
# Force one or the other with RADIO=ns3 or RADIO=direct, e.g.:  RADIO=direct bash network/swarm.sh up
set -o pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
# Host-side coordinator requires only Python's standard library and Docker CLI.
if [[ ${1:-} == run || ${1:-} == attacks ]]; then
    exec python3 network/experiment.py "$@"
fi
# Membership/start/stop are owned by the coordinator during a managed run.
if [[ -f .swarm-managed.lock && -z ${SWARM_MANAGED:-} ]]; then
    case "${1:-}" in
        up|down|size|add|remove|start|fly|demo|check|link-off|link-on|land)
            echo "A managed experiment owns this swarm. Stop its runner first." >&2; exit 1 ;;
    esac
fi
FILES=(-f docker-compose.yml -f docker-compose.network.yml)
DC=(docker compose "${FILES[@]}" --profile network)
IMAGE="${BOEING3_BASE_IMAGE:-boeing3-base:local}"
UAVLNQ_IMAGE="${BOEING3_UAVLNQ_IMAGE:-boeing3-uavlnq:local}"
AIR_IP=172.28.0.100
if [[ -z "${RADIO:-}" ]]; then
    # Match a swarm that is already running; otherwise use ns-3 whenever the UAVLnQ image exists.
    if [[ -n "$(docker ps -q -f name=^/boeing3-air$)" ]]; then RADIO=ns3
    elif [[ -n "$(docker ps -q --filter label=boeing3.drone)" ]]; then RADIO=direct
    elif docker image inspect "$UAVLNQ_IMAGE" > /dev/null 2>&1; then RADIO=ns3
    else RADIO=direct
    fi
fi
MAX_DRONES=20  # addresses 172.28.0.11 to .30; Docker keeps .192 and up for itself

# ---------------------------------------------------------------- drone containers
drone_ip() { echo "172.28.0.$((10 + $1))"; }

# Drones start in a row, about 13 m apart, heading east from the first one.
drone_home() { awk -v i="$1" 'BEGIN { printf "37.22960,%.5f,634,0", -80.41390 + 0.00015 * (i - 1) }'; }

need_id() {
    if [[ ! "$1" =~ ^[0-9]+$ ]] || (( $1 < 1 || $1 > MAX_DRONES )); then
        echo "Give a drone number from 1 to $MAX_DRONES" >&2
        exit 2
    fi
}

# Numbers of the drones that are running, lowest first, one per line.
drone_ids() {
    docker ps --filter label=boeing3.drone --format '{{.Label "boeing3.drone"}}' | sort -n
}

running_ids() { drone_ids | paste -sd, -; }

drone_running() { drone_ids | grep -qx "$1"; }

start_drone() {
    local i="$1" qgc=()
    drone_running "$i" && return 0
    docker rm -f "boeing3-drone$i" > /dev/null 2>&1
    if [[ -n "${QGC:-}" ]]; then qgc=(-e "QGC=$QGC"); fi
    docker run -d --name "boeing3-drone$i" --hostname "drone$i" --label "boeing3.drone=$i" \
        --network boeing3_net --ip "$(drone_ip "$i")" \
        --cap-add NET_ADMIN --cap-add NET_RAW --add-host host.docker.internal:host-gateway \
        -v boeing3_runs:/data -v "$PWD/network:/opt/network:ro" \
        -e "SYSID=$i" -e "NODE_IP=$(drone_ip "$i")" -e "HOME_LOCATION=$(drone_home "$i")" \
        -e "RADIO=$RADIO" -e "AIR_IP=$AIR_IP" "${qgc[@]}" \
        "$IMAGE" bash /opt/network/drone.sh > /dev/null || return 1
    echo "drone$i started at $(drone_ip "$i")"
}

# The "air": UAVLnQ's ns-3 Wi-Fi mesh, which carries every message between the drones.
start_air() {
    [[ $RADIO == ns3 ]] || return 0
    [[ -n "$(docker ps -q -f name=^/boeing3-air$)" ]] && return 0
    docker rm -f boeing3-air > /dev/null 2>&1
    if ! docker image inspect "$UAVLNQ_IMAGE" > /dev/null 2>&1; then
        echo "RADIO=ns3 needs the UAVLnQ image. Build it with:" >&2
        echo "  docker compose -f docker-compose.yml -f docker-compose.uavlnq.yml build uavlnq" >&2
        return 1
    fi
    docker run -d --name boeing3-air --hostname air --label boeing3.air=1 \
        --network boeing3_net --ip "$AIR_IP" -v boeing3_runs:/data \
        -e "RADIO_RUN_ID=${RADIO_RUN_ID:-}" -e "RADIO_EXPERIMENT=${RADIO_EXPERIMENT:-}" \
        -e "RADIO_CAPACITY=${RADIO_CAPACITY:-20}" -e "RADIO_TEST_DROP=${RADIO_TEST_DROP:-}" \
        "$UAVLNQ_IMAGE" bash -c 'args=();
            [[ -n "$RADIO_RUN_ID" ]] && args+=(--runId="$RADIO_RUN_ID");
            [[ -n "$RADIO_EXPERIMENT" ]] && args+=(--experiment="$RADIO_EXPERIMENT");
            [[ -n "$RADIO_TEST_DROP" ]] && args+=(--testDropAttackReceivers="$RADIO_TEST_DROP");
            exec "$UAVLNQ_SWARM_AIR_BIN" --world=/data/world --status=/data/network/air.json --maxDrones="$RADIO_CAPACITY" "${args[@]}"' \
        > /dev/null || return 1
    echo "air started at $AIR_IP: UAVLnQ's ns-3 Wi-Fi mesh"
}

stop_drone() {
    docker rm -f "boeing3-drone$1" > /dev/null 2>&1 && echo "drone$1 removed"
}

# Run a command inside ground control or a drone.
in_node() {
    local name="$1"; shift
    if [[ $name == gcs ]]; then "${DC[@]}" exec -T gcs "$@"; else docker exec "boeing3-$name" "$@"; fi
}

in_gcs() { in_node gcs "$@"; }

gcs_running() { [[ -n "$("${DC[@]}" ps -q gcs 2> /dev/null)" ]]; }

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

# ---------------------------------------------------------------- missions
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
    params = dict(missions[name])
    if params.get("pattern") == "search":
        params["origin"] = [float(v) for v in sys.argv[3].split(",")[:2]]
        params["participants"] = list(range(1, int(sys.argv[4]) + 1))
    if params.get("route_file"):
        # Same format as UAVLnQ's mission files: drone,east,north,up - the leader's lines are drone 1.
        try:
            lines = open(params["route_file"]).read().split()
        except OSError:
            sys.exit(f"Can't read {params['route_file']}. It should be uavlnq/mission/mission-drone-1.pln "
                     "in the repo; restart the swarm with: bash network/swarm.sh down && bash network/swarm.sh up")
        params["route"] = [[float(v) for v in ln.split(",")[1:4]] for ln in lines if ln.split(",")[0] == "1"]
        if not params["route"]:
            sys.exit(f"No waypoints for drone 1 in {params['route_file']}")
    state = {"active": True, "name": name, "params": params, "started": time.strftime("%H:%M:%S")}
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

mission_running() {
    in_gcs python3 -c 'import json,sys; sys.exit(0 if json.load(open("/data/network/mission.json")).get("active") else 1)' 2> /dev/null
}

# ---------------------------------------------------------------- commands
cmd_up() {
    local n="${1:-3}" i
    need_id "$n"
    if (( n > 10 )); then echo "Note: $n drones is a lot for one laptop; each one runs its own autopilot."; fi
    # --pull never: always use the image built on this machine.
    # --remove-orphans clears drones left over from the older setup that listed them in the compose file.
    if ! "${DC[@]}" up -d --pull never --remove-orphans gcs; then
        echo "Could not start. Build the image first: docker compose build base" >&2
        return 1
    fi
    allow_bridge_traffic
    # A fresh swarm starts on the ground, even if a mission was running when it was last stopped.
    if [[ -z "$(running_ids)" ]]; then set_mission stop "network started" > /dev/null; fi
    start_air || return 1
    for ((i = 1; i <= n; i++)); do start_drone "$i" || return 1; done
    echo
    if [[ $RADIO == ns3 ]]; then echo "Radio: UAVLnQ's ns-3 Wi-Fi mesh"; else echo "Radio: direct over the Docker network"; fi
    echo "Ground control and $n drones are up. Give them about 60 s to get GPS, then:"
    echo "  bash network/swarm.sh start      # fly the default mission"
    echo "  bash network/swarm.sh watch      # see what each drone is doing"
}

cmd_add() {
    local i="$1"
    gcs_running || { echo "Start the swarm first: bash network/swarm.sh up" >&2; return 1; }
    if [[ -z "$i" ]]; then
        # The lowest free number, so a removed drone's slot gets filled first.
        for ((i = 1; i <= MAX_DRONES; i++)); do drone_running "$i" || break; done
    fi
    need_id "$i"
    if drone_running "$i"; then echo "drone$i is already in the swarm"; return 0; fi
    start_drone "$i" || return 1
    if mission_running; then
        echo "A mission is running, so drone$i will take off and join the formation once it has GPS (about 60 s)."
    fi
}

cmd_remove() {
    local i="$1"
    if [[ -z "$i" ]]; then i="$(drone_ids | tail -1)"; fi
    if [[ -z "$i" ]]; then echo "No drones are running"; return 0; fi
    need_id "$i"
    stop_drone "$i" || echo "drone$i was not running"
}

cmd_size() {
    local n="$1" i
    [[ "$n" =~ ^[0-9]+$ ]] && (( n <= MAX_DRONES )) || { echo "Give a size from 0 to $MAX_DRONES" >&2; exit 2; }
    gcs_running || { cmd_up "$n"; return; }
    start_air || return 1
    for i in $(drone_ids); do (( i > n )) && stop_drone "$i"; done
    for ((i = 1; i <= n; i++)); do start_drone "$i" || return 1; done
    echo "The swarm now has $n drones."
    if (( n > 0 )) && mission_running; then echo "New drones take off and join the formation once they have GPS (about 60 s)."; fi
}

cmd_missions() {
    in_gcs python3 - << 'PY'
import json
for name, m in json.load(open("/opt/network/missions.json")).items():
    print(f"  {name:12} {m.get('description', '')}")
    size = f", {m['size_m']:.0f} m" if "size_m" in m else ""
    print(f"  {'':12} {m['laps']} laps{size}, {m['altitude_m']:.0f} m high, {m['speed_ms']:.0f} m/s")
PY
    echo "Fly one with: bash network/swarm.sh start NAME"
}

cmd_start() {
    local name="${1:-square}"
    if [[ $name == search ]]; then
        if [[ -z ${SWARM_MANAGED:-} || -z ${2:-} ]]; then
            echo "Use: bash network/swarm.sh run search --point EAST,NORTH" >&2
            return 1
        fi
        set_mission start "$name" "$(drone_home 1)" "$2" || return 1
    else
        set_mission start "$name" || return 1
    fi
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
    local ok=0 nodes src dst dst_ip
    nodes="gcs $(drone_ids | sed 's/^/drone/' | tr '\n' ' ')"
    for src in $nodes; do
        for dst in $nodes; do
            [[ $src == "$dst" ]] && continue
            if [[ $dst == gcs ]]; then dst_ip=172.28.0.10; else dst_ip="$(drone_ip "${dst#drone}")"; fi
            if in_node "$src" sudo ping -c 1 -W 2 "$dst_ip" > /dev/null 2>&1; then
                echo "  $src -> $dst ($dst_ip): reachable"
            else
                echo "  $src -> $dst ($dst_ip): NOT reachable"
                ok=1
            fi
        done
    done
    return $ok
}

cmd_capture() {
    local secs="${1:-20}" expect="172.28.0.10" i
    for i in ${2:-$(drone_ids)}; do expect="$expect $(drone_ip "$i")"; done
    CAPTURE_SECONDS="$secs" EXPECT_IPS="$expect" docker compose "${FILES[@]}" --profile capture run --rm capture
}

link() {
    need_id "$1"
    if [[ $2 == off ]]; then
        in_node "drone$1" sudo tc qdisc replace dev eth0 root netem loss 100%
        echo "drone$1: radio OFF (everything it sends is dropped)"
    else
        in_node "drone$1" sudo tc qdisc del dev eth0 root 2> /dev/null
        echo "drone$1: radio ON"
    fi
}

cmd_logs() {
    local name="${1:-gcs}"
    if [[ $name == gcs ]]; then "${DC[@]}" logs -f --tail 50 gcs; else docker logs -f --tail 50 "boeing3-$name"; fi  # gcs, air, drone1, ...
}

cmd_down() {
    local i
    for i in $(drone_ids); do stop_drone "$i"; done
    docker rm -f boeing3-air > /dev/null 2>&1 && echo "air removed"
    "${DC[@]}" down --remove-orphans
}

# ---------------------------------------------------------------- the demo
BANNER=""

refresh() {
    clear
    printf '%s\n\n' "$BANNER"
    in_gcs python3 /opt/network/status.py --flight
}

# Show the live table for a number of seconds.
show_for() {
    local end=$((SECONDS + $1))
    while (( SECONDS < end )); do refresh; sleep 3; done
}

# Show the live table until a status.py check passes (or the time runs out).
show_until() {
    local end=$((SECONDS + $1)); shift
    while (( SECONDS < end )); do
        refresh
        in_gcs python3 /opt/network/status.py "$@" && return 0
        sleep 3
    done
    return 1
}

part() {
    BANNER="$(printf '==================================================================\n  %s\n  %s\n==================================================================' "$1" "$2")"
    refresh
}

cmd_demo() {
    part "PART 1 of 4  -  The swarm starts" \
         "Ground control and 3 drones start on the ground. Radio between the drones: $( [[ $RADIO == ns3 ]] && echo "UAVLnQ's ns-3 Wi-Fi mesh" || echo "direct Docker network")."
    cmd_size 3 > /dev/null || return 1
    if [[ -n "$(in_gcs python3 -c 'import json; print(json.load(open("/data/network/mission.json")).get("active") or "")' 2> /dev/null)" ]]; then
        set_mission stop "demo restarting" > /dev/null
    fi
    show_until 300 --done
    show_until 240 --ready 3 || { echo "The drones did not get GPS in time. Check: bash network/swarm.sh logs drone1"; return 1; }
    show_for 5

    part "PART 2 of 4  -  Adding and removing a drone" \
         "One command adds drone 4: its container starts and it joins the network. Then it is removed."
    cmd_add 4 > /dev/null
    show_until 120 --ready 4
    show_for 8
    BANNER="$BANNER
  ...removing drone 4"
    cmd_remove 4 > /dev/null
    show_for 10

    part "PART 3 of 4  -  UAVLnQ's mission" \
         "The leader flies the route from uavlnq/mission/mission-drone-1.pln. The followers hear its position by radio and hold a V."
    cmd_start uavlnq > /dev/null || return 1
    show_until 600 --done

    part "PART 4 of 4  -  Followers sense the leader" \
         "The leader sends nothing. Each follower finds it with an onboard sensor (distance + direction, 150 m range) and follows."
    cmd_start sensor-follow > /dev/null || return 1
    show_until 600 --done

    part "DEMO COMPLETE" "Every drone has landed. Run 'bash network/swarm.sh down' to stop the swarm."
}

cmd_check() {
    local results=() stamp
    run_test() {
        local name="$1"; shift
        echo; echo "=== $name"
        if "$@"; then results+=("PASS  $name"); else results+=("FAIL  $name"); fi
    }

    echo "=== Starting ground control and 3 drones"
    cmd_size 3 || exit 1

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
    stop_drone 3
    run_test "Removing drone3 leaves drones 1 and 2 working" status --expect 1,2 --lost 3 --wait 30
    start_drone 3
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
    size)      cmd_size "${2:-}" ;;
    add)       cmd_add "${2:-}" ;;
    remove)    cmd_remove "${2:-}" ;;
    missions)  cmd_missions ;;
    start|fly) cmd_start "${2:-square}" "${3:-}" ;;
    watch)     cmd_watch ;;
    land)      set_mission stop "land command" && echo "Landing: every drone is flying home." ;;
    status)    ids="$(running_ids)"; status --expect "${ids:-1,2,3}" ;;
    link-off)  link "${2:-}" off ;;
    link-on)   link "${2:-}" on ;;
    ping)      cmd_ping ;;
    capture)   cmd_capture "${2:-20}" ;;
    check)     cmd_check ;;
    logs)      cmd_logs "${2:-gcs}" ;;
    demo)      cmd_demo ;;
    down)      cmd_down ;;
    *)         sed -n '2,24p' "$0"; exit 2 ;;
esac
