# Radio encryption check: docker-capture.pcap

Capture: `/w/docs/sprint3/evidence/docker-capture.pcap`  
Packets in the file: 12952 (link type 1 Ethernet)  
UDP packets: 12952  

| Link | Packets | Plain MAVLink (valid checksum) | Signed MAVLink 2 frames | Not MAVLink | Drones (sysid) |
|---|---:|---:|---:|---:|---|
| telemetry: drone -> QGroundControl (laptop) | 9888 | 9888 (100%) | 0 of 9888 | 0 | 1, 2, 3 |
| telemetry: QGroundControl (laptop) -> drone | 1599 | 1599 (100%) | 0 of 1599 | 0 | 255 |
| radio: drone -> air (into ns-3) | 532 | 532 (100%) | 0 of 532 | 0 | 1, 2, 3 |
| radio: air -> drone (out of ns-3) | 835 | 835 (100%) | 0 of 835 | 0 | 1, 2, 3 |
| telemetry: drone -> ground control | 98 | 98 (100%) | 0 of 98 | 0 | 1, 2, 3 |

## telemetry: drone -> QGroundControl (laptop)

- 3356 packets 172.28.0.12 -> 192.168.65.254:14550
- 3308 packets 172.28.0.13 -> 192.168.65.254:14550
- 3224 packets 172.28.0.11 -> 192.168.65.254:14550
- Message types: AHRS2 890, ATTITUDE 890, VFR_HUD 890, SIMSTATE 890, ESC_TELEMETRY_1_TO_4 890, GLOBAL_POSITION_INT 476, VIBRATION 268, BATTERY_STATUS 268
- Readable: sysid 2 GPS_RAW_INT: lat 37.229548, lon -80.413742, satellites 10
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 1 HEARTBEAT: type 2, autopilot 3, base_mode 217, custom_mode 4
- Readable: sysid 1 GPS_RAW_INT: lat 37.229600, lon -80.413901, satellites 10

## telemetry: QGroundControl (laptop) -> drone

- 533 packets 192.168.65.254 -> 172.28.0.13:33874
- 533 packets 192.168.65.254 -> 172.28.0.11:54389
- 533 packets 192.168.65.254 -> 172.28.0.12:48165
- Message types: TERRAIN_DATA 1509, HEARTBEAT 90
- Readable: sysid 255 HEARTBEAT: type 6, autopilot 8, base_mode 192, custom_mode 0

## radio: drone -> air (into ns-3)

- 178 packets 172.28.0.11 -> 172.28.0.100:15000
- 177 packets 172.28.0.13 -> 172.28.0.100:15000
- 177 packets 172.28.0.12 -> 172.28.0.100:15000
- Message types: GLOBAL_POSITION_INT 446, HEARTBEAT 86
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 1 HEARTBEAT: type 18, autopilot 8, base_mode 0, custom_mode 0
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413601, height 30.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229530, lon -80.413740, height 24.9 m, speed N/E -5.7/0.7 m/s

## radio: air -> drone (out of ns-3)

- 289 packets 172.28.0.100 -> 172.28.0.13:15000
- 284 packets 172.28.0.100 -> 172.28.0.11:15000
- 262 packets 172.28.0.100 -> 172.28.0.12:15000
- Message types: GLOBAL_POSITION_INT 678, HEARTBEAT 157
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 1 HEARTBEAT: type 18, autopilot 8, base_mode 0, custom_mode 0
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413601, height 30.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229530, lon -80.413740, height 24.9 m, speed N/E -5.7/0.7 m/s

## telemetry: drone -> ground control

- 33 packets 172.28.0.11 -> 172.28.0.10:14550
- 33 packets 172.28.0.12 -> 172.28.0.10:14550
- 32 packets 172.28.0.13 -> 172.28.0.10:14550
- Message types: HEARTBEAT 89, TIMESYNC 9
- Readable: sysid 1 HEARTBEAT: type 2, autopilot 3, base_mode 217, custom_mode 4
- Readable: sysid 2 HEARTBEAT: type 2, autopilot 3, base_mode 217, custom_mode 23
- Readable: sysid 3 HEARTBEAT: type 2, autopilot 3, base_mode 217, custom_mode 23

## Verdict

- **Encrypted: NO.** 12952 of 12952 packets (100%) decode as plain MAVLink with valid checksums.
- **Signed: NO.** 0 of 12952 MAVLink frames carry a signature.
- Anyone who can see this network can read every drone's position and state in the clear.
- Without signatures a receiver cannot check who sent a MAVLink message, so a forged or replayed message looks the same as a real one.

Devices seen: 192.168.65.254 (11487), 172.28.0.12 (4361), 172.28.0.13 (4339), 172.28.0.11 (4252), 172.28.0.100 (1367), 172.28.0.10 (98)
