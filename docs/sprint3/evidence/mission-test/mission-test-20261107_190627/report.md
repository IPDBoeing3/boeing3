# Full-mission test, 20261107_190627 UTC

- **Mission:** `square`, followers find the leader by radio
- **Radio between the drones:** UAVLnQ's ns-3 Wi-Fi mesh (air container)
- **Result:** 10 of 10 checks passed

## Results

| Result | Check | Detail |
|---|---|---|
| PASS | Run starts clean | moved 16 files and folders to /data/archive/before-mission-test-20261107_190627; every drone starts from default parameters |
| PASS | 3 drones on the ground with GPS | after 11 s |
| PASS | Ground control sees every drone on the ground (position, GPS, battery) | drone1 at 37.229600, -80.413900, GPS RTK fixed (10 sats), battery 100%; drone2 at 37.229600, -80.413750, GPS RTK fixed (10 sats), battery 100%; drone3 at 37.229600, -80.413600, GPS RTK fixed (10 sats), battery 100% |
| PASS | Followers get into formation | drone2 and drone3 following the leader 50 s after the mission started |
| PASS | Followers hold the formation | drone2 typical 1.9 m (worst 9.6 m); drone3 typical 2.9 m (worst 7.6 m); limit 8 m typical, judged while flying the route |
| PASS | Ground control tracks every drone for the whole flight | drone1 195 updates, longest gap 0.4 s, up to 20.0 m, battery 100% to 59%, modes STABILIZE > GUIDED > RTL; drone2 195 updates, longest gap 1.0 s, up to 25.5 m, battery 100% to 58%, modes STABILIZE > GUIDED > FOLLOW > RTL; drone3 195 updates, longest gap 1.0 s, up to 30.0 m, battery 100% to 58%, modes STABILIZE > GUIDED > FOLLOW > RTL; limits: gap at most 3 s, height at least 10 m |
| PASS | Capture: every drone is heard on the radio | drone1 356, drone2 356, drone3 355 messages on 'radio: drone -> air (into ns-3)' in 60 s |
| PASS | Capture: every drone's position reaches ground control | drone1 624, drone2 59, drone3 59 positions; 24583 of 24583 packets plain MAVLink, 0 signed |
| PASS | Every drone lands | all 3 drones down 62 s after landing was ordered |
| PASS | Ground control sees every drone land | drone1 0.0 m, disarmed, RTL; drone2 0.0 m, disarmed, RTL; drone3 0.0 m, disarmed, RTL (ground control's last view) |

## What ground control saw (from takeoff to landing)

| Drone | Updates | Longest gap (s) | Highest (m) | Battery | Modes |
|---|---:|---:|---:|---|---|
| drone1 | 195 | 0.4 | 20.0 | 100% → 59% | STABILIZE → GUIDED → RTL |
| drone2 | 195 | 1.0 | 25.5 | 100% → 58% | STABILIZE → GUIDED → FOLLOW → RTL |
| drone3 | 195 | 1.0 | 30.0 | 100% → 58% | STABILIZE → GUIDED → FOLLOW → RTL |

## Formation error (metres from each follower's spot in the V)

| Drone | Typical | 95% of the time under | Worst |
|---|---:|---:|---:|
| drone2 | 1.9 | 7.3 | 9.6 |
| drone3 | 2.9 | 5.9 | 7.6 |

## Network capture (60 s while flying)

24583 of 24583 packets were plain MAVLink; 0 signed. Full report: `radio-check.md`.

| Link | Packets | Per second | Main messages |
|---|---:|---:|---|
| telemetry: drone -> QGroundControl (laptop) | 19881 | 331.4 | AHRS2 1785, ATTITUDE 1785, VFR_HUD 1785, SIMSTATE 1785 |
| radio: drone -> air (into ns-3) | 1067 | 17.8 | GLOBAL_POSITION_INT 893, HEARTBEAT 174 |
| radio: air -> drone (out of ns-3) | 1977 | 33.0 | GLOBAL_POSITION_INT 1694, HEARTBEAT 283 |
| telemetry: drone -> ground control | 1481 | 24.7 | GLOBAL_POSITION_INT 742, VFR_HUD 178, SYS_STATUS 178, GPS_RAW_INT 178 |
| telemetry: QGroundControl (laptop) -> drone | 177 | 3.0 | HEARTBEAT 177 |

## Timeline

| Seconds from start | Event |
|---|---|
| 0 | clean |
| 13 | ready |
| 13 | gcs ground |
| 13 | mission start |
| 14 | radio start |
| 63 | radio following |
| 64 | fly start |
| 154 | fly end |
| 155 | radio land |
| 217 | radio landed |
| 221 | mission landed |

## Files

- `results.txt`: the PASS/FAIL lines
- `metrics.json`: the numbers, used by `summary`
- `gcs-track.csv`: ground control's view of every drone, once a second, takeoff to landing
- `capture.pcap`, `radio-check.md`, `radio-check.json`: the network capture and its check
- `formation/`, `status/`: formation logs and status files at the end of the run
