# boeing3: UAV swarm cyber testbed

A software-only cyber testbed for drone swarms, built by Virginia Tech's IPD Boeing 3 team in partnership
with Boeing. Simulated ArduPilot drones fly as a leader-follower swarm in Docker, and every message between
drones crosses UAVLnQ's ns-3 Wi-Fi mesh, so distance and interference matter. Attacks run as managed
experiments that save their evidence, and fixed rules compare each run with clean runs. Everything runs
the same way on Windows, macOS and Linux.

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

**Contents:** [Getting started](#getting-started-first-time) ·
[Experiments](#running-experiments) · [Tests](#running-the-tests) ·
[Commands](#command-reference) · [Attack suite](#attack-suite-13-attacks) ·
[Files](#what-each-file-does) · [Status](#where-things-stand)

---

## Getting started (first time)

Do these once, in order. All commands run from a terminal at the repository root:
- **macOS:** Terminal
- **Linux:** any terminal
- **Windows:** an Ubuntu **WSL 2** terminal, with Docker Desktop's WSL integration turned on for that
  distribution. Clone into `~/src/boeing3` inside WSL for faster file access
  ([Docker's WSL guidance](https://docs.docker.com/desktop/features/wsl/best-practices/)).

Shell scripts must keep LF line endings; `.gitattributes` enforces this for new clones. Errors such as
`$'\r': command not found` mean a file has Windows (CRLF) endings; convert it to LF.

**1. Install the tools**

- **Docker Desktop** (Windows or macOS) or Docker Engine (Linux). Start it, and under
  **Settings → Resources** give it at least **8 GB of memory and 4 CPUs**.
- **Git**, already installed on macOS and Linux.
- **QGroundControl** from qgroundcontrol.com: the map that shows the drones. Optional, but the best view
  of the swarm.
- **Python 3.9 or newer** on the laptop, for the managed experiments and the command center.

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

**4. Build the team base image** (6–30 minutes, once)

```bash
docker compose build base
```

Done when you see `Image boeing3-base:local Built`: the ArduPilot simulator and the Python tools.

**5. Build the UAVLnQ image** (15–30 minutes, once)

```bash
docker compose -f docker-compose.yml -f docker-compose.uavlnq.yml build uavlnq
```

Done when you see `Image boeing3-uavlnq:local Built`: ns-3, UAVLnQ and the swarm's radio.

**6. Verify the image and start the swarm**

```bash
docker compose run --rm base boeing3-verify --all
```

Every check should pass, including packet capture and a live simulator heartbeat. Then open
QGroundControl and run:

```bash
RADIO=ns3 bash network/swarm.sh up 3
```

After about 60 seconds QGroundControl shows **Vehicle 1, 2 and 3** over Blacksburg. Click **Ok** on the
firmware popup. Without QGroundControl, `bash network/swarm.sh status` shows who hears whom.

**7. Fly**

```bash
bash network/swarm.sh start
bash network/swarm.sh watch
```

The leader flies a 100 m square and the other two follow it in a V. `watch` is a live table; Ctrl+C stops
watching (the drones keep flying).

**8. Stop everything**

```bash
bash network/swarm.sh down
```

After the first time, only steps 6–8 are needed. **Don't press** QGroundControl's Arm, Takeoff or Start
buttons: `swarm.sh` flies the swarm and QGroundControl is only the screen. Its **Land** and **Return**
buttons are safe.

---

## Running experiments

### Python packages on the laptop (once)

The command center and the unit tests run on the laptop and need four packages. macOS (Homebrew)
and recent Linux refuse `pip install` outside a virtual environment, so create one in the repository
(`.venv` is ignored by Git):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install pyyaml==6.0.4 cerberus==1.3.8 click==8.5.0 pymavlink==2.4.42
```

In each new terminal, run `source .venv/bin/activate` before using the command center or the tests.

### Managed attack experiments

A managed experiment starts fresh containers, waits until the followers are in formation, runs one
attack, lands the drones and saves the evidence in `experiment-results/<run-id>/`. A packet reaches a
drone only if the simulated radio delivered it, and the saved report audits every delivery.

List the attacks, then fly a clean run, each attack, and the search mission:

```bash
bash network/swarm.sh attacks
bash network/swarm.sh run square --drones 3 --attack none
bash network/swarm.sh run square --drones 3 --attack ForceRTL --targets 2,3 --at 50
bash network/swarm.sh run square --drones 3 --attack HeartbeatFlood --at 50
bash network/swarm.sh run search --drones 3 --point 24,75
```

`--at` is seconds **after** formation. ForceRTL needs `--targets`, the drones to send home. Details,
expected output and the search mission are in [experiment usage](docs/sprint3/experiment-usage.md).

### Command center

`command-center.py` runs one experiment from a YAML file, so an experiment can be saved, shared and
repeated exactly. With the `.venv` active:

```bash
python3 command-center.py configs/example_config.yaml
```

It prints timestamped progress and ends with a result summary. An invalid config is rejected before
anything starts: the problem is printed (for example `{'n_drones': ['min value is 1']}`) and the exit
code is 1.

| YAML key | Type | Required | Default | Allowed values | Meaning |
|---|---|---|---|---|---|
| `n_drones` | integer | yes | — | 1 to 20 | Number of drones |
| `mission.name` | string | yes | — | `square`, `triangle`, `uavlnq`, `sensor-follow` | Mission to fly |
| `attack.name` | string | no | `none` | `none`, `ForceRTL`, `HeartbeatFlood` | Attack to run |
| `attack.exec_at` | integer | no | `0` | 0 or more | Seconds after formation when the attack starts |
| `attack.targets` | list of integers | no | every follower | 1 to 20 | ForceRTL only: drones to send home |
| `attack.pos.relative_x`, `_y`, `_z` | integer | no | `0` | — | Attacker position, in metres from the leader's start |
| `runtime_limit` | integer | yes | — | 0 or more | Maximum run time in seconds |
| `radio` | string | no | `ns3` | — | Reserved; experiments always use the ns-3 radio |

### After a run: metrics, baseline check and AI summary

These scripts turn saved runs into one summary per run, compare each run with the clean runs using fixed
rules, and ask a small local model to explain the result. The rules decide; the model only explains.

Convert the finished runs, build the clean baseline from the `--attack none` runs, and check every run:

```bash
python3 network/experiment_metrics.py --all experiment-results --out attack-test-results
python3 network/mission_test.py summary attack-test-results
for d in attack-test-results/mission-test-*/; do
  python3 network/run_summary.py "$d"
  python3 network/check_baseline.py "$d"
done
```

Then write a plain-English summary of one run. This needs Ollama running on `localhost:11434` with
`qwen3.5:4b` pulled:

```bash
python3 network/ai_summary.py attack-test-results/mission-test-RUN
```

`check_baseline.py` writes `baseline-check.md` with a verdict and every reason, and exits 1 when a run
looks anomalous. `ai_summary.py` runs offline and replaces any summary containing a number that is not in
the run's facts with a fixed template.

---

## Running the tests

Run these from the repository root after the images are built, with the `.venv` active.

| Test | Command | Expected result |
|---|---|---|
| Base image | `docker compose run --rm base boeing3-verify --all` | Every check passes |
| Network checks | `RADIO=ns3 bash network/swarm.sh check` | 8 checks PASS: hearing, messages, ping, capture, cutting and restoring a link, removing and adding a drone |
| Follow test | `RADIO=ns3 bash network/swarm_test.sh` | 10 radio and sensor flight checks PASS; reports in `swarm-test-results/` |
| Full-mission test | `bash network/mission_test.sh` (`RUNS=3` for a baseline) | 10 checks PASS per run; report in `mission-test-results/` ([details](docs/sprint3/mission-test.md)) |
| Radio transport tests | `docker run --rm -v "$PWD/network:/opt/network:ro" boeing3-uavlnq:local python3 -m unittest discover -s /opt/network -p test_radio.py -v` | 30 tests OK |
| Search mission tests | `cd network && python3 -m unittest test_search -v` | 8 tests OK |
| Attack-run acceptance | `python3 network/verify_attack_run.py experiment-results/RUN_ID --expect healthy-rtl` (or `blocked-rtl`, `flood`) | The checker confirms the expected case |
| Baseline check | `python3 network/check_baseline.py RUN_DIR` | Clean run: exit 0. Attack run: exit 1, with the reasons |
| Command center | `python3 command-center.py configs/example_config.yaml` | One ForceRTL experiment on drones 2 and 3, ending with a result summary |

After the network checks, stop the grounded swarm with `bash network/swarm.sh down`.

**Known issues**
- One earlier follow-test run failed its formation-accuracy check; an unchanged repeat passed. The cause
  is still open.
- Outside Docker, `test_radio.py` skips its 13 simulator tests, which need the compiled ns-3 radio.

---

## Command reference

| Command | What it does |
|---|---|
| `bash network/swarm.sh demo` | The whole demo by itself, narrated, in about 10 minutes |
| `bash network/swarm.sh up 3` | Ground control and 3 drones on the ground |
| `bash network/swarm.sh add` / `remove [N]` / `size N` | Add the next drone, remove one, or set the swarm size (1 to 20) |
| `bash network/swarm.sh missions` | List the missions |
| `bash network/swarm.sh start [MISSION]` | Fly a mission: `square` (default), `triangle`, `uavlnq` or `sensor-follow` |
| `bash network/swarm.sh watch` | Live table: each drone's state, mode, height and formation error |
| `bash network/swarm.sh land` | End the mission; every drone flies home and lands |
| `bash network/swarm.sh status` | Who hears whom: ground control and every pair of drones |
| `bash network/swarm.sh ping` | Every device pings every other device |
| `bash network/swarm.sh capture 20` | Record 20 s of traffic to a `.pcap` for Wireshark |
| `bash network/swarm.sh link-off 3` / `link-on 3` | Cut drone 3's radio, then restore it |
| `bash network/swarm.sh logs drone1` | Follow one container's log (`gcs`, `air`, `drone1`, …) |
| `bash network/swarm.sh down` | Stop everything |

To have a 4th drone fly as a follower, run `add` and wait about 60 s **before** `start`.
`RADIO=direct bash network/swarm.sh up 3` uses the plain Docker network instead of the ns-3 radio.

---

## Attack suite (13 attacks)

Thirteen simulated attacks on three surfaces, on the branch
[`sprint4/attacks`](https://github.com/IPDBoeing3/boeing3/tree/sprint4/attacks):

- **Inter-drone radio:** `link-jam`, `leader-spoof`, `ghost-flood`, `heartbeat-flood`
- **Operator's QGroundControl screen:** `battery-spoof`, `location-spoof`, `ghost-drones`
- **Autopilot command port** (a compromised companion computer): `force-disarm`, `flight-terminate`,
  `force-rtl`, `set-home`, `speed-manip`, `mission-inject`

They were built and run on the earlier radio, before the receive-gated radio on main replaced it, so they
stay on that branch with their saved logs in `attacks/log/`. To try them, check out the branch and run
`bash network/swarm.sh attack NAME` during a mission (`attack off` stops it). Moving them onto the
receive-gated radio is the first Semester 2 task.

---

## What each file does

### Top level

| File | What it does |
|---|---|
| `Dockerfile` | The team base image: Ubuntu 22.04, ArduCopter SITL (Copter 4.7.0) and a pinned Python environment |
| `docker-compose.yml` | The `base` service, the shared network `boeing3_net` and the `boeing3_runs` volume |
| `docker-compose.network.yml` | The ground control container and the `capture` service |
| `docker-compose.uavlnq.yml` | The UAVLnQ image: the base image plus ns-3.44, UAVLnQ and the swarm radio |
| `requirements.txt` / `constraints.txt` | The Python packages and the exact installed versions (the lock) |
| `verify.py` | The image check (`boeing3-verify`); fails the build if a package is missing or the wrong version |
| `command-center.py`, `configs/` | Runs one experiment from a YAML config |

### `network/`: the swarm

| File | What it does |
|---|---|
| `swarm.sh` | The one command for everything: the swarm, missions, experiments, tests and the demo |
| `drone.sh` | Starts one drone: the ArduPilot simulator plus `swarm_link.py` |
| `swarm_link.py` | Each drone's companion computer: shares its position over the radio and flies the mission |
| `radio_bridge.py` | The drone side of the receive-gated radio: accepts only deliveries the ns-3 radio received |
| `gcs_monitor.py` | Ground control: records which drones it hears |
| `status.py` | The tables for `status` and `watch`, and the pass rules for `check` and `demo` |
| `capture.sh`, `radio_check.py` | Record traffic; read a capture or the radio's logs (who was heard, claimed IDs, signing) |
| `missions.json`, `search_mission.py` | The missions, and the search mission's sweep and scoring |
| `experiment.py`, `verify_attack_run.py` | The managed experiment runner behind `swarm.sh run`, and its evidence checker |
| `swarm_test.sh` / `.py`, `mission_test.sh` / `.py` | The follow test and the full-mission test |
| `experiment_metrics.py`, `run_summary.py`, `check_baseline.py`, `ai_summary.py` | Metrics, one summary per run, the rule-based verdict, and the offline AI summary |
| `test_radio.py`, `test_search.py` | Unit tests |
| `README.md` | Addresses and ports, how the radio and the onboard sensor work, formation spots |

### `uavlnq/`: UAVLnQ, with our changes

| File | What it does |
|---|---|
| `scratch/swarm-air/` | **The swarm's radio:** UAVLnQ's ns-3 Wi-Fi mesh carrying messages between the drone containers |
| `scratch/3-Leader-Follower-Drone-Mesh-with-attacker/` | UAVLnQ's mesh with its attacker node; its ForceRTL and HeartbeatFlood packets are reused |
| `scratch/` (other folders) | UAVLnQ's original ns-3 examples, kept for reference |
| `docker/` | Builds the UAVLnQ image; `run_uavlnq.sh` runs UAVLnQ's original 3-drone mission without a screen |
| `connect.py`, `Mavlink-NS3-Parser.py`, `mission_commands.py`, `mission/` | UAVLnQ's own controller, parser, flight commands and routes |
| `docs/` | UAVLnQ's install guides and diagrams, plus evidence from the first UAVLnQ run in Docker |

### `docs/`

| Folder | What it has |
|---|---|
| `sprint1/` | The UAVLnQ code review (29 findings) and architecture diagram |
| `sprint2/` | The drone data list and the follow-test notes |
| `sprint3/` | Experiment usage, the mission test, ground-control telemetry, the encryption check, and saved evidence |

---

## Where things stand

**Done (Semester 1, Fall 2026)**
- Shared Docker image; UAVLnQ in Docker.
- A swarm of 1 to 20 drones over UAVLnQ's ns-3 mesh, five missions, and followers that track the leader
  by radio or by onboard sensor.
- A receive-gated radio: a message reaches a drone only if the simulated Wi-Fi delivered it.
- Managed experiments with UAVLnQ's ForceRTL and HeartbeatFlood, saved evidence, and a command center.
- A 13-attack suite (branch `sprint4/attacks`).
- Network, flight and mission tests; a rule-based baseline check and an offline AI run summary.

**Next (Semester 2)**
- Move the 13 attacks onto the receive-gated radio.
- Attack detection and operator alerts; mission scoring.
- Save each run to the database (PostgreSQL schema and proof of concept on `sprint3/database`).
- AI that recommends the next scenario from an approved catalog.

---

## Credits and license

`uavlnq/` is based on [UAVLnQ](https://github.com/Wh02m1/UAVLnQ), an open-source ArduPilot + ns-3
testbed; its original README is in `uavlnq/README.md`. This project is released under the MIT License
(see `LICENSE`).
