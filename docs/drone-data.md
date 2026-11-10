# Drone data we will save (task 2.2.4)

| | |
|---|---|
| **Backlog task** | 2.2.4 List which drone data we will save later (position, speed, battery), issue #34 |
| **Author** | Afeef (AliAI11) |
| **Feeds** | 2.1.4 PostgreSQL + Flask (database design), 2.1.10 telemetry to the database, 3.1.2 ground control display |
| **Checked against** | ArduCopter 4.7.0 SITL and pymavlink 2.4.42 in the `boeing3-base` image |

## 1. Why this list exists

In Sprint 4 every run gets saved to PostgreSQL (2.1.4, 2.1.10). Before anyone designs tables, the
team needs to agree on **what** we save, **where it comes from**, and **how often**. This page is that
agreement. It does not pick table names or write SQL; that is part of 2.1.4.

Our testbed measures three views of each drone and how far apart they drift during a disruption:

| View | Question it answers | Where it comes from |
|---|---|---|
| Ground truth | Where is the drone really? | The simulator itself (`SIMSTATE`), SITL only |
| Vehicle belief | Where does the drone *think* it is? | The autopilot's own estimate (`GLOBAL_POSITION_INT`, EKF health) |
| Operator display | What does ground control *see*? | The same messages, but as received at ground control, after the network |

That is why some rows below are saved twice: once as sent by the drone and once as received by
ground control. The gap between the two is the effect of the network.

## 2. What we save from each drone

All messages are MAVLink 2 from the drone's autopilot (component 1). "Rate" is what we ask for;
1 Hz is enough for the MVP and keeps every run small.

### Must have for the MVP

| Data | MAVLink message (ID) | Fields to keep | Units as sent | Rate |
|---|---|---|---|---|
| Alive, armed, flight mode | `HEARTBEAT` (0) | `base_mode` (armed flag), `custom_mode` (flight mode number), `system_status` | flags / enum | 1 Hz, always sent |
| **Position** (belief) | `GLOBAL_POSITION_INT` (33) | `lat`, `lon`, `alt`, `relative_alt`, `hdg`, `time_boot_ms` | lat/lon in degrees x 10^7, alt in mm, heading in centidegrees, time in ms since boot | 1 Hz |
| **Speed** | `GLOBAL_POSITION_INT` (33) | `vx`, `vy`, `vz` (north, east, down) | cm/s | 1 Hz |
| Speed (as shown to a pilot) | `VFR_HUD` (74) | `groundspeed`, `climb`, `heading`, `throttle`, `alt` | m/s, m/s, degrees, %, m | 1 Hz |
| **Battery** | `SYS_STATUS` (1) | `voltage_battery`, `current_battery`, `battery_remaining` | mV, cA (10 mA), % | 1 Hz |
| Link quality seen by the drone | `SYS_STATUS` (1) | `drop_rate_comm`, `errors_comm` | c% (0.01 %), count | 1 Hz |
| GPS quality | `GPS_RAW_INT` (24) | `fix_type`, `satellites_visible`, `eph` | enum, count, HDOP x 100 | 1 Hz |
| Mission progress | `MISSION_CURRENT` (42) | `seq` | waypoint number | 1 Hz |
| Waypoint reached | `MISSION_ITEM_REACHED` (46) | `seq` | waypoint number | when it happens |
| Command accepted or refused | `COMMAND_ACK` (77) | `command`, `result` | enum | when it happens |
| Autopilot warnings (failsafes, arming errors) | `STATUSTEXT` (253) | `severity`, `text` | enum, text | when it happens |

### Nice to have (ground truth and vehicle health)

| Data | MAVLink message (ID) | Fields to keep | Units as sent | Rate |
|---|---|---|---|---|
| **Ground truth position** (simulator) | `SIMSTATE` (164, ArduPilot dialect) | `lat`, `lng`, `roll`, `pitch`, `yaw` | degrees x 10^7, rad | 1 Hz |
| Attitude | `ATTITUDE` (30) | `roll`, `pitch`, `yaw` | rad | 1 Hz |
| How far to the next waypoint | `NAV_CONTROLLER_OUTPUT` (62) | `wp_dist`, `xtrack_error` | m, m | 1 Hz |
| Battery detail | `BATTERY_STATUS` (147) | `current_consumed`, `energy_consumed`, `battery_remaining` | mAh, hJ, % | 1 Hz |
| Position estimate health | `EKF_STATUS_REPORT` (193, ArduPilot dialect) | `flags`, `velocity_variance`, `pos_horiz_variance` | flags, ratio | 1 Hz |

Units matter: the database should store **converted** values (degrees, metres, m/s, volts, amps)
in clearly named columns such as `lat_deg`, `alt_m`, `speed_mps`, `battery_v`, and keep the raw
message only if we decide to (see section 6).

## 3. What we save about the network

| Data | Where it comes from | Why |
|---|---|---|
| Messages each drone heard from each other drone, and when it last heard them | `network/swarm_link.py` status (`/data/network/droneN.json`) | Who hears whom (5.1.2, 2.2.3) |
| Heartbeats ground control heard from each drone, from which IP, and when | `network/gcs_monitor.py` status (`/data/network/gcs.json`) | Is each drone reporting (4.1.4, 4.1.7) |
| Lost messages per link | Gaps in the MAVLink sequence number (`seq`) of each sender, counted at the receiver | Packet loss we can measure without touching the drones |
| Delay per link | Send time vs receive time of the same message (needs a message ID; UAVLnQ review F6) | Sprint 4 disruption tests (2.1.2, 2.1.7) |
| Packet capture file name for the run | `network/capture.sh` (`/data/network/capture-*.pcap`) | Link the run to its Wireshark evidence (2.1.3) |
| Disruption settings in force | The `tc netem` command that was applied, and to which drone | Repeatable red-team runs |

## 4. What we save about each run

| Data | Example | Why |
|---|---|---|
| Run ID | `2026-11-12T14:03:22Z-baseline-01` | Every other row points at it |
| Start and end time (UTC) | | |
| Scenario | `baseline`, `loss-30pct-drone3` | Compare runs |
| Number of drones and their system IDs, IPs, start positions | 3; 1/2/3; 172.28.0.11-.13 | Matches the 4.1.6 table |
| Software versions | git commit of our repo, ArduPilot tag and commit (`/opt/ardupilot/.boeing3-ardupilot-tag` and `-commit`), image tag | Rerun the same thing later |
| Result | completed, aborted, which waypoints were reached | Mission effect score |

## 5. Every saved row carries

- `run_id`
- `sysid`: which drone the data is about (1, 2, 3, ...)
- `recorded_by`: which node wrote it down (`gcs`, `drone1`, ...). This is what lets us compare
  "what the drone sent" with "what ground control received".
- `received_at`: wall-clock time at the node that recorded it, UTC
- `time_boot_ms`: the drone's own clock from the message, when the message has one

## 6. Things the team needs to decide (for 2.1.4)

1. **Who asks for the data.** By default ArduCopter SITL sends almost nothing on a link until a
   ground station asks for it (see section 7). Whoever writes the logger for 2.1.10 must request each
   message with `MAV_CMD_SET_MESSAGE_INTERVAL`, the same way `network/swarm_link.py` already does for
   `GLOBAL_POSITION_INT`.
2. **One wide row per drone per second, or one row per message.** A wide row is simpler for the
   display (3.1.2); one row per message is closer to what arrives. Either is small: 3 drones at
   1 Hz for a 10-minute mission is about 1,800 wide rows per run.
3. **Keep the raw MAVLink bytes or not.** Keeping them (a `bytea` column) lets us re-decode later;
   the `.pcap` from `capture.sh` already holds every packet, so this may not be needed.
4. **Where the logger runs.** In the ground control container (sees the "operator display" view)
   and in each drone container (sees the "vehicle belief" view), or only at ground control.

## 7. How this list was checked

The message names, field names and units above were read from pymavlink 2.4.42 (the version pinned in
`requirements.txt`). Which messages ArduCopter 4.7.0 SITL actually sends was checked on a running
drone in the `boeing3-base` image:

- **Without asking**, a new link gets only `HEARTBEAT` (1 per second) plus one-off `SYS_STATUS`,
  `GPS_GLOBAL_ORIGIN` and `HOME_POSITION`. The ground control link in our swarm today carries
  heartbeats only (seen in the packet capture), so position, speed and battery are **not** reaching
  ground control yet.
- **After asking** with `MAV_CMD_SET_MESSAGE_INTERVAL` at 1 Hz, every message in section 2 arrived
  about once a second: `HEARTBEAT`, `SYS_STATUS`, `GPS_RAW_INT`, `ATTITUDE`, `GLOBAL_POSITION_INT`,
  `MISSION_CURRENT`, `NAV_CONTROLLER_OUTPUT`, `VFR_HUD`, `BATTERY_STATUS`, `EKF_STATUS_REPORT`,
  `SIMSTATE`, `SYSTEM_TIME`, `HOME_POSITION`. (`MISSION_ITEM_REACHED`, `COMMAND_ACK` and `STATUSTEXT`
  are sent only when something happens.)
- Sample values from drone 1 sitting on the ground at its start point:

  | Message | Values |
  |---|---|
  | `GLOBAL_POSITION_INT` | lat 372295999, lon -804138999 (37.2295999, -80.4138999), alt 634070 mm, vx -1, vy 1, vz 0 cm/s |
  | `SIMSTATE` (truth) | lat 372296000, lng -804139000 |
  | `VFR_HUD` | groundspeed 0.02 m/s, heading 359, alt 634.07 m |
  | `SYS_STATUS` | voltage_battery 12600 mV, current_battery 0, battery_remaining 100 % |
  | `GPS_RAW_INT` | fix_type 6, satellites_visible 10, eph 121 |

  Even standing still, the drone's belief and the simulator's truth differ in the last digit,
  which is the kind of gap section 1 describes.
