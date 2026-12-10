# Ground control can see the swarm (3.1.7)

| | |
|---|---|
| **Author** | Afeef (AliAI11) |
| **Card** | 3.1.7 Fix integration bugs found in the Sprint 3 test run |
| **Files** | `network/gcs_monitor.py` |
| **Evidence** | `docs/sprint3/evidence/gcs-*` |

## The bug

Ground control knew each drone was alive, but not where it was. In the #105 capture
(`evidence/docker-capture.radio-check.md`), the link from the drones to ground control carried only
**HEARTBEAT 89 and TIMESYNC 9** in 30 seconds. Heartbeats give a drone's flight mode and whether it is armed;
nothing gave its position, speed, battery or GPS. (2.2.4 noted the same gap.)

The cause: ArduPilot streams telemetry on a link only when something on that link asks for it.
QGroundControl asks, which is why the laptop got full telemetry. `gcs_monitor.py` only listened.

## The fix

`gcs_monitor.py` now asks every drone's autopilot for four messages, once a second each, using
`MAV_CMD_SET_MESSAGE_INTERVAL`:

| Message | What ground control gets |
|---|---|
| GLOBAL_POSITION_INT | Latitude, longitude, height above home, height above sea level, velocity, heading |
| VFR_HUD | Ground speed, climb rate |
| SYS_STATUS | Battery voltage and % left |
| GPS_RAW_INT | GPS fix type and number of satellites |

- **Where the request goes:** back to the address each autopilot sends from (`drone.sh`:
  `--serial0 udpclient:172.28.0.10:14550`). ArduPilot applies the request to that link only, so the drones'
  own swarm link (serial1) and QGroundControl (serial2) are not affected.
- **Drones that restart or join later:** a drone that restarts forgets the request. Ground control asks
  again whenever a drone's position has not arrived for 3 seconds (at most once every 5 seconds).
- **Where the data goes:** the latest values are added to each drone's entry in `/data/network/gcs.json`:
  `position`, `velocity_ms`, `groundspeed_ms`, `climb_ms`, `battery`, `gps`, `mode`, `telemetry_seen`, a count
  of each message type, and how many requests were sent and accepted. The existing fields (`heartbeats`,
  `first_seen`, `last_seen`, `ip`, `armed`, `custom_mode`) are unchanged, so `status.py`,
  `swarm.sh status` and `swarm.sh check` work as before.
- **New:** `python3 gcs_monitor.py --show` prints what ground control knows about each drone right now.
  The ground control log (`bash network/swarm.sh logs gcs`) prints the same every 5 seconds.

## Results (Nov 5, 2026: 3 drones, ns-3 radio, mission `square`)

**What the drones send ground control, in 30-second captures:**

| Message | Before (#105 capture) | After (`evidence/gcs-telemetry-capture.pcap`) |
|---|---:|---:|
| All packets | 98 | 757 |
| HEARTBEAT | 89 | 89 |
| GLOBAL_POSITION_INT | **0** | 383 |
| VFR_HUD | **0** | 89 |
| SYS_STATUS | **0** | 89 |
| GPS_RAW_INT | **0** | 89 |

Full report: `evidence/gcs-telemetry-capture.radio-check.md`.

**What ground control shows** (excerpt from `evidence/gcs-show.txt`, which covers the ground, takeoff and
the square):

```
On the ground:
drone1 OK STABILIZE | 37.229600, -80.413900, -0.0 m up, 0.0 m/s | battery 100% 12.6 V | GPS RTK fixed, 10 sats
drone2 OK STABILIZE | 37.229600, -80.413750, -0.0 m up, 0.0 m/s | battery 100% 12.6 V | GPS RTK fixed, 10 sats
drone3 OK STABILIZE | 37.229600, -80.413600, -0.0 m up, 0.0 m/s | battery 100% 12.6 V | GPS RTK fixed, 10 sats

Flying the square in formation:
drone1 OK GUIDED armed | 37.230111, -80.412763, 20.0 m up, 10.0 m/s | battery 85% 12.6 V | GPS RTK fixed, 10 sats
drone2 OK FOLLOW armed | 37.230082, -80.412589, 25.0 m up, 9.8 m/s | battery 85% 12.6 V | GPS RTK fixed, 10 sats
drone3 OK FOLLOW armed | 37.230061, -80.412929, 30.0 m up, 9.8 m/s | battery 85% 12.6 V | GPS RTK fixed, 10 sats
```

Ground control now follows each drone through takeoff, the climb to its height (leader 20 m, followers
25 and 30 m), the switch to FOLLOW mode, about 10 m/s around the square, and the battery draining.

**Nothing else broke:** the automatic follow test passed **10 of 10** with the new ground control running
(`evidence/gcs-follow-test-results.txt`, run `swarm-test-20261105_232842`). Before the real run, the change
was also checked against a simulated autopilot that forgets requests when it restarts: ground control asked
again within 5 seconds.

## Notes

- "GPS RTK fixed" is the fix type ArduPilot's simulator reports.
- Drones 2 and 3 send their position about 5 times a second on this link, while drone 1 sends it once a
  second as requested (about 300 vs. 156 packets in 30 s). Something in the follower setup raises their rate.
  It is harmless; worth a look later.
- These requests are unsigned MAVLink, like everything else in the testbed (#105). That is fine in
  simulation, and it is one more message an attacker could imitate.
- `gcs.json` now holds the data that 2.1.10 (telemetry to the database) needs.

## How to repeat it

```bash
RADIO=ns3 bash network/swarm.sh up 3
docker exec boeing3-gcs-1 python3 /opt/network/gcs_monitor.py --show    # after about 60 s: position, battery, GPS
bash network/swarm.sh start
docker exec boeing3-gcs-1 python3 /opt/network/gcs_monitor.py --show    # in the air: height, speed, mode
bash network/swarm.sh capture 30
docker cp network/radio_check.py boeing3-gcs-1:/tmp/radio_check.py
docker exec boeing3-gcs-1 python3 /tmp/radio_check.py                    # "telemetry: drone -> ground control" row
bash network/swarm.sh land
```
