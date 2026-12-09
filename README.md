# boeing3: UAV swarm cyber testbed

A software-only testbed for drone swarms, in partnership with Boeing. Simulated ArduPilot drones fly as a swarm inside Docker. They talk to each other over UAVLnQ's ns-3 Wi-Fi mesh, so the radio between them can be measured and, later, attacked. Everything runs the same way on Windows, Mac and Linux.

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

---

## Getting started (first time)

Do these once, in order. All commands run from a terminal:
- **Mac:** Terminal
- **Linux:** any terminal
- **Windows:** an Ubuntu **WSL 2** terminal, with Docker Desktop's WSL integration enabled for that distribution.

For an existing Windows checkout, open WSL and `cd` to its `/mnt/c/...` path.
For a new checkout, prefer `~/src/boeing3` inside WSL for faster bind mounts
([Docker's WSL guidance](https://docs.docker.com/desktop/features/wsl/best-practices/)).
Run `docker version` and `docker compose version` there before building: the
first command must show both a client and a server. Do not install a second
Docker daemon inside Ubuntu when using Docker Desktop integration.

Shell scripts and Python entrypoints must use LF line endings. This repository's
`.gitattributes` enforces them for new checkouts. In an existing checkout, errors
such as `$'\r': command not found` or `python3\r: No such file or directory`
mean the affected files still have CRLF endings; convert them to LF before building.

**1. Install the tools**

- **Docker Desktop** (Windows or Mac) from docker.com, or Docker Engine on Linux. Open it and wait until it says it's running. In **Settings → Resources**, give it at least **8 GB of memory and 4 CPUs**.
- **Git** from git-scm.com. Already installed on Mac and Linux.
- **QGroundControl** from qgroundcontrol.com. This is the map that shows the drones. Optional, but it's the best way to see the swarm.

**2. Check Docker works**

```bash
docker run --rm hello-world
```

You should see "Hello from Docker!".

**3. Get the code**

```bash
git clone https://github.com/IPDBoeing3/boeing3.git
cd boeing3
```

**4. Build the team base image** (6–30 minutes, only once)

```bash
docker compose build base
```

It's done when you see `Image boeing3-base:local Built`. This image has the ArduPilot drone simulator and all the Python tools.

**5. Build the UAVLnQ image** (15–30 minutes, only once)

```bash
docker compose -f docker-compose.yml -f docker-compose.uavlnq.yml build uavlnq
```

It's done when you see `Image boeing3-uavlnq:local Built`. This adds ns-3 and UAVLnQ, including the swarm's radio.

**6. Start the swarm**

First verify the base image, including packet capture and an actual SITL heartbeat:

```bash
docker compose run --rm base boeing3-verify --all
```

Open QGroundControl first, then run:
```bash
RADIO=ns3 bash network/swarm.sh up 3
```

Wait about 60 seconds. QGroundControl should show **Vehicle 1, 2 and 3** over Blacksburg. Click **Ok** on the firmware popup, which is harmless.

Use `bash network/swarm.sh status` to check communication even without
QGroundControl. Explicit `RADIO=ns3` prevents a missing UAVLnQ image from silently
falling back to the direct Docker network. The ground-control telemetry still
uses Docker directly; only inter-drone messages pass through ns-3.

**7. Fly**

```bash
bash network/swarm.sh start
bash network/swarm.sh watch
```

The drones take off. The leader flies a square, and the other two follow it in a V. `watch` shows a live table; press Ctrl+C to stop watching (the drones keep flying).

**8. Stop everything**

```bash
bash network/swarm.sh down
```

After the first time, you only need steps 6–8. **Don't press** QGroundControl's Arm, Takeoff or Start buttons. The swarm is flown by `swarm.sh`, and QGroundControl is just the screen. Its **Land** and **Return** buttons are safe.

---

## Managed radio attack experiments

The receive-gated experiment runner supports the existing `ForceRTL` and
`HeartbeatFlood` recipes on the swarm's ns-3 radio. It waits for formation,
schedules the attack, audits packet delivery, saves evidence, and cleans up:

```bash
bash network/swarm.sh attacks
bash network/swarm.sh run square --drones 3 --attack ForceRTL --targets 1,3 --at 50
```

Rebuild the UAVLnQ image first; managed experiments require protocol 2 and host
Python 3.9 or newer. ForceRTL requires `--targets` with participating drone IDs.
Rebuild older images to add target-selection support.
`--at` is measured **after formation readiness**.
See [experiment usage](docs/sprint3/experiment-usage.md) for options, test commands, and
the distinction between simulated radio delivery and direct QGC observation.
The original standalone UAVLnQ runner remains legacy and retains its ZeroMQ bypass.

## Command Center
This application ties together the previous tools and is the entrypoint to running the whole operation. Individual scripts can be run, but `command-center.py` provides an easy to use python script. It centralizes control over all configuration options for the application and uses YAML files to configure experiments.

### Running a configuration
1. To run the script, first install all dependencies. Additionally, docker desktop must be running.
```
pip install -r requirements.txt
```
2. Then run the application script with your selected configuration file.
```bash
python command-center.py ./configs/yourconfig.yaml
```

### Creating an experiment configuration
To create a config file, place your `.yaml` file into the into the `configs` folder. A list of experiment options can be found below. An example config can be found here: `configs/example_config.yaml`. Run it by executing:
```bash
python command-center.py ./configs/example_config.yaml
```

| YAML path | Type | Required | Default | Constraints | Description |
|---|---|---:|---|---|---|
| `n_drones` | `integer` | Yes | — | Minimum `1`; maximum `20` | Number of drones in the experiment. |
| `radio` | `string` | No | `ns3` | — | Reserved; experiments currently always use the ns-3 radio. |
| `mission.name` | `string` | Yes | — | `square`, `triangle`, `uavlnq`, `sensor-follow` | Mission to fly (see `bash network/swarm.sh missions`). |
| `attack.name` | `string` | Yes within `attack` | `none` | `none`, `ForceRTL`, `HeartbeatFlood` | Managed attack to run. If `attack` is present and this field is omitted, Cerberus supplies `none`. |
| `attack.pos` | `dict` | No | — | May contain the nested position fields listed below. | Position of the attacker relative to the reference point. An empty dictionary allows nested defaults to be applied. |
| `attack.pos.relative_x` | `integer` | No | `0` | — | Attacker position offset on the X axis relative to the leader drone. |
| `attack.pos.relative_y` | `integer` | No | `0` | — | Attacker position offset on the Y axis relative to the leader drone. |
| `attack.pos.relative_z` | `integer` | No | `0` | — | Attacker position offset on the Z axis relative to the leader drone. |
| `attack.exec_at` | `integer` | No | `0` | Minimum `0` | Seconds after the followers reach formation when the attack starts. |
| `attack.targets` | `list` of `integer` | No | every follower | Each `1`–`20` | ForceRTL only: the drones the forged return-to-launch is sent to. |
| `runtime_limit` | `integer` | Yes | — | Minimum `0` | Maximum allowed runtime for the experiment in seconds. |

An invalid config is rejected before anything starts: the command center prints what is wrong
(for example `{'n_drones': ['min value is 1']}`) and exits with code 1.

## After a run: metrics, baseline check and AI summary

These scripts turn saved runs into one summary per run, compare each run with the clean runs using
fixed rules, and ask a small local model to explain the result. The rules decide; the model only explains.

```bash
# 1. Fly some clean runs and some attack runs (each one is saved in experiment-results/)
bash network/swarm.sh run square --drones 3 --attack none
bash network/swarm.sh run square --drones 3 --attack ForceRTL --targets 2,3 --at 50

# 2. Convert them, build the clean baseline from the --attack none runs, and check every run
python3 network/experiment_metrics.py --all experiment-results --out attack-test-results
python3 network/mission_test.py summary attack-test-results
for d in attack-test-results/mission-test-*/; do
  python3 network/run_summary.py "$d"
  python3 network/check_baseline.py "$d"
done

# 3. Plain-English summary of one run (needs Ollama on localhost:11434 with qwen3.5:4b pulled)
python3 network/ai_summary.py attack-test-results/mission-test-RUN
```

`check_baseline.py` writes `baseline-check.md` with a verdict and every reason, and exits 1 when a run
looks anomalous. `ai_summary.py` replaces any summary that contains a number not found in the run's
facts with a fixed template.

## Attack suite (13 attacks, branch `sprint4/attacks`)

Thirteen simulated attacks on three surfaces: the inter-drone radio (`link-jam`, `leader-spoof`,
`ghost-flood`, `heartbeat-flood`), the operator's QGroundControl screen (`battery-spoof`,
`location-spoof`, `ghost-drones`) and the autopilot's command port (`force-disarm`,
`flight-terminate`, `force-rtl`, `set-home`, `speed-manip`, `mission-inject`). They were built and
run on the Sprint 2 radio, before the receive-gated radio on this branch replaced it, so they live on
[`sprint4/attacks`](https://github.com/IPDBoeing3/boeing3/tree/sprint4/attacks) with their saved logs
in `attacks/log/`. To try them, check out that branch and run `bash network/swarm.sh attack NAME`
during a mission (`attack off` stops it). Moving them onto the receive-gated radio is the first
task of Semester 2.

## Demo commands

| Command | What it shows |
|---|---|
| `bash network/swarm.sh demo` | The whole demo by itself, narrated on screen, in about 10 minutes: the swarm starts, a drone is added and removed, UAVLnQ's mission, then sensor following |
| `bash network/swarm.sh up 3` | Ground control and 3 drones on the ground |
| `bash network/swarm.sh add` | Adds the next drone (drone 4, 5, …). It joins the network and becomes a follower in the next mission. |
| `bash network/swarm.sh remove` | Removes the highest-numbered drone (or `remove 3` for drone 3) |
| `bash network/swarm.sh size 6` | Grows or shrinks the swarm to exactly 6 drones |
| `bash network/swarm.sh missions` | Lists the missions you can fly |
| `bash network/swarm.sh start` | Flies the default mission, `square`: the leader flies a 100 m square and the followers hold a V by radio |
| `bash network/swarm.sh start triangle` | The leader flies two laps of an equilateral triangle with 100 m sides while the followers hold a V by radio |
| `bash network/swarm.sh run search --drones 3 --point 24,75` | The leader sweeps a 100 m square on north-south passes 12 m apart while the other drones follow. [Search mission](docs/sprint3/experiment-usage.md#search-mission) |
| `bash network/swarm.sh start uavlnq` | The leader flies UAVLnQ's own route (`uavlnq/mission/mission-drone-1.pln`) |
| `bash network/swarm.sh start sensor-follow` | The leader sends nothing; the followers find it with a simulated onboard sensor |
| `bash network/swarm.sh watch` | Live table: each drone's flight state, mode, height and formation error |
| `bash network/swarm.sh land` | Stops the mission; every drone flies home and lands |

Tip: to have a 4th drone fly as a follower, run `add` and wait about 60 s **before** `start`.

## Network commands

| Command | What it does |
|---|---|
| `bash network/swarm.sh status` | Table of who hears whom: ground control ↔ each drone, and every pair of drones |
| `bash network/swarm.sh check` | Runs every network test (hearing, messages, ping, capture, cutting a link, removing and adding a drone) and prints PASS/FAIL |
| `bash network/swarm.sh ping` | Every device pings every other device |
| `bash network/swarm.sh capture 20` | Records 20 seconds of network traffic; open the saved `.pcap` in Wireshark |
| `bash network/swarm.sh link-off 3` | Cuts drone 3's radio (100% packet loss); `link-on 3` gives it back |
| `bash network/swarm.sh logs drone1` | Follows one container's log (`gcs`, `air`, `drone1`, `drone2`, …) |

To use the plain Docker network instead of the ns-3 radio: `RADIO=direct bash network/swarm.sh up 3`.

---

## Running the tests

Run these from the repository root after the images are built. Details and options are in
[experiment usage](docs/sprint3/experiment-usage.md) and [mission test](docs/sprint3/mission-test.md).

| Test | Command | Expected result |
|---|---|---|
| Base image | `docker compose run --rm base boeing3-verify --all` | Every check passes |
| Network checks | `RADIO=ns3 bash network/swarm.sh check` | 8 checks PASS (hearing, messages, ping, capture, cutting a link, removing and adding a drone) |
| Follow test | `RADIO=ns3 bash network/swarm_test.sh` | 10 radio and sensor flight checks PASS; reports in `swarm-test-results/` |
| Full-mission test | `bash network/mission_test.sh` (`RUNS=3` for a baseline) | 10 checks PASS per run; report in `mission-test-results/` |
| Radio transport tests | `docker run --rm -v "$PWD/network:/opt/network:ro" boeing3-uavlnq:local python3 -m unittest discover -s /opt/network -p test_radio.py -v` | 30 tests OK |
| Search mission tests | `cd network && python3 -m unittest test_search -v` | 8 tests OK |
| Attack-run acceptance | `python3 network/verify_attack_run.py experiment-results/RUN_ID --expect healthy-rtl` (or `blocked-rtl`, `flood`) | The checker confirms the expected case |
| Baseline check | `python3 network/check_baseline.py RUN_DIR` | Clean runs: exit 0; attack runs: exit 1 with the reasons |
| Command center | `python command-center.py configs/example_config.yaml` | Runs one ForceRTL experiment on drones 2 and 3 and prints the result summary; a bad config prints the problem and exits 1 |

Known issues:
- One earlier follow-test run failed formation accuracy and an unchanged repeat passed; the cause is
  still open.
- Outside Docker, `test_radio.py` skips its 13 simulator tests (they need the compiled ns-3 radio).
- Stop the grounded swarm after the network checks with `bash network/swarm.sh down`.

---

## What each file does

### Top level: the team's shared setup

| File | What it does |
|---|---|
| `Dockerfile` | Builds the team base image in stages: Ubuntu 22.04, the ArduCopter simulator (Copter 4.7.0), and a pinned Python environment. Every container in the testbed starts from this image. |
| `docker-compose.yml` | Defines the `base` service, the shared network `boeing3_net` (172.28.0.0/24, with fixed addresses for ground control and drones) and the `boeing3_runs` volume where runs are saved. All the other compose files build on this one. |
| `requirements.txt` / `constraints.txt` | The Python packages the base image installs, and the exact versions that were installed. Pinning them means everyone gets identical results. |
| `verify.py` | Checks that the image is built correctly (`boeing3-verify --build`, `--runtime`, `--smoke`, `--all`). It fails the build if a package is missing or the wrong version. |
| `.dockerignore` | Keeps the base image build small by only sending the files it needs. |
| `docker-compose.swarm-preview.yml` | An early preview of one container per drone. Kept for reference; the working swarm is in `network/`. |
| `docker-compose.uavlnq.yml` | Builds the UAVLnQ image (the base image plus ns-3, UAVLnQ's Python 3.9 tools, and the swarm radio). It can also run UAVLnQ's original 3-drone mission by itself. |
| `docker-compose.network.yml` | The ground control container for the swarm, plus a `capture` tool that records network traffic. The drone and air containers are started by `swarm.sh`. |
| `command-center.py`, `configs/` | Runs one experiment from a YAML config file (see Command Center above). |

### `network/`: the swarm

| File | What it does |
|---|---|
| `swarm.sh` | The one command for everything: start and stop the swarm, add or remove drones, fly missions, run tests and the demo. It creates each drone container itself, working out its address, ID and start point from its number. |
| `swarm_link.py` | Each drone's "companion computer", running next to its autopilot. It shares the drone's position over the radio and flies the mission: the leader flies the route, and the followers use ArduPilot's Follow mode, steered by radio or by a simulated onboard sensor. |
| `drone.sh` | Starts one drone inside its container: the ArduPilot simulator plus `swarm_link.py`. It also sends a copy of the drone's data to QGroundControl on your laptop. |
| `gcs_monitor.py` | Ground control. It listens for every drone's heartbeat and records which ones it can hear and from which address. |
| `status.py` | Turns everyone's status files into the tables you see in `status` and `watch`, and checks the pass/fail rules used by `check` and `demo`. |
| `capture.sh` | Records network traffic with tcpdump and lists which devices were heard. The saved `.pcap` opens in Wireshark. |
| `missions.json` | The missions you can fly (`square`, `triangle`, `search`, `uavlnq`, `sensor-follow`). To add one, add an entry here. |
| `radio_bridge.py` | The drone side of the receive-gated radio: wraps each message in a versioned envelope and accepts only deliveries the ns-3 radio actually received. |
| `experiment.py` | The managed experiment runner behind `swarm.sh run`: fresh containers, one scheduled attack, saved evidence. |
| `verify_attack_run.py` | Checks an attack run's saved evidence: delivery, timing and the expected effect. |
| `search_mission.py` | The search mission's sweep and its scoring. |
| `swarm_test.sh` / `swarm_test.py` | The automatic follow test (radio and sensor following, leader radio cut). |
| `mission_test.sh` / `mission_test.py` | The full-mission test with a capture, and the clean baseline (`summary`). |
| `radio_check.py` | Reads a capture or the radio's logs: who was heard, claimed IDs, signed or encrypted frames. |
| `experiment_metrics.py`, `run_summary.py`, `check_baseline.py`, `ai_summary.py` | After a run: metrics, one summary file per run, the rule-based verdict, and the offline AI summary. |
| `test_radio.py`, `test_search.py` | Unit tests for the radio transport and the search mission. |
| `README.md` | Detailed notes: addresses and ports, how the ns-3 radio and the sensor work, formation spots, and what `check` tests. |

### `uavlnq/`: UAVLnQ, with our changes

| File | What it does |
|---|---|
| `scratch/swarm-air/main.cc` | **The swarm's radio.** UAVLnQ's ns-3 Wi-Fi mesh, adapted to carry messages between the drone containers. A message only arrives if the simulated Wi-Fi delivers it, and each drone's ns-3 node sits where the drone really is, so distance matters. |
| `scratch/swarm-air/CMakeLists.txt` | Tells ns-3 how to build the swarm radio program. |
| `scratch/3-Leader-Follower-Drone-Mesh/` | UAVLnQ's original ns-3 mesh, where the leader's orders are sent at 20, 30 and 40 seconds. Used by UAVLnQ's own run. |
| `scratch/3-Leader-Follower-Drone-Mesh-with-attacker/` | The same mesh with UAVLnQ's attacker node. This is the starting point for our attack work. |
| `scratch/Multi-Leader-Follower-Drone-Mesh/` and `scratch/multihop-*` | UAVLnQ's other ns-3 examples, kept for reference. |
| `docker/Dockerfile` | Builds the UAVLnQ image on top of the team base image: ns-3.44, UAVLnQ's mesh programs, the swarm radio and a Python 3.9 environment (UAVLnQ's DroneKit needs 3.9). |
| `docker/run_uavlnq.sh` | Runs UAVLnQ's original 3-drone mission inside one container, in a fresh run folder, with no screen needed. |
| `connect.py` | UAVLnQ's controller: it connects to the drones, starts ns-3 and flies the waypoints that ns-3 delivers. We changed it so it runs without a screen and stops by itself when the mission ends (task 1.5.6). |
| `Mavlink-NS3-Parser.py` | Receives the leader's orders from ns-3 and writes them into each follower's mission file. |
| `mission_commands.py` | The building blocks UAVLnQ's drones fly with: move to a waypoint, wait, return home, land. |
| `mission/mission-drone-1.pln` | UAVLnQ's leader route (`drone,east,north,up` in metres). Our `uavlnq` mission reads it too. |
| `drones_config.json` | Ports and the ns-3 settings for UAVLnQ's own run. |
| `tools/setup_uavlnq.sh`, `.devcontainer/` | The Sprint 1 setup for running UAVLnQ in a Codespace without Docker. |
| `docs/` | The Sprint 1 code review and architecture diagram, plus evidence from the first UAVLnQ run in Docker. |

### `docs/sprint1/`

| File | What it does |
|---|---|
| `codeReview.md` | The Sprint 1 code review of UAVLnQ: 29 findings and how each one is being handled. |
| `uavlnq-architecture.png` | The UAVLnQ architecture diagram with the files behind each part. |

---

## Where things stand

- **Done (Semester 1, Fall 2026).**
  - Shared Docker image; UAVLnQ in Docker.
  - A drone swarm of 1 to 20 drones (leader plus followers, added and removed with one command) over UAVLnQ's ns-3 mesh, with five missions.
  - Followers that find the leader by radio or by onboard sensor.
  - A receive-gated radio: a message reaches a drone only if the simulated Wi-Fi delivered it.
  - Managed experiments with UAVLnQ's ForceRTL and HeartbeatFlood attacks, saved evidence, and a command center that runs them from YAML.
  - A 13-attack suite (branch `sprint4/attacks`).
  - Network, flight and mission tests; a rule-based baseline check and an offline AI run summary.
- **Next (Semester 2).**
  - Move the 13 attacks onto the receive-gated radio.
  - Attack detection and operator alerts; mission scoring.
  - Save each run to the database (PostgreSQL schema and proof of concept on `sprint3/database`).
  - AI that recommends the next scenario from an approved catalog.

## Credits

`uavlnq/` is based on UAVLnQ, an open-source ArduPilot + ns-3 testbed. Its original README is in `uavlnq/README.md`.
