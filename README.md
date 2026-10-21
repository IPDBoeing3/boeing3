# boeing3: UAV swarm cyber testbed

A software-only testbed for drone swarms, sponsored by Boeing. Simulated ArduPilot drones fly as a swarm in Docker. They talk to each other over UAVLnQ's ns-3 Wi-Fi mesh, so the radio between them can be measured and, later, attacked. Everything runs the same way on Windows, Mac and Linux.

```
                         boeing3_net  172.28.0.0/24
  ┌──────────────────────────────────────────────────────────────────────┐
  │  gcs .10          ground control (hears every drone)                  │
  │  drone1 .11       leader: flies the mission                           │
  │  drone2 .12 …     followers: ArduPilot Follow mode, by radio or sensor │
  │  air .100         the radio: UAVLnQ's ns-3 Wi-Fi mesh                  │
  └──────────────────────────────────────────────────────────────────────┘
        QGroundControl on your laptop shows every drone on the map
```

## Quick start

You need Docker (Docker Desktop on Windows/Mac, Docker Engine on Linux). QGroundControl is optional, for the map.

```bash
docker compose build base                                                     # team base image, once (6-30 min)
docker compose -f docker-compose.yml -f docker-compose.uavlnq.yml build uavlnq  # UAVLnQ + ns-3 image, once (15-30 min)

bash network/swarm.sh up 3        # ground control + 3 drones (give them about 60 s for GPS)
bash network/swarm.sh start       # fly a mission; watch it in QGroundControl
bash network/swarm.sh watch       # live table of what every drone is doing
bash network/swarm.sh down        # stop everything
```

To run the whole narrated demo in one go: `bash network/swarm.sh demo`. Every command is described in [network/README.md](network/README.md).

## What's in this repo

| Path | What it is |
|---|---|
| `Dockerfile`, `docker-compose.yml`, `requirements.txt`, `constraints.txt`, `verify.py` | The shared base image: Ubuntu 22.04, ArduCopter SITL, MAVProxy, pymavlink, tshark, tc/netem (task 1.4.1) |
| `docker-compose.swarm-preview.yml` | An early preview of one container per drone (kept for reference) |
| `docker-compose.uavlnq.yml` | Builds the UAVLnQ image: the base image plus ns-3 and UAVLnQ (task 1.4.2) |
| `docker-compose.network.yml` | The ground control container for the swarm |
| `network/` | **The swarm**: `swarm.sh` (the one command), each drone's companion computer, missions, status tools |
| `uavlnq/` | UAVLnQ, with our changes: no display needed, Docker support, and `scratch/swarm-air` (the ns-3 radio for the swarm) |
| `docs/sprint1/` | Sprint 1 code review and architecture diagram |

## Where things stand

- **Done.**
  - Shared Docker image.
  - UAVLnQ running in Docker.
  - A drone swarm (leader plus any number of followers, added or removed with one command) flying UAVLnQ's mission over UAVLnQ's ns-3 mesh.
  - Followers that find the leader by radio or by a simulated onboard sensor.
  - Network tests (`swarm.sh check`).
- **Next.**
  - UAVLnQ's attacks inside the ns-3 mesh.
  - Ground control in the mesh.
  - Drones joining mid-mission.
  - Saving each run to the database.

## Credits

`uavlnq/` is based on UAVLnQ, an open-source ArduPilot + ns-3 testbed. Its original README is in `uavlnq/README.md`.
