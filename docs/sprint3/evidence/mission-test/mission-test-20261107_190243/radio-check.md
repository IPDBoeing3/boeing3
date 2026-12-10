# Radio encryption check: capture-20261107_190349.pcap

Capture: `/data/network/capture-20261107_190349.pcap`  
Packets in the file: 24392 (link type 1 Ethernet)  
UDP packets: 24392  

| Link | Packets | Plain MAVLink (valid checksum) | Signed MAVLink 2 frames | Not MAVLink | Drones (sysid) |
|---|---:|---:|---:|---:|---|
| telemetry: drone -> QGroundControl (laptop) | 19864 | 19864 (100%) | 0 of 19864 | 0 | 1, 2, 3 |
| radio: drone -> air (into ns-3) | 1062 | 1062 (100%) | 0 of 1062 | 0 | 1, 2, 3 |
| radio: air -> drone (out of ns-3) | 1805 | 1805 (100%) | 0 of 1805 | 0 | 1, 2, 3 |
| telemetry: drone -> ground control | 1484 | 1484 (100%) | 0 of 1484 | 0 | 1, 2, 3 |
| telemetry: QGroundControl (laptop) -> drone | 177 | 177 (100%) | 0 of 177 | 0 | 255 |

## telemetry: drone -> QGroundControl (laptop)

- 6722 packets 172.28.0.13 -> 192.168.65.254:14550
- 6718 packets 172.28.0.12 -> 192.168.65.254:14550
- 6424 packets 172.28.0.11 -> 192.168.65.254:14550
- Message types: AHRS2 1782, ATTITUDE 1782, VFR_HUD 1782, SIMSTATE 1782, ESC_TELEMETRY_1_TO_4 1782, GLOBAL_POSITION_INT 1108, AHRS 536, SYSTEM_TIME 536
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.229553, lon -80.413763, height 30.0 m, speed N/E -2.9/-7.9 m/s
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229463, lon -80.413731, height 25.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 3 GPS_RAW_INT: lat 37.229552, lon -80.413764, satellites 10

## radio: drone -> air (into ns-3)

- 354 packets 172.28.0.12 -> 172.28.0.100:15000
- 354 packets 172.28.0.13 -> 172.28.0.100:15000
- 354 packets 172.28.0.11 -> 172.28.0.100:15000
- Message types: GLOBAL_POSITION_INT 889, HEARTBEAT 173
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229463, lon -80.413731, height 25.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.229555, lon -80.413757, height 30.0 m, speed N/E -2.9/-7.8 m/s
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 2 HEARTBEAT: type 18, autopilot 8, base_mode 0, custom_mode 0

## radio: air -> drone (out of ns-3)

- 618 packets 172.28.0.100 -> 172.28.0.12:15000
- 616 packets 172.28.0.100 -> 172.28.0.13:15000
- 571 packets 172.28.0.100 -> 172.28.0.11:15000
- Message types: GLOBAL_POSITION_INT 1494, HEARTBEAT 311
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229463, lon -80.413731, height 25.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.229555, lon -80.413757, height 30.0 m, speed N/E -2.9/-7.8 m/s
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 2 HEARTBEAT: type 18, autopilot 8, base_mode 0, custom_mode 0

## telemetry: drone -> ground control

- 591 packets 172.28.0.13 -> 172.28.0.10:14550
- 589 packets 172.28.0.12 -> 172.28.0.10:14550
- 304 packets 172.28.0.11 -> 172.28.0.10:14550
- Message types: GLOBAL_POSITION_INT 749, VFR_HUD 177, SYS_STATUS 177, GPS_RAW_INT 177, HEARTBEAT 177, TIMESYNC 18, PARAM_VALUE 9
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 20.0 m, speed N/E -0.0/0.0 m/s
- Readable: sysid 1 GPS_RAW_INT: lat 37.229600, lon -80.413900, satellites 10
- Readable: sysid 1 HEARTBEAT: type 2, autopilot 3, base_mode 217, custom_mode 4
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229463, lon -80.413731, height 25.0 m, speed N/E 0.0/0.0 m/s

## telemetry: QGroundControl (laptop) -> drone

- 59 packets 192.168.65.254 -> 172.28.0.11:52606
- 59 packets 192.168.65.254 -> 172.28.0.13:59308
- 59 packets 192.168.65.254 -> 172.28.0.12:59845
- Message types: HEARTBEAT 177
- Readable: sysid 255 HEARTBEAT: type 6, autopilot 8, base_mode 192, custom_mode 0

## Verdict

- **Encrypted: NO.** 24392 of 24392 packets (100%) decode as plain MAVLink with valid checksums.
- **Signed: NO.** 0 of 24392 MAVLink frames carry a signature.
- Anyone who can see this network can read every drone's position and state in the clear.
- Without signatures a receiver cannot check who sent a MAVLink message, so a forged or replayed message looks the same as a real one.

Devices seen: 192.168.65.254 (20041), 172.28.0.13 (8342), 172.28.0.12 (8338), 172.28.0.11 (7712), 172.28.0.100 (2867), 172.28.0.10 (1484)
