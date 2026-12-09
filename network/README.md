# Drone swarm network

Author: Mridula Thulasiraman

Ground control and a swarm of simulated drones, each in its own container on the team network `boeing3_net`. The network comes from `docker-compose.yml`, and the address plan is Afeef's. Drone 1 leads, and the others follow it in a V.

```
                        boeing3_net  172.28.0.0/24
  ┌───────────────────────────────────────────────────────────────────┐
  │                   gcs  172.28.0.10   (listens on UDP 14550)        │
  │                     ▲        ▲        ▲        ▲   heartbeats       │
  │   drone1 .11    drone2 .12    drone3 .13    ...    droneN .(10+N)   │
  │       └────────────┴─────────────┴──────────────────┘             │
  │            positions, broadcast to everyone on UDP 15000           │
  └───────────────────────────────────────────────────────────────────┘
        each drone also sends to QGroundControl on the laptop (UDP 14550)
```

## Who is where

| Device | Container | IP address | MAVLink system ID |
|---|---|---|---|
| Ground control | `boeing3-gcs-1` | 172.28.0.10 | 255 (listens on UDP 14550) |
| Drone N (1 to 20) | `boeing3-droneN` | 172.28.0.(10+N), e.g. drone1 = .11, drone6 = .16 | N |
| The air (radio) | `boeing3-air` | 172.28.0.100 | - (UAVLnQ's ns-3 Wi-Fi mesh) |

Drone 1 is always the leader. `swarm.sh` creates each drone's container itself and works out its address, system ID and start point (a row, about 13 m apart) from its number, so the swarm can be any size without editing any files.

Ports, the same in every drone:
- **UDP 14550:** the drone sends to ground control here.
- **UDP 15000:** the swarm radio. With the ns-3 radio, each drone sends here to the air container, and the air passes each message on to whichever drones the simulated Wi-Fi reached. With the direct radio, drones broadcast to 172.28.0.255 instead.
- **UDP 14550 on the laptop:** each drone also sends a copy to QGroundControl, if one is running.

Each drone container runs two programs:
- **ArduCopter (the simulator).** It sends telemetry to ground control. It also sends a copy to the swarm agent in the same container, and another to QGroundControl on the laptop if the laptop can be reached.
- **`swarm_link.py` (the swarm agent).** It's the drone's companion computer: it broadcasts the drone's position and flies the mission.

## The radio: UAVLnQ's ns-3 Wi-Fi mesh

The drones don't talk to each other directly. Every message goes through **the air**: a container built from the UAVLnQ image that runs `uavlnq/scratch/swarm-air`. That's UAVLnQ's own ns-3 Wi-Fi mesh, adapted to carry the swarm's messages.

```
drone1 ──UDP 15000──►  air (172.28.0.100)                         ──► drone2
                       ns-3: node 1 broadcasts over 802.11a Wi-Fi ──► drone3
                       (log-distance loss, about 90 m of range)   ✗   drone6, too far away
```

- **Every drone has an ns-3 node,** placed at the drone's reported SITL position five times a second, so distance weakens the signal. Removed drones move out of range.
- **A modeled radio message reaches a drone only if that drone's ns-3 node receives it over the simulated Wi-Fi.** The swarm path avoids the ZeroMQ delivery bypass. UAVLnQ's standalone legacy runner still has that limitation.
- **`swarm.sh` uses the ns-3 radio automatically** when the UAVLnQ image (`boeing3-uavlnq:local`) is built. Without it, the drones talk directly over the Docker network. To force one: `RADIO=direct bash network/swarm.sh up` or `RADIO=ns3 …`.
- **The air writes its counts to `/data/network/air.json`:** messages each drone sent into the air and received from it.
- **Telemetry to ground control** still goes straight over the Docker network. Putting ground control in the mesh is UAVLnQ finding F5, which is still to do.

For managed attacks, use `bash network/swarm.sh run square --attack ForceRTL --targets 1,3 --at 50`.
This workflow requires the rebuilt protocol-2 radio image, starts a fresh experiment,
waits for formation, and saves delivery evidence. It never falls back to direct
networking. See [experiment usage](../docs/sprint3/experiment-usage.md) for attack
support, timing, provenance checks, and the separate QGC observation channel.

## Files

| File | What it does |
|---|---|
| `../docker-compose.network.yml` | The `gcs` and `capture` services. Drone containers are created by `swarm.sh`. Everything uses the team base image, so nothing new needs building. |
| `drone.sh` | Starts one drone: the simulator plus the swarm agent. |
| `swarm_link.py` | The drone's companion computer: drone-to-drone messages over UDP 15000, and flying the active mission as leader or follower. |
| `missions.json` | The missions you can fly. |
| `gcs_monitor.py` | Ground control: records which drones it hears. |
| `status.py` | Prints who hears whom and checks the pass rules. |
| `capture.sh` | Records the network with tcpdump and lists which devices were heard. |
| `swarm.sh` | One command for everything below. |

Every program writes its view to `/data/network/<name>.json` in the shared `boeing3_runs` volume.
The experiment, test and analysis scripts are listed in the main [README](../README.md#what-each-file-does).

## How to use it

Run these from the top of the team repo. Docker and the `boeing3-base:local` image are needed.

```bash
bash network/swarm.sh up          # ground control + drones 1-3 (or: up 6)
bash network/swarm.sh status      # table: who hears whom
bash network/swarm.sh check       # the network tests, PASS/FAIL
bash network/swarm.sh down        # stop everything
```

Other commands:

```bash
bash network/swarm.sh up 1        # ground control + drone1 only
bash network/swarm.sh add         # add the next drone
bash network/swarm.sh remove      # remove the highest-numbered drone
bash network/swarm.sh link-off 3  # cut drone3's link (100% packet loss with tc/netem)
bash network/swarm.sh link-on 3   # restore it
bash network/swarm.sh ping        # every device pings every other device
bash network/swarm.sh capture 30  # record 30 seconds of traffic
bash network/swarm.sh logs drone1 # watch one container's log
```

## Flying the swarm

```bash
bash network/swarm.sh demo        # the whole demo by itself, narrated on screen (about 10 minutes)
```

Or step by step:

```bash
bash network/swarm.sh up 3        # ground control + 3 drones, on the ground (give them about 60 s for GPS)
bash network/swarm.sh missions    # list the missions in missions.json
bash network/swarm.sh start uavlnq        # fly a mission (no name = "square")
bash network/swarm.sh watch       # live table: flight state, mode, altitude, formation error
bash network/swarm.sh land        # stop the mission: everyone flies home and lands
bash network/swarm.sh add         # add a drone (on the ground, between missions)
bash network/swarm.sh remove      # remove the highest-numbered drone
```

### The demo, part by part

| Part | What happens |
|---|---|
| 1. The swarm starts | Ground control and 3 drones start on the ground and find each other over the network |
| 2. Add and remove | `add` starts drone 4 and it joins the network; then it is removed |
| 3. UAVLnQ's mission | The leader flies the route in `uavlnq/mission/mission-drone-1.pln`; the followers hear its position by radio and hold a V |
| 4. Sensor following | The leader sends nothing; each follower finds it with an onboard sensor and follows |

### Missions (`missions.json`)

| Mission | Leader flies | Followers find the leader by |
|---|---|---|
| `square` | 2 laps of a 100 m square at 20 m | radio: the leader broadcasts its GPS position 5 times a second |
| `triangle` | 2 laps of an equilateral triangle with 100 m sides at 20 m | radio |
| `uavlnq` | UAVLnQ's leader route, read from `uavlnq/mission/mission-drone-1.pln` (`drone,east,north,up` in metres), twice, at 10 m | radio |
| `sensor-follow` | 1 lap of an 80 m square at 20 m | an onboard sensor; the leader sends nothing |

To add a mission, add an entry to `missions.json`. Patterns:
- **`square`** and **`triangle`**, with `size_m` as the side length in metres.
- **`route`**, with a `route_file` in UAVLnQ's format.

### How following works

Each follower runs ArduPilot's own **Follow** mode, which steers the drone to a spot relative to the leader. What changes between missions is how the follower knows where the leader is:

```
radio  :  leader ──(GPS position, through the ns-3 air)──► follower's companion computer ──► autopilot (Follow)
sensor :  leader (silent)    simulator's world ──► follower's onboard sensor ──► companion computer ──► autopilot (Follow)
```

**The onboard sensor** (`OnboardSensor` in `swarm_link.py`) behaves like a radar, or a camera with a range finder. It reports the leader's distance and direction, five times a second:
- distance noise of about 1% + 0.3 m
- direction noise of 1°
- nothing at all past 150 m

The true positions come from `/data/world/`, the simulator's ground truth. Each drone writes its own position there from its flight model. Only the sensor model and ns-3 (to place its nodes) read it. The swarm logic never sees the truth, and none of it travels over the radio. So in a sensor mission, cutting a drone's radio (`link-off`) or jamming the ns-3 mesh doesn't stop it following.

**Formation spots** fill a V row by row behind the leader. Drones 2 and 3 are 15 m back and 15 m out; 4 and 5 are 30 m back and 30 m out; and so on, alternating right and left. Each drone flies 5 m higher than the one before it, so no two share a height. The V keeps pointing north and slides along with the leader.

The lost-leader rules:
- If a follower hasn't heard or seen the leader for 10 s, it flies home.
- When the leader lands, the followers fly home too.

**Formation error** is how far a follower is from its spot, measured against the leader's true position. Each follower logs it every second to `/data/network/formation-droneN-<time>.csv`. In testing:

| Mission | Typical error |
|---|---|
| Radio | 0.5–6 m |
| Sensor | 4–8 m, because the sensor is noisy |

This is the number an attack should make worse.

**Later:** drones joining or leaving in the middle of a mission. The code for it is in place, but it's not part of the baseline.

## QGroundControl

QGroundControl is the screen: it shows every drone on the map. Fly with `swarm.sh`, **not** with QGroundControl's Arm, Takeoff or Start buttons. Its **Start** tries to run a mission stored inside the autopilot (Auto mode), and our missions are flown by the companion computers instead, so it fails with "Vehicle failed to change to Auto mode". QGroundControl's **Land** and **Return** buttons are safe to use.

## What `check` tests

| Test | Backlog task it proves |
|---|---|
| Ground control hears every drone | check that ground control receives messages from all 3 drones |
| Every drone pair exchanges messages | send a message from each drone to the other drones |
| Every device can reach the others (ping) | put all drones and ground control on the same Docker network |
| Recording shows ground control and all 3 drones | record the network with Wireshark and confirm every drone shows up |
| Only drone3 is lost when its link is off | when one drone's link is turned off, only that drone is lost |
| drone3 comes back when its link returns | the same task, recovery side |
| Removing / adding drone3 | make a simple command to add and remove a drone |

The results and every status file are saved in `/data/network/check-<time>/`. To copy them into the repo:

```bash
docker compose -f docker-compose.yml -f docker-compose.network.yml cp gcs:/data/network ./network-evidence
```

## Troubleshooting

**Nobody hears anybody, and `bash network/swarm.sh ping` shows NOT reachable (in a Codespace).** Codespaces run an older firewall (`iptables-legacy`) that blocks traffic between containers. `swarm.sh up` and `swarm.sh add` now add an allow rule for `boeing3_net` automatically. If you started the containers some other way, run `bash network/swarm.sh up` once to fix it.

## Still to do

- **The 13-attack suite on this radio.** UAVLnQ's ForceRTL and HeartbeatFlood already run as managed experiments here; the 13-attack suite on `sprint4/attacks` was built on the earlier radio and moves over next.
- **Ground control in the mesh** (UAVLnQ finding F5).
- **Drones joining or leaving mid-mission.** The code is in place, but it's not part of the baseline.
- **Saving runs to the database** (backlog 2.5).
