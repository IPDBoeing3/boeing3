# Drone network (Sprint 2)

Author: Mridula Thulasiraman

Ground control and three simulated drones each run in their own container on the team network `boeing3_net`. The network comes from `docker-compose.yml`, and the address plan is Afeef's.

```
                     boeing3_net  172.28.0.0/24
  ┌──────────────────────────────────────────────────────────────┐
  │                 gcs  172.28.0.10   (listens on UDP 14550)    │
  │                  ▲          ▲           ▲                    │
  │      heartbeats  │          │           │                    │
  │                  │          │           │                    │
  │   drone1 .11 ◄──────► drone2 .12 ◄──────► drone3 .13          │
  │        ▲                                      ▲              │
  │        └────────── positions, UDP 15000 ──────┘              │
  └──────────────────────────────────────────────────────────────┘
        each drone also sends to QGroundControl on the laptop (UDP 14550)
```

## Who is where

| Device | Container | IP address | MAVLink system ID | Ports |
|---|---|---|---|---|
| Ground control | `gcs` | 172.28.0.10 | 255 | listens on UDP 14550 |
| Drone 1 | `drone1` | 172.28.0.11 | 1 | sends to gcs:14550; drone-to-drone on UDP 15000 |
| Drone 2 | `drone2` | 172.28.0.12 | 2 | sends to gcs:14550; drone-to-drone on UDP 15000 |
| Drone 3 | `drone3` | 172.28.0.13 | 3 | sends to gcs:14550; drone-to-drone on UDP 15000 |

No two drones share an ID or an address. Each drone runs in its own container, so the ports can be the same in every drone.

Each drone container runs two programs:
- **ArduCopter (the simulator).** It sends telemetry to ground control. It also sends a copy to the swarm agent in the same container, and another to QGroundControl on the laptop if the laptop can be reached.
- **`swarm_link.py` (the swarm agent).** Once a second it sends a heartbeat and the drone's position to every other drone, and it records what it hears back.

## Files

| File | What it does |
|---|---|
| `../docker-compose.network.yml` | The `gcs`, `drone1`–`drone3` and `capture` services. Uses the team base image, so nothing new needs building. |
| `drone.sh` | Starts one drone: the simulator plus the swarm agent. |
| `swarm_link.py` | Drone-to-drone messages over UDP 15000. |
| `gcs_monitor.py` | Ground control: records which drones it hears. |
| `status.py` | Prints who hears whom and checks the pass rules. |
| `capture.sh` | Records the network with tcpdump and lists which devices were heard. |
| `swarm.sh` | One command for everything below. |

Every program writes its view to `/data/network/<name>.json` in the shared `boeing3_runs` volume.

## How to use it

Run these from the top of the team repo. Docker and the `boeing3-base:local` image are needed.

```bash
bash network/swarm.sh up          # ground control + drones 1-3
bash network/swarm.sh status      # table: who hears whom
bash network/swarm.sh check       # every Sprint 2 network test, PASS/FAIL
bash network/swarm.sh down        # stop everything
```

Other commands:

```bash
bash network/swarm.sh up 1        # ground control + drone1 only
bash network/swarm.sh add 2       # add drone2
bash network/swarm.sh remove 2    # remove drone2
bash network/swarm.sh link-off 3  # cut drone3's link (100% packet loss with tc/netem)
bash network/swarm.sh link-on 3   # restore it
bash network/swarm.sh ping        # every device pings every other device
bash network/swarm.sh capture 30  # record 30 seconds of traffic
bash network/swarm.sh logs drone1 # watch one container's log
```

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

## QGroundControl

QGroundControl only works when Docker runs on your own laptop (Docker Desktop on Windows or Mac, or Docker on Linux).

1. Open QGroundControl.
2. Run `bash network/swarm.sh up`.

All three drones appear in QGroundControl, because each drone sends to the laptop directly. To turn this off, set `QGC=off` before starting.

From a Codespace there is no laptop to reach, so the drones simply skip this. Nothing errors.

## Troubleshooting

**Nobody hears anybody, and `bash network/swarm.sh ping` shows NOT reachable (in a Codespace).** Codespaces run an older firewall (`iptables-legacy`) that blocks traffic between containers. `swarm.sh up` and `swarm.sh add` now add an allow rule for `boeing3_net` automatically. If you started the containers some other way, run `bash network/swarm.sh up` once to fix it.

## Not in this sprint

- **The ns-3 mesh (backlog 2.2).** Drones would talk through the ns-3 simulated Wi-Fi instead of directly.
- **Distance-based links (2.7).**
- **Saving runs to the database (2.5).**

The address plan and ports above stay the same when those are added.
