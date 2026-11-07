# Full-mission test and baseline (3.1.6, 2.1.3)

| | |
|---|---|
| **Author** | Afeef (AliAI11) |
| **Cards** | 3.1.6 Run a full mission from ground control with 3 drones and the network; 2.1.3 Capture each run's network traffic and confirm every drone shows up; the clean baseline for #106 |
| **Files** | `network/mission_test.sh` (runs the test), `network/mission_test.py` (the checks, the report and the baseline), `network/radio_check.py` (new `--json` output) |
| **Evidence** | `docs/sprint3/evidence/mission-test/` |

## Run it

```bash
bash network/mission_test.sh              # one run, about 6 minutes
RUNS=3 bash network/mission_test.sh       # three runs in a row, then baseline.md comparing them
bash network/mission_test.sh summary      # rebuild baseline.md from every saved run
```

Results go to `mission-test-results/` (not committed). Options: `MISSION=square|uavlnq|sensor-follow`,
`FLY_S=90` (seconds flying the route), `CAPTURE_S=60` (seconds of capture), `RADIO=direct`.

## What it does

One command flies a whole mission over the ns-3 radio, takeoff to landing, with a network capture running.
It reuses the follow test's steps (`swarm_test.py`: clean start, GPS, formation, landing) and adds what the
follow test does not check: what ground control sees (3.1.7) and what the network carries (2.1.3).

| # | Check | PASS when |
|---|---|---|
| 1 | Run starts clean | The last run's files are archived; every drone starts from default parameters |
| 2 | 3 drones on the ground with GPS | Within 4 minutes |
| 3 | Ground control sees every drone on the ground | Fresh position, 3D GPS fix and battery reading for every drone |
| 4 | Followers get into formation | Both followers FOLLOWING within 4 minutes |
| 5 | Followers hold the formation | Typical formation error at most 8 m while flying the route (after 10 s settling in) |
| 6 | Ground control tracks every drone for the whole flight | From takeoff to landing, never more than 3 s without each drone's position; each drone seen armed and above 10 m |
| 7 | Capture: every drone is heard on the radio | Every drone's messages appear on the link into ns-3 |
| 8 | Capture: every drone's position reaches ground control | GLOBAL_POSITION_INT from every drone on the link to ground control |
| 9 | Every drone lands | All drones down and disarmed within 5 minutes of the landing order |
| 10 | Ground control sees every drone land | Ground control's last view: every drone at 1 m or lower, disarmed |

Ground control's view is saved once a second (`gcs-track.csv`), and the capture is checked by
`radio_check.py`. Each run saves `report.md`, `results.txt`, `metrics.json`, the capture and its check.

## Results: 3 runs on Nov 7, 2026, 30 of 30 checks passed

Mission `square`, 3 drones, ns-3 radio, QGroundControl open on the laptop.

| Run (UTC) | Checks | Formation reached | Packets in the 60 s capture | Plain MAVLink | Signed |
|---|---|---:|---:|---:|---:|
| 20261107_185613 | 10 of 10 | 50 s | 27,195 | 100% | 0 |
| 20261107_190243 | 10 of 10 | 51 s | 24,392 | 100% | 0 |
| 20261107_190627 | 10 of 10 | 50 s | 24,583 | 100% | 0 |

In every run, ground control followed all three drones from 100% battery on the ground, through takeoff to
20, 25 and 30 m, the switch to FOLLOW mode and about 10 m/s around the square, down to about 76% battery and
the landing. Each drone sent 354 to 356 messages into the ns-3 radio in 60 s, and every drone's position
reached ground control.

## Baseline: the normal ranges (no attacks)

From `evidence/mission-test/baseline.md`. An attack run is compared against these ranges.

| Measure | Unit | Min | Median | Max |
|---|---|---:|---:|---:|
| Time to get into formation | s | 49.7 | 50.6 | 50.7 |
| Flight time, takeoff to landing | s | 203.8 | 204.8 | 205.1 |
| drone2 formation error, typical | m | 1.9 | 2.2 | 3.2 |
| drone2 formation error, worst | m | 4.9 | 6.5 | 9.6 |
| drone3 formation error, typical | m | 2.4 | 2.5 | 2.9 |
| drone3 formation error, worst | m | 5.6 | 6.8 | 7.6 |
| drone1 longest gap at ground control | s | 0.3 | 0.4 | 0.4 |
| drone2 longest gap at ground control | s | 1.0 | 1.0 | 1.0 |
| drone3 longest gap at ground control | s | 1.0 | 1.0 | 1.0 |
| Radio into ns-3 (drone → air) | packets/s | 17.7 | 17.7 | 17.8 |
| Radio out of ns-3 (air → drone) | packets/s | 30.1 | 33.0 | 33.9 |
| Drone → ground control | packets/s | 24.7 | 24.7 | 46.0 |
| Drone → QGroundControl (laptop) | packets/s | 331.1 | 331.4 | 331.7 |
| QGroundControl → drone | packets/s | 3.0 | 3.0 | 23.9 |
| Signed MAVLink frames | per run | 0 | 0 | 0 |

## Notes

- **The radio is very steady** (17.7 to 17.8 packets/s into ns-3, about 6 per drone per second). A flood or a
  silenced drone would stand out clearly against this.
- **The ground-control and QGroundControl links vary more.** In one run, drone → ground control was 46 packets/s
  instead of about 25. Drone 1 sent its position about 10 times a second, and the followers about once a second.
  In the 3.1.7 capture it was the other way around. The swarm's own follower settings change these rates
  during a flight. QGroundControl's traffic also depends on whether it is open and what it asks for. For attack
  comparisons, the radio rates and ground control's gaps are the more reliable measures.
- **Formation:** the typical error stayed between 1.9 and 3.2 m (limit 8 m). The worst moments, up to 9.6 m,
  come from the leader turning corners.

## For #106: comparing an attack run

Run the same test while an attack is active, then compare its `report.md` and `metrics.json` with the ranges
above. What each of #106's attacks should change:

| Attack | Where it should show |
|---|---|
| ForceRTL | Ground control's mode history for the target drone switches to RTL mid-route (`gcs-track.csv`); formation and flight time leave the normal range |
| HeartbeatFlood | HEARTBEAT counts and packets/s on the radio jump far above the normal range, with system IDs other than 1 to 3 (`radio-check.md`) |

The attack runs wait for the attacker to be connected to the swarm (Victor's network change).
