# Acceptance tests: ground control (3.1.12)

| | |
|---|---|
| **Author** | Afeef (AliAI11) |
| **Card** | 3.1.12 Run acceptance tests for ground control and log the results |
| **Tested** | Ground control (`network/gcs_monitor.py`, 3.1.7) during a full 3-drone mission over the ns-3 radio |
| **How** | `RUNS=3 bash network/mission_test.sh` (see `docs/sprint3/mission-test.md`) |
| **When** | Nov 7, 2026: 3 runs, mission `square`, 3 drones, ns-3 radio |

## Result

**All 7 acceptance criteria passed in all 3 runs.**

| # | Acceptance criterion | Checked by | Run 1 (185613) | Run 2 (190243) | Run 3 (190627) |
|---|---|---|---|---|---|
| GC-1 | Before takeoff, ground control has every drone's position, a 3D GPS fix and its battery | Ground control sees every drone on the ground | PASS | PASS | PASS |
| GC-2 | From takeoff to landing, ground control never goes more than 3 s without any drone's position | Ground control tracks every drone for the whole flight | PASS (longest gap 1.0 s) | PASS (1.0 s) | PASS (1.0 s) |
| GC-3 | Ground control sees every drone take off (armed, above 10 m) | Ground control tracks every drone for the whole flight | PASS | PASS | PASS |
| GC-4 | Ground control sees every drone land (1 m or lower, disarmed) | Ground control sees every drone land | PASS | PASS | PASS |
| GC-5 | Every drone's position reaches ground control over the network | Capture: every drone's position reaches ground control | PASS | PASS | PASS |
| GC-6 | Every drone is heard on the swarm radio while ground control tracks it | Capture: every drone is heard on the radio | PASS | PASS | PASS |
| GC-7 | The swarm completes the mission while ground control watches: formation reached and held, every drone lands | Followers get into formation / hold the formation / every drone lands | PASS | PASS | PASS |

Each run also passed the clean start and the GPS check: 10 of 10 checks per run, 30 of 30 in total.

## What ground control showed

In every run, ground control reported each drone's position, height, speed, flight mode and battery from the
ground (100% battery, 3D GPS fix with 10 satellites) through takeoff to 20, 25 and 30 m, the switch to FOLLOW
mode, about 10 m/s around the square, and the landing. Battery dropped to about 76% by the end of the route.

Example, run 2 at 30 s into the route:

    drone1 OK GUIDED armed | 37.230501, -80.413271, 20.0 m up, 10.2 m/s | battery 88% 12.6 V | GPS RTK fixed, 10 sats
    drone2 OK FOLLOW armed | 37.230369, -80.413128, 25.0 m up, 10.2 m/s | battery 88% 12.6 V | GPS RTK fixed, 10 sats
    drone3 OK FOLLOW armed | 37.230367, -80.413534, 30.0 m up, 10.2 m/s | battery 88% 12.6 V | GPS RTK fixed, 10 sats

## Evidence

`docs/sprint3/evidence/mission-test/`, one folder per run:

- `report.md`: every check with its detail, what ground control saw, formation error, the capture summary, a timeline
- `results.txt`: the PASS/FAIL lines
- `gcs-track.csv`: ground control's view of every drone, once a second, takeoff to landing
- `radio-check.md`: the network capture check
- `metrics.json`: the numbers

`baseline.md` combines the 3 runs into normal ranges.

## Not covered yet

- Ground control only watches. Sending commands from ground control to the swarm was removed from Sprint 3
  (cards 3.1.1 and 3.1.3 were deleted).
- Saving ground control's data in the database moves to next semester, with the database itself.
