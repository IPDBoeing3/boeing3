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

Drone 1 is always the leader. `swarm.sh` creates each drone's container itself and works out its address, system ID and start point (a row, about 13 m apart) from its number, so the swarm can be any size without editing any files.

Ports, the same in every drone:
- **UDP 14550:** the drone sends to ground control here.
- **UDP 15000:** drones broadcast to each other here, to 172.28.0.255, so every drone hears every other drone with no list of who is in the swarm.
- **UDP 14550 on the laptop:** each drone also sends a copy to QGroundControl, if one is running.

Each drone container runs two programs:
- **ArduCopter (the simulator).** It sends telemetry to ground control. It also sends a copy to the swarm agent in the same container, and another to QGroundControl on the laptop if the laptop can be reached.
- **`swarm_link.py` (the swarm agent).** It's the drone's companion computer: it broadcasts the drone's position and flies the mission.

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
bash network/swarm.sh up 6        # ground control + 6 drones, on the ground (give them about 60 s for GPS)
bash network/swarm.sh missions    # list the missions in missions.json
bash network/swarm.sh start       # fly the default mission ("square")
bash network/swarm.sh watch       # live table: flight state, mode, altitude, formation error
bash network/swarm.sh size 8      # grow (or shrink) the swarm to 8 drones, even mid-flight
bash network/swarm.sh add         # add one drone: the lowest free number
bash network/swarm.sh remove 3    # remove drone3 (no number = the highest-numbered drone)
bash network/swarm.sh link-off 1  # cut the leader's radio: followers hold, then fly home after 10 s
bash network/swarm.sh land        # stop the mission: everyone flies home and lands
```

How a mission flies:

| Step | Leader (drone1) | Followers (drone2 and up) |
|---|---|---|
| 1 | Arms in GUIDED mode and climbs to the mission altitude | Set ArduPilot's Follow parameters (`FOLL_*`), arm, and climb straight to their own height |
| 2 | Hovers 15 s so the followers can get into place | Switch to ArduPilot **FOLLOW** mode, steered by the leader's position (5 messages a second) |
| 3 | Flies the route | Hold their spot in the V |
| 4 | Lands and marks the mission complete | Fly home when the leader lands, when the mission is stopped, or after 10 s without hearing the leader |

A drone added while a mission is flying gets GPS, takes off and moves into its spot by itself (about a minute). A removed drone simply disappears, and the rest carry on.

**Formation spots** fill a V row by row behind the leader. Drones 2 and 3 are 15 m back and 15 m out; 4 and 5 are 30 m back and 30 m out; and so on, alternating right and left. Each drone flies 5 m higher than the one before it, so no two share a height.

| Drone | Back | Out | Above leader |
|---|---|---|---|
| drone2 | 15 m | 15 m right | 5 m |
| drone3 | 15 m | 15 m left | 10 m |
| drone4 | 30 m | 30 m right | 15 m |
| drone5 | 30 m | 30 m left | 20 m |
| drone6 | 45 m | 45 m right | 25 m |

**Missions** live in `missions.json`. Right now there is one, `square`: 2 laps of a 100 m square at 20 m and 5 m/s. To add a mission, add an entry there. Only the `square` pattern is built so far, so a new mission can change its size, laps, height, speed and `formation_turns`.
- `"formation_turns": false` (the default): the V keeps pointing north and slides along with the leader. Followers stay within a few metres of their spots, corners included.
- `"formation_turns": true`: the V turns with the leader, so "behind" always means behind it. The back rows have to swing round a wide arc at every corner, so their error gets large.

**The mission state** lives in `/data/network/mission.json`. `start` and `land` write it, and every drone reads it once a second.

**Formation error** is how far a follower is from its spot, in metres. Each follower logs it every second to `/data/network/formation-droneN-<time>.csv`. This is the number an attack should make worse.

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

## Not in this sprint

- **The ns-3 mesh (backlog 2.2).** Drones would talk through the ns-3 simulated Wi-Fi instead of directly.
- **Distance-based links (2.7).**
- **Saving runs to the database (2.5).**

The address plan and ports above stay the same when those are added.
