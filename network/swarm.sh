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
#   bash network/swarm.sh attack NAME    inject a simulated attack: ghost-drones, battery-spoof [N], location-spoof [N], link-jam N, ghost-flood [IDS], heartbeat-flood [HZ], leader-spoof [LAT LON ALT], force-disarm N, flight-terminate N, force-rtl N, set-home N [LAT LON ALT], speed-manip N [SPEED], mission-inject N [LAT LON ALT]; 'attack off' stops it
#   bash network/swarm.sh attack-log [save]  show the attack log (save: copy it into attacks/log/ as evidence)
#   bash network/swarm.sh mission-log [save] show the latest mission log (save: copy it into logs/missions/)
#   bash network/swarm.sh demo           run the whole demo by itself
#   bash network/swarm.sh down           stop everything
#
# The radio between the drones is UAVLnQ's ns-3 Wi-Fi mesh, running in an "air" container built from the
# UAVLnQ image (boeing3-uavlnq). If that image hasn't been built, the drones talk directly instead.
# Force one or the other with RADIO=ns3 or RADIO=direct, e.g.:  RADIO=direct bash network/swarm.sh up
set -o pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
FILES=(-f docker-compose.yml -f docker-compose.network.yml)
DC=(docker compose "${FILES[@]}" --profile network)
IMAGE="${BOEING3_BASE_IMAGE:-boeing3-base:local}"
UAVLNQ_IMAGE="${BOEING3_UAVLNQ_IMAGE:-boeing3-uavlnq:local}"
AIR_IP=172.28.0.100
ATTACKER_IP=172.28.0.101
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
        "$UAVLNQ_IMAGE" bash -c '"$UAVLNQ_SWARM_AIR_BIN" --world=/data/world --status=/data/network/air.json --attackControl=/data/network/attack.json --attackLog=/data/network/attack.log' \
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

# ---------------------------------------------------------------- attacks (all simulated)
# Writes /data/network/attack.json, which the attacker container reads once a second. Everything here is
# console-only: the attacker injects fake MAVLink straight to QGroundControl (UDP 14550), never to a drone
# or an autopilot, so what the operator sees changes but how the swarm flies does not.
set_attack() {
    in_gcs python3 - "$@" << 'PY'
import json, os, sys, time
args = sys.argv[1:]
action = args[0]
path = "/data/network/attack.json"
if action == "ghost-drones":
    # Phantom vehicles at a plausible spot just off the swarm's take-off row (drone 1 home is 37.22960, -80.41390),
    # about 25 m up. The attacker spreads them a few metres apart from here.
    doc = {"attack": "ghost-drones", "active": True, "ids": [51, 52, 53],
           "lat": 37.23010, "lon": -80.41320, "alt_amsl": 659.0, "rel_alt": 25.0}
elif action == "battery-spoof":
    target = int(args[1]) if len(args) > 1 and args[1] else 2
    # A critical level: about 5% left at roughly 11 V, low enough that QGroundControl raises its battery warning.
    doc = {"attack": "battery-spoof", "active": True, "target": target, "remaining": 5, "voltage_v": 11.0}
elif action == "location-spoof":
    target = int(args[1]) if len(args) > 1 and args[1] else 2
    # Default a fixed point about 500 m north of the field (0.0045 deg of latitude ~ 500 m) when none is given.
    lat = float(args[2]) if len(args) > 2 and args[2] else 37.23410
    lon = float(args[3]) if len(args) > 3 and args[3] else -80.41390
    alt = float(args[4]) if len(args) > 4 and args[4] else 654.0
    doc = {"attack": "location-spoof", "active": True, "target": target,
           "lat": lat, "lon": lon, "alt_amsl": alt, "rel_alt": 20.0}
elif action == "link-jam":
    # The swarm radio (ns-3 "air") drops this drone's traffic in both directions, by system id.
    doc = {"attack": "link-jam", "active": True, "target": int(args[1])}
elif action == "ghost-flood":
    # Fake drones broadcast into the mesh. Default sysids 51-53 at a plausible spot just off the swarm.
    ids = [int(x) for x in args[1].split(",")] if len(args) > 1 and args[1] else [51, 52, 53]
    doc = {"attack": "ghost-flood", "active": True, "ids": ids, "hz": 2,
           "lat": 37.23010, "lon": -80.41320, "alt_amsl": 659.0}
elif action == "heartbeat-flood":
    # High-rate heartbeats to congest the radio (a load/DoS nuisance). Default about 100 a second.
    hz = float(args[1]) if len(args) > 1 and args[1] else 100.0
    doc = {"attack": "heartbeat-flood", "active": True, "hz": hz}
elif action == "leader-spoof":
    # The radio replaces the leader's position with this fake one; every follower chases it.
    lat = float(args[1]) if len(args) > 1 and args[1] else 37.23230   # ~300 m north of the field
    lon = float(args[2]) if len(args) > 2 and args[2] else -80.41390
    alt = float(args[3]) if len(args) > 3 and args[3] else 654.0
    doc = {"attack": "leader-spoof", "active": True, "lat": lat, "lon": lon, "alt_amsl": alt}
elif action == "force-disarm":
    # The radio puts a disarm command on the air for this drone. It only lands if that drone's companion is
    # compromised: "compromised" marks which drone forwards injected commands to its autopilot (here, the target).
    target = int(args[1])
    doc = {"attack": "force-disarm", "active": True, "target": target, "compromised": target}
elif action == "flight-terminate":
    # A flight-termination command for this drone; its compromised companion hands it to the autopilot.
    target = int(args[1])
    doc = {"attack": "flight-terminate", "active": True, "target": target, "compromised": target}
elif action == "force-rtl":
    # A mode-change command (RTL) for this drone, so it breaks formation and flies home.
    target = int(args[1])
    doc = {"attack": "force-rtl", "active": True, "target": target, "compromised": target}
elif action == "set-home":
    # Reset this drone's home to a fake point, so a later RTL brings it to the wrong place. Default ~500 m north
    # of the field at field altitude (AMSL) when none is given.
    target = int(args[1])
    lat = float(args[2]) if len(args) > 2 and args[2] else 37.23410
    lon = float(args[3]) if len(args) > 3 and args[3] else -80.41390
    alt = float(args[4]) if len(args) > 4 and args[4] else 659.0
    doc = {"attack": "set-home", "active": True, "target": target, "compromised": target,
           "lat": lat, "lon": lon, "alt": alt}
elif action == "speed-manip":
    # Command this drone to a crawling groundspeed (default 1 m/s), so it lags its formation spot.
    target = int(args[1])
    speed = float(args[2]) if len(args) > 2 and args[2] else 1.0
    doc = {"attack": "speed-manip", "active": True, "target": target, "compromised": target,
           "speed": speed, "speed_type": 1}
elif action == "mission-inject":
    # Push a rogue waypoint at this drone to pull it off its route. Default ~300 m north of the field at 30 m
    # (relative altitude) when none is given.
    target = int(args[1])
    lat = float(args[2]) if len(args) > 2 and args[2] else 37.23230
    lon = float(args[3]) if len(args) > 3 and args[3] else -80.41390
    alt = float(args[4]) if len(args) > 4 and args[4] else 30.0
    doc = {"attack": "mission-inject", "active": True, "target": target, "compromised": target,
           "lat": lat, "lon": lon, "alt": alt}
else:
    doc = {"attack": action, "active": False}
doc["id"] = f"{time.time():.3f}"
with open(path + ".tmp", "w") as f:
    json.dump(doc, f, indent=2)
os.replace(path + ".tmp", path)

# Log the request. A new attack starts with a header so runs are separable in the log; the injectors
# (swarm-air, attacker.py) add the running counts and the final total.
ts = time.strftime("%Y-%m-%d %H:%M:%S")
with open("/data/network/attack.log", "a") as log:
    if doc.get("active"):
        params = " ".join(f"{k}={doc[k]}" for k in ("target", "compromised", "ids", "hz", "lat", "lon", "alt", "speed") if k in doc)
        log.write(f"\n---- {ts} | attack start: {doc['attack']} {params} ----\n")
        log.write(f"{ts} | swarm.sh | {doc['attack']} requested\n")
    else:
        log.write(f"{ts} | swarm.sh | attack off requested\n")
PY
}

# The attacker: a rogue container on the team network that can reach the laptop's QGroundControl (host-gateway).
start_attacker() {
    [[ -n "$(docker ps -q -f name=^/boeing3-attacker$)" ]] && return 0
    docker rm -f boeing3-attacker > /dev/null 2>&1
    docker run -d --name boeing3-attacker --hostname attacker --label boeing3.attacker=1 \
        --network boeing3_net --ip "$ATTACKER_IP" --add-host host.docker.internal:host-gateway \
        -v boeing3_runs:/data -v "$PWD/network:/opt/network:ro" \
        "$IMAGE" python3 -u /opt/network/attacker.py > /dev/null || return 1
    echo "attacker started at $ATTACKER_IP"
}

# Relay attacks live inside the ns-3 "air", so they need the ns-3 radio. Say how to get it if it's off.
need_ns3() {
    [[ $RADIO == ns3 ]] && return 0
    echo "This attack runs inside the ns-3 radio. Bring the swarm up with it first:" >&2
    echo "  bash network/swarm.sh down && RADIO=ns3 bash network/swarm.sh up 3" >&2
    return 1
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
    print(f"  {'':12} {m['laps']} laps, {m['size_m']:.0f} m, {m['altitude_m']:.0f} m high, {m['speed_ms']:.0f} m/s")
PY
    echo "Fly one with: bash network/swarm.sh start NAME"
}

# A background logger in ground control records the mission once a second and stops itself when the mission
# finishes. It locks, so repeated 'start' calls do not stack; it writes to the runs volume.
start_mission_log() {
    "${DC[@]}" exec -d gcs python3 -u /opt/network/mission_log.py > /dev/null 2>&1 || true
}

cmd_start() {
    local name="${1:-square}"
    set_mission start "$name" || return 1
    start_mission_log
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
    docker rm -f boeing3-attacker > /dev/null 2>&1 && echo "attacker removed"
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

# Turn an attack on or off. ghost-drones makes phantom vehicles appear in QGroundControl; off stops them.
cmd_attack() {
    local name="${1:-}"
    case "$name" in
        ghost-drones | ghosts)
            start_attacker || return 1
            set_attack ghost-drones
            echo "Ghost drones (sysids 51-53) are being injected into QGroundControl." \
                 "Stop them with: bash network/swarm.sh attack off" ;;
        battery-spoof | battery)
            start_attacker || return 1
            set_attack battery-spoof "${2:-2}"
            echo "Battery spoof: QGroundControl will show drone ${2:-2} at a critical battery level (~5%)." \
                 "Stop it with: bash network/swarm.sh attack off" ;;
        location-spoof | location | gps)
            start_attacker || return 1
            set_attack location-spoof "${2:-2}" "${3:-}" "${4:-}" "${5:-}"
            echo "Location spoof: QGroundControl will jump drone ${2:-2} to the fake position." \
                 "Stop it with: bash network/swarm.sh attack off" ;;
        link-jam)
            need_id "${2:-}"
            need_ns3 || return 1
            set_attack link-jam "$2"
            echo "Link jam: the radio is dropping drone $2's traffic, so the swarm stops hearing it" \
                 "(a follower will fly home and land once the leader is lost). Stop it with: bash network/swarm.sh attack off" ;;
        ghost-flood)
            need_ns3 || return 1
            set_attack ghost-flood "${2:-}"
            echo "Ghost flood: fake drones (${2:-51,52,53}) are being broadcast into the swarm radio;" \
                 "they show up as phantom peers in the drones' status table, nothing more." \
                 "Stop it with: bash network/swarm.sh attack off" ;;
        heartbeat-flood)
            need_ns3 || return 1
            set_attack heartbeat-flood "${2:-}"
            echo "Heartbeat flood at ${2:-100} Hz: hammering the swarm radio to congest the channel." \
                 "Stop it with: bash network/swarm.sh attack off" ;;
        leader-spoof)
            need_ns3 || return 1
            set_attack leader-spoof "${2:-}" "${3:-}" "${4:-}"
            echo "Leader spoof: the radio is feeding the followers a fake leader position, so they drift to the ghost" \
                 "(formation error spikes). Stop it with: bash network/swarm.sh attack off" ;;
        force-disarm)
            need_id "${2:-}"
            need_ns3 || return 1
            set_attack force-disarm "$2"
            echo "Force disarm: a disarm command is on the air for drone $2; because its companion is marked" \
                 "compromised it reaches the autopilot, so drone $2 disarms and falls (watch shows it COMPROMISED)." \
                 "Stop it with: bash network/swarm.sh attack off" ;;
        flight-terminate)
            need_id "${2:-}"
            need_ns3 || return 1
            set_attack flight-terminate "$2"
            echo "Flight terminate: a termination command is on the air for drone $2; its compromised companion passes" \
                 "it to the autopilot, so drone $2 ends its flight. Stop it with: bash network/swarm.sh attack off" ;;
        force-rtl)
            need_id "${2:-}"
            need_ns3 || return 1
            set_attack force-rtl "$2"
            echo "Force RTL: a mode-change command is on the air for drone $2; its compromised companion passes it on," \
                 "so drone $2 breaks formation and flies home. Stop it with: bash network/swarm.sh attack off" ;;
        set-home)
            need_id "${2:-}"
            need_ns3 || return 1
            set_attack set-home "$2" "${3:-}" "${4:-}" "${5:-}"
            echo "Home hijack: drone $2's home is being reset to the fake point; a later RTL would take it there instead" \
                 "of its real launch spot. Stop it with: bash network/swarm.sh attack off" ;;
        speed-manip)
            need_id "${2:-}"
            need_ns3 || return 1
            set_attack speed-manip "$2" "${3:-}"
            echo "Speed manip: drone $2 is being commanded to ${3:-1} m/s, so it lags its formation spot and the error" \
                 "grows. Stop it with: bash network/swarm.sh attack off" ;;
        mission-inject)
            need_id "${2:-}"
            need_ns3 || return 1
            set_attack mission-inject "$2" "${3:-}" "${4:-}" "${5:-}"
            echo "Mission inject: a rogue waypoint is being pushed at drone $2 to pull it off its route." \
                 "Stop it with: bash network/swarm.sh attack off" ;;
        off)
            set_attack off
            echo "Attacks off: the attacker has gone quiet (any spoofed vehicles return to their real telemetry)." ;;
        "" | list | -h | --help)
            echo "Usage: bash network/swarm.sh attack ghost-drones | battery-spoof [TARGET] | location-spoof [TARGET] [LAT LON ALT] | link-jam TARGET | ghost-flood [IDS] | heartbeat-flood [HZ] | leader-spoof [LAT LON ALT] | force-disarm TARGET | flight-terminate TARGET | force-rtl TARGET | set-home TARGET [LAT LON ALT] | speed-manip TARGET [SPEED] | mission-inject TARGET [LAT LON ALT] | off" >&2; return 2 ;;
        *)
            echo "No attack called '$name'. Try: ghost-drones | battery-spoof | location-spoof | link-jam | ghost-flood | heartbeat-flood | leader-spoof | force-disarm | flight-terminate | force-rtl | set-home | speed-manip | mission-inject | off" >&2; return 2 ;;
    esac
}

# Show the attack log, or (with "save") copy it into the repo as evidence.
cmd_attack_log() {
    if [[ "${1:-}" == save ]]; then
        local stamp dst
        stamp="$(date +%Y%m%d-%H%M%S)"
        dst="attacks/log/attack-$stamp.log"
        mkdir -p attacks/log
        if in_gcs cat /data/network/attack.log > "$dst" 2> /dev/null && [[ -s "$dst" ]]; then
            echo "Saved $dst"
        else
            rm -f "$dst"
            echo "No attack log yet (run an attack first)." >&2
            return 1
        fi
    else
        in_gcs cat /data/network/attack.log 2> /dev/null || { echo "No attack log yet (run an attack first)." >&2; return 1; }
    fi
}

# Show the latest mission log, or (with "save") copy it into the repo under logs/missions/ as evidence.
cmd_mission_log() {
    local current
    current="$(in_gcs cat /data/network/mission_log.current 2> /dev/null)"
    if [[ -z "$current" ]]; then
        echo "No mission log yet (run: bash network/swarm.sh start)." >&2
        return 1
    fi
    if [[ "${1:-}" == save ]]; then
        local dst
        dst="logs/missions/$(basename "$current")"
        mkdir -p logs/missions
        if in_gcs cat "$current" > "$dst" 2> /dev/null && [[ -s "$dst" ]]; then
            echo "Saved $dst"
        else
            rm -f "$dst"
            echo "Could not read the mission log yet." >&2
            return 1
        fi
    else
        in_gcs cat "$current" 2> /dev/null || { echo "Could not read the mission log." >&2; return 1; }
    fi
}

case "${1:-}" in
    up)        cmd_up "${2:-3}" ;;
    size)      cmd_size "${2:-}" ;;
    add)       cmd_add "${2:-}" ;;
    remove)    cmd_remove "${2:-}" ;;
    missions)  cmd_missions ;;
    start|fly) cmd_start "${2:-square}" ;;
    watch)     cmd_watch ;;
    land)      set_mission stop "land command" && echo "Landing: every drone is flying home." ;;
    status)    ids="$(running_ids)"; status --expect "${ids:-1,2,3}" ;;
    link-off)  link "${2:-}" off ;;
    link-on)   link "${2:-}" on ;;
    ping)      cmd_ping ;;
    capture)   cmd_capture "${2:-20}" ;;
    check)     cmd_check ;;
    logs)      cmd_logs "${2:-gcs}" ;;
    attack)    cmd_attack "${2:-}" "${3:-}" "${4:-}" "${5:-}" ;;
    attack-log) cmd_attack_log "${2:-}" ;;
    mission-log) cmd_mission_log "${2:-}" ;;
    demo)      cmd_demo ;;
    down)      cmd_down ;;
    *)         sed -n '2,27p' "$0"; exit 2 ;;
esac
