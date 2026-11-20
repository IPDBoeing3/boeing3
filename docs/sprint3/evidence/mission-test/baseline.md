# Baseline: full-mission test, no attacks

3 runs saved, 3 passed every check. The numbers below come from the runs that passed every check; an attack run is compared against these ranges.

| Run (UTC) | Mission | Radio | Checks passed |
|---|---|---|---|
| 20261107_185613 | square | ns3 | 10 of 10 |
| 20261107_190243 | square | ns3 | 10 of 10 |
| 20261107_190627 | square | ns3 | 10 of 10 |

## Normal ranges

| Measure | Unit | Runs | Min | Median | Max |
|---|---|---:|---:|---:|---:|
| Time to get into formation | s | 3 | 49.7 | 50.6 | 50.7 |
| Flight time, takeoff to landing | s | 3 | 203.8 | 204.8 | 205.1 |
| drone2 formation error, typical | m | 3 | 1.9 | 2.2 | 3.2 |
| drone2 formation error, worst | m | 3 | 4.9 | 6.5 | 9.6 |
| drone3 formation error, typical | m | 3 | 2.4 | 2.5 | 2.9 |
| drone3 formation error, worst | m | 3 | 5.6 | 6.8 | 7.6 |
| drone1 longest gap at ground control | s | 3 | 0.3 | 0.4 | 0.4 |
| drone2 longest gap at ground control | s | 3 | 1.0 | 1.0 | 1.0 |
| drone3 longest gap at ground control | s | 3 | 1.0 | 1.0 | 1.0 |
| radio: air -> drone (out of ns-3) | packets/s | 3 | 30.1 | 33.0 | 33.9 |
| radio: drone -> air (into ns-3) | packets/s | 3 | 17.7 | 17.7 | 17.8 |
| telemetry: QGroundControl (laptop) -> drone | packets/s | 3 | 3.0 | 3.0 | 23.9 |
| telemetry: drone -> QGroundControl (laptop) | packets/s | 3 | 331.1 | 331.4 | 331.7 |
| telemetry: drone -> ground control | packets/s | 3 | 24.7 | 24.7 | 46.0 |
| Signed MAVLink frames | per run | 3 | 0.0 | 0.0 | 0.0 |
