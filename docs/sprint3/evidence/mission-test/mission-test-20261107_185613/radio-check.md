# Radio encryption check: capture-20261107_185719.pcap

Capture: `/data/network/capture-20261107_185719.pcap`  
Packets in the file: 27195 (link type 1 Ethernet)  
UDP packets: 27195  

| Link | Packets | Plain MAVLink (valid checksum) | Signed MAVLink 2 frames | Not MAVLink | Drones (sysid) |
|---|---:|---:|---:|---:|---|
| telemetry: drone -> QGroundControl (laptop) | 19904 | 19904 (100%) | 0 of 19904 | 0 | 1, 2, 3 |
| radio: drone -> air (into ns-3) | 1063 | 1063 (100%) | 0 of 1063 | 0 | 1, 2, 3 |
| radio: air -> drone (out of ns-3) | 2031 | 2031 (100%) | 0 of 2031 | 0 | 1, 2, 3 |
| telemetry: drone -> ground control | 2760 | 2760 (100%) | 0 of 2760 | 0 | 1, 2, 3, 255 |
| telemetry: QGroundControl (laptop) -> drone | 1437 | 1437 (100%) | 0 of 1437 | 0 | 255 |

## telemetry: drone -> QGroundControl (laptop)

- 6732 packets 172.28.0.13 -> 192.168.65.254:14550
- 6732 packets 172.28.0.12 -> 192.168.65.254:14550
- 6440 packets 172.28.0.11 -> 192.168.65.254:14550
- Message types: AHRS2 1782, ATTITUDE 1782, VFR_HUD 1782, SIMSTATE 1782, ESC_TELEMETRY_1_TO_4 1782, GLOBAL_POSITION_INT 1120, AHRS 537, SYSTEM_TIME 537
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.229559, lon -80.413743, height 30.0 m, speed N/E -2.7/-7.5 m/s
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229463, lon -80.413731, height 25.0 m, speed N/E 0.0/0.0 m/s
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 3 HEARTBEAT: type 2, autopilot 3, base_mode 217, custom_mode 23

## radio: drone -> air (into ns-3)

- 355 packets 172.28.0.11 -> 172.28.0.100:15000
- 354 packets 172.28.0.12 -> 172.28.0.100:15000
- 354 packets 172.28.0.13 -> 172.28.0.100:15000
- Message types: GLOBAL_POSITION_INT 891, HEARTBEAT 172
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229463, lon -80.413731, height 25.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.229557, lon -80.413748, height 30.0 m, speed N/E -2.8/-7.6 m/s
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 1 HEARTBEAT: type 18, autopilot 8, base_mode 0, custom_mode 0

## radio: air -> drone (out of ns-3)

- 679 packets 172.28.0.100 -> 172.28.0.12:15000
- 678 packets 172.28.0.100 -> 172.28.0.13:15000
- 674 packets 172.28.0.100 -> 172.28.0.11:15000
- Message types: GLOBAL_POSITION_INT 1727, HEARTBEAT 304
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229463, lon -80.413731, height 25.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.229557, lon -80.413748, height 30.0 m, speed N/E -2.8/-7.6 m/s
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 1 HEARTBEAT: type 18, autopilot 8, base_mode 0, custom_mode 0

## telemetry: drone -> ground control

- 1019 packets 172.28.0.13 -> 172.28.0.10:14550
- 1017 packets 172.28.0.12 -> 172.28.0.10:14550
- 724 packets 172.28.0.11 -> 172.28.0.10:14550
- Message types: TERRAIN_DATA 1260, GLOBAL_POSITION_INT 761, VFR_HUD 178, SYS_STATUS 178, GPS_RAW_INT 178, HEARTBEAT 178, TIMESYNC 18, PARAM_VALUE 9
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.229558, lon -80.413744, height 30.0 m, speed N/E -2.8/-7.5 m/s
- Readable: sysid 3 GPS_RAW_INT: lat 37.229561, lon -80.413734, satellites 10
- Readable: sysid 3 HEARTBEAT: type 2, autopilot 3, base_mode 217, custom_mode 23

## telemetry: QGroundControl (laptop) -> drone

- 479 packets 192.168.65.254 -> 172.28.0.11:42728
- 479 packets 192.168.65.254 -> 172.28.0.12:44967
- 479 packets 192.168.65.254 -> 172.28.0.13:41155
- Message types: TERRAIN_DATA 1260, HEARTBEAT 177
- Readable: sysid 255 HEARTBEAT: type 6, autopilot 8, base_mode 192, custom_mode 0

## Verdict

- **Encrypted: NO.** 27195 of 27195 packets (100%) decode as plain MAVLink with valid checksums.
- **Signed: NO.** 0 of 27195 MAVLink frames carry a signature.
- Anyone who can see this network can read every drone's position and state in the clear.
- Without signatures a receiver cannot check who sent a MAVLink message, so a forged or replayed message looks the same as a real one.

Devices seen: 192.168.65.254 (21341), 172.28.0.13 (9262), 172.28.0.12 (9261), 172.28.0.11 (8672), 172.28.0.100 (3094), 172.28.0.10 (2760)
