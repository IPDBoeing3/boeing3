# Automatic follow test

| | |
|---|---|
| **Author** | Afeef (AliAI11) |
| **Backlog** | 2.2.5 Clear old orders at the start of every run; new task: automatic follow test and run report |
| **Files** | `network/swarm_test.sh` (runs the test), `network/swarm_test.py` (the checks and the report) |

`bash network/swarm.sh check` proves the **network** works: who hears whom, ping, packet capture, a
drone's link cut or removed. It never flies, so it can't tell whether the followers actually follow the
leader. This test can. It flies both kinds of mission, cuts the leader's radio in each, and checks that
the followers do the right thing.

## Run it

From the top of the repo, with Docker running and `boeing3-base:local` built (and `boeing3-uavlnq:local`
too, if you want the ns-3 radio):

```bash
bash network/swarm_test.sh
```

It takes about 10 minutes. QGroundControl shows the drones flying if it's open. At the end it prints the
results and copies everything into `swarm-test-results/swarm-test-<time>/` in the repo folder (that
folder is not meant to be committed).

## What it does

| Step | What happens | PASS when |
|---|---|---|
| Clean start (2.2.5) | `swarm.sh down`, then everything the last run left on the runs volume is moved to `/data/archive/before-<time>/`: status files, formation logs, the mission file, the simulator's world positions, and each drone's folder with its `eeprom.bin`, where ArduPilot keeps the parameters the last mission set | nothing from the last run is left, so every drone starts from default parameters |
| Start | `swarm.sh up 3` | 3 drones on the ground with GPS within 4 minutes |
| Radio mission | `swarm.sh start square`; when drones 2 and 3 are `FOLLOWING`, 30 s of normal following, then `swarm.sh link-off 1` | followers get into formation; their typical formation error is at most 8 m; after the cut they notice the leader is silent and fly home within 20 s |
| Sensor mission | `swarm.sh start sensor-follow`, the same steps | followers get into formation; typical error at most 15 m; after the cut they **keep following** for at least 20 s, because they measure the leader with their own sensor |
| Landing | `swarm.sh land` after each mission | every drone back on the ground within 5 minutes |

"Typical" is the median. The error always jumps for a few seconds when the leader turns a corner, so the
worst value is reported but not judged. The first 10 s of following are not judged either, while the
followers are still flying into their spots. In the radio mission the formation is judged up to the radio
cut; in the sensor mission it is judged all the way to landing, before and after the cut, because the cut
should make no difference there. A follower that has really stopped following drifts 30–50 m away within
seconds, so the limits leave plenty of room between "following" and "not following". The sensor limit is
higher because the simulated sensor is noisy and lags at corners. Check the limits against a few runs on
your own machine; they are at the top of `network/swarm_test.py`.

## What it saves

| File | What's in it |
|---|---|
| `report.md` | Results table, formation error per follower, the chart, a timeline of the run |
| `formation.png` | Formation error around the moment the leader's radio was cut, one panel per mission |
| `results.txt` | Just the PASS/FAIL lines |
| `formation/` | Each follower's formation-error log, one row per second while it follows |
| `status/` | Every drone's and ground control's status file at the end |
| `events.json` | When each step happened |

The same folder stays in the runs volume at `/data/network/swarm-test-<time>/` until the next test archives it.

## Options

| Setting | What it does |
|---|---|
| `SETTLE_S=60 bash network/swarm_test.sh` | Measure normal following for longer before the cut (default 30 s) |
| `RADIO=direct bash network/swarm_test.sh` | Fly without the ns-3 radio |
| `LINK_CUT=ifdown bash network/swarm_test.sh` | Cut the radio by switching drone1's network interface off. Only for a Docker without tc/netem: the test reports FAIL if `link-off` didn't really cut the radio |

The limits are at the top of `network/swarm_test.py`.

## Why it matters

Formation error is the number the attacks in later sprints should make worse. This test measures it on a
normal run and saves it with the run, so an attack run can be compared with a clean baseline run, and so
2.1.8 (10 baseline missions in a row, every run saved) can reuse it.
