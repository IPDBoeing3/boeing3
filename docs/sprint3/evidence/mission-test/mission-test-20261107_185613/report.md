# Full-mission test, 20261107_185613 UTC

- **Mission:** `square`, followers find the leader by radio
- **Radio between the drones:** UAVLnQ's ns-3 Wi-Fi mesh (air container)
- **Result:** 10 of 10 checks passed

## Results

| Result | Check | Detail |
|---|---|---|
| PASS | Run starts clean | moved 17 files and folders to /data/archive/before-mission-test-20261107_185613; every drone starts from default parameters |
| PASS | 3 drones on the ground with GPS | after 11 s |
| PASS | Ground control sees every drone on the ground (position, GPS, battery) | drone1 at 37.229600, -80.413900, GPS RTK fixed (10 sats), battery 100%; drone2 at 37.229600, -80.413750, GPS RTK fixed (10 sats), battery 100%; drone3 at 37.229600, -80.413600, GPS RTK fixed (10 sats), battery 100% |
| PASS | Followers get into formation | drone2 and drone3 following the leader 50 s after the mission started |
| PASS | Followers hold the formation | drone2 typical 2.2 m (worst 4.9 m); drone3 typical 2.5 m (worst 5.6 m); limit 8 m typical, judged while flying the route |
| PASS | Ground control tracks every drone for the whole flight | drone1 197 updates, longest gap 0.3 s, up to 20.0 m, battery 100% to 59%, modes STABILIZE > GUIDED > RTL; drone2 197 updates, longest gap 1.0 s, up to 25.2 m, battery 100% to 58%, modes STABILIZE > GUIDED > FOLLOW > RTL; drone3 197 updates, longest gap 1.0 s, up to 30.0 m, battery 100% to 58%, modes STABILIZE > GUIDED > FOLLOW > RTL; limits: gap at most 3 s, height at least 10 m |
| PASS | Capture: every drone is heard on the radio | drone1 355, drone2 354, drone3 354 messages on 'radio: drone -> air (into ns-3)' in 60 s |
| PASS | Capture: every drone's position reaches ground control | drone1 642, drone2 59, drone3 60 positions; 27195 of 27195 packets plain MAVLink, 0 signed |
| PASS | Every drone lands | all 3 drones down 62 s after landing was ordered |
| PASS | Ground control sees every drone land | drone1 0.0 m, disarmed, RTL; drone2 0.0 m, disarmed, RTL; drone3 0.0 m, disarmed, RTL (ground control's last view) |

## What ground control saw (from takeoff to landing)

| Drone | Updates | Longest gap (s) | Highest (m) | Battery | Modes |
|---|---:|---:|---:|---|---|
| drone1 | 197 | 0.3 | 20.0 | 100% → 59% | STABILIZE → GUIDED → RTL |
| drone2 | 197 | 1.0 | 25.2 | 100% → 58% | STABILIZE → GUIDED → FOLLOW → RTL |
| drone3 | 197 | 1.0 | 30.0 | 100% → 58% | STABILIZE → GUIDED → FOLLOW → RTL |

## Formation error (metres from each follower's spot in the V)

| Drone | Typical | 95% of the time under | Worst |
|---|---:|---:|---:|
| drone2 | 2.2 | 4.7 | 4.9 |
| drone3 | 2.5 | 4.8 | 5.6 |

## Network capture (60 s while flying)

27195 of 27195 packets were plain MAVLink; 0 signed. Full report: `radio-check.md`.

| Link | Packets | Per second | Main messages |
|---|---:|---:|---|
| telemetry: drone -> QGroundControl (laptop) | 19904 | 331.7 | AHRS2 1782, ATTITUDE 1782, VFR_HUD 1782, SIMSTATE 1782 |
| radio: drone -> air (into ns-3) | 1063 | 17.7 | GLOBAL_POSITION_INT 891, HEARTBEAT 172 |
| radio: air -> drone (out of ns-3) | 2031 | 33.9 | GLOBAL_POSITION_INT 1727, HEARTBEAT 304 |
| telemetry: drone -> ground control | 2760 | 46.0 | TERRAIN_DATA 1260, GLOBAL_POSITION_INT 761, VFR_HUD 178, SYS_STATUS 178 |
| telemetry: QGroundControl (laptop) -> drone | 1437 | 23.9 | TERRAIN_DATA 1260, HEARTBEAT 177 |

## Timeline

| Seconds from start | Event |
|---|---|
| 0 | clean |
| 13 | ready |
| 13 | gcs ground |
| 14 | mission start |
| 14 | radio start |
| 64 | radio following |
| 65 | fly start |
| 155 | fly end |
| 156 | radio land |
| 219 | radio landed |
| 222 | mission landed |

## Files

- `results.txt`: the PASS/FAIL lines
- `metrics.json`: the numbers, used by `summary`
- `gcs-track.csv`: ground control's view of every drone, once a second, takeoff to landing
- `capture.pcap`, `radio-check.md`, `radio-check.json`: the network capture and its check
- `formation/`, `status/`: formation logs and status files at the end of the run
