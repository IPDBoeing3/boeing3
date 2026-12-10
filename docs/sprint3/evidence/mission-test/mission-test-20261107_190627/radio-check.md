# Radio encryption check: capture-20261107_190732.pcap

Capture: `/data/network/capture-20261107_190732.pcap`  
Packets in the file: 24583 (link type 1 Ethernet)  
UDP packets: 24583  

| Link | Packets | Plain MAVLink (valid checksum) | Signed MAVLink 2 frames | Not MAVLink | Drones (sysid) |
|---|---:|---:|---:|---:|---|
| telemetry: drone -> QGroundControl (laptop) | 19881 | 19881 (100%) | 0 of 19881 | 0 | 1, 2, 3 |
| radio: drone -> air (into ns-3) | 1067 | 1067 (100%) | 0 of 1067 | 0 | 1, 2, 3 |
| radio: air -> drone (out of ns-3) | 1977 | 1977 (100%) | 0 of 1977 | 0 | 1, 2, 3 |
| telemetry: drone -> ground control | 1481 | 1481 (100%) | 0 of 1481 | 0 | 1, 2, 3 |
| telemetry: QGroundControl (laptop) -> drone | 177 | 177 (100%) | 0 of 177 | 0 | 255 |

## telemetry: drone -> QGroundControl (laptop)

- 6722 packets 172.28.0.13 -> 192.168.65.254:14550
- 6718 packets 172.28.0.12 -> 192.168.65.254:14550
- 6441 packets 172.28.0.11 -> 192.168.65.254:14550
- Message types: AHRS2 1785, ATTITUDE 1785, VFR_HUD 1785, SIMSTATE 1785, ESC_TELEMETRY_1_TO_4 1785, GLOBAL_POSITION_INT 1101, AHRS 537, SYSTEM_TIME 537
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.229575, lon -80.413687, height 30.0 m, speed N/E -2.2/-5.9 m/s
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229462, lon -80.413731, height 25.0 m, speed N/E 0.0/0.0 m/s
- Readable: sysid 3 GPS_RAW_INT: lat 37.229575, lon -80.413687, satellites 10

## radio: drone -> air (into ns-3)

- 356 packets 172.28.0.11 -> 172.28.0.100:15000
- 356 packets 172.28.0.12 -> 172.28.0.100:15000
- 355 packets 172.28.0.13 -> 172.28.0.100:15000
- Message types: GLOBAL_POSITION_INT 893, HEARTBEAT 174
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229462, lon -80.413731, height 25.0 m, speed N/E 0.0/0.0 m/s
- Readable: sysid 1 HEARTBEAT: type 18, autopilot 8, base_mode 0, custom_mode 0
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.229573, lon -80.413695, height 30.0 m, speed N/E -2.3/-6.2 m/s

## radio: air -> drone (out of ns-3)

- 663 packets 172.28.0.100 -> 172.28.0.12:15000
- 658 packets 172.28.0.100 -> 172.28.0.11:15000
- 656 packets 172.28.0.100 -> 172.28.0.13:15000
- Message types: GLOBAL_POSITION_INT 1694, HEARTBEAT 283
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229462, lon -80.413731, height 25.0 m, speed N/E 0.0/0.0 m/s
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.229573, lon -80.413695, height 30.0 m, speed N/E -2.3/-6.2 m/s
- Readable: sysid 2 HEARTBEAT: type 18, autopilot 8, base_mode 0, custom_mode 0

## telemetry: drone -> ground control

- 588 packets 172.28.0.13 -> 172.28.0.10:14550
- 584 packets 172.28.0.12 -> 172.28.0.10:14550
- 309 packets 172.28.0.11 -> 172.28.0.10:14550
- Message types: GLOBAL_POSITION_INT 742, VFR_HUD 178, SYS_STATUS 178, GPS_RAW_INT 178, HEARTBEAT 178, TIMESYNC 18, PARAM_VALUE 9
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 1 GPS_RAW_INT: lat 37.229600, lon -80.413900, satellites 10
- Readable: sysid 1 HEARTBEAT: type 2, autopilot 3, base_mode 217, custom_mode 4
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229463, lon -80.413731, height 25.0 m, speed N/E 0.0/0.0 m/s

## telemetry: QGroundControl (laptop) -> drone

- 59 packets 192.168.65.254 -> 172.28.0.13:35196
- 59 packets 192.168.65.254 -> 172.28.0.12:51558
- 59 packets 192.168.65.254 -> 172.28.0.11:60900
- Message types: HEARTBEAT 177
- Readable: sysid 255 HEARTBEAT: type 6, autopilot 8, base_mode 192, custom_mode 0

## Verdict

- **Encrypted: NO.** 24583 of 24583 packets (100%) decode as plain MAVLink with valid checksums.
- **Signed: NO.** 0 of 24583 MAVLink frames carry a signature.
- Anyone who can see this network can read every drone's position and state in the clear.
- Without signatures a receiver cannot check who sent a MAVLink message, so a forged or replayed message looks the same as a real one.

Devices seen: 192.168.65.254 (20058), 172.28.0.13 (8380), 172.28.0.12 (8380), 172.28.0.11 (7823), 172.28.0.100 (3044), 172.28.0.10 (1481)
