# Radio encryption check: capture-20261105_232755.pcap

Capture: `/data/network/capture-20261105_232755.pcap`  
Packets in the file: 12325 (link type 1 Ethernet)  
UDP packets: 12325  

| Link | Packets | Plain MAVLink (valid checksum) | Signed MAVLink 2 frames | Not MAVLink | Drones (sysid) |
|---|---:|---:|---:|---:|---|
| telemetry: drone -> QGroundControl (laptop) | 9913 | 9913 (100%) | 0 of 9913 | 0 | 1, 2, 3 |
| radio: drone -> air (into ns-3) | 530 | 530 (100%) | 0 of 530 | 0 | 1, 2, 3 |
| radio: air -> drone (out of ns-3) | 1035 | 1035 (100%) | 0 of 1035 | 0 | 1, 2, 3 |
| telemetry: drone -> ground control | 757 | 757 (100%) | 0 of 757 | 0 | 1, 2, 3 |
| telemetry: QGroundControl (laptop) -> drone | 90 | 90 (100%) | 0 of 90 | 0 | 255 |

## telemetry: drone -> QGroundControl (laptop)

- 3353 packets 172.28.0.12 -> 192.168.65.254:14550
- 3352 packets 172.28.0.13 -> 192.168.65.254:14550
- 3208 packets 172.28.0.11 -> 192.168.65.254:14550
- Message types: AHRS2 891, ATTITUDE 891, VFR_HUD 891, SIMSTATE 891, ESC_TELEMETRY_1_TO_4 891, GLOBAL_POSITION_INT 561, AHRS 267, SYSTEM_TIME 267
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.230501, lon -80.413032, height 20.0 m, speed N/E -0.1/10.1 m/s
- Readable: sysid 2 GPS_RAW_INT: lat 37.230367, lon -80.412915, satellites 10
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.230367, lon -80.412886, height 25.0 m, speed N/E -0.2/10.3 m/s
- Readable: sysid 1 HEARTBEAT: type 2, autopilot 3, base_mode 217, custom_mode 4

## radio: drone -> air (into ns-3)

- 177 packets 172.28.0.11 -> 172.28.0.100:15000
- 177 packets 172.28.0.12 -> 172.28.0.100:15000
- 176 packets 172.28.0.13 -> 172.28.0.100:15000
- Message types: GLOBAL_POSITION_INT 445, HEARTBEAT 85
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.230501, lon -80.413033, height 20.0 m, speed N/E -0.1/10.1 m/s
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.230367, lon -80.412898, height 25.0 m, speed N/E -0.2/10.3 m/s
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.230367, lon -80.413214, height 30.0 m, speed N/E -0.1/10.3 m/s
- Readable: sysid 2 HEARTBEAT: type 18, autopilot 8, base_mode 0, custom_mode 0

## radio: air -> drone (out of ns-3)

- 346 packets 172.28.0.100 -> 172.28.0.12:15000
- 346 packets 172.28.0.100 -> 172.28.0.13:15000
- 343 packets 172.28.0.100 -> 172.28.0.11:15000
- Message types: GLOBAL_POSITION_INT 876, HEARTBEAT 159
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.230501, lon -80.413033, height 20.0 m, speed N/E -0.1/10.1 m/s
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.230367, lon -80.412898, height 25.0 m, speed N/E -0.2/10.3 m/s
- Readable: sysid 3 GLOBAL_POSITION_INT: lat 37.230367, lon -80.413214, height 30.0 m, speed N/E -0.1/10.3 m/s
- Readable: sysid 2 HEARTBEAT: type 18, autopilot 8, base_mode 0, custom_mode 0

## telemetry: drone -> ground control

- 303 packets 172.28.0.12 -> 172.28.0.10:14550
- 298 packets 172.28.0.13 -> 172.28.0.10:14550
- 156 packets 172.28.0.11 -> 172.28.0.10:14550
- Message types: GLOBAL_POSITION_INT 383, HEARTBEAT 89, VFR_HUD 89, SYS_STATUS 89, GPS_RAW_INT 89, TIMESYNC 9, PARAM_VALUE 9
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.230501, lon -80.413033, height 20.0 m, speed N/E -0.1/10.1 m/s
- Readable: sysid 1 HEARTBEAT: type 2, autopilot 3, base_mode 217, custom_mode 4
- Readable: sysid 1 GPS_RAW_INT: lat 37.230501, lon -80.413027, satellites 10
- Readable: sysid 2 HEARTBEAT: type 2, autopilot 3, base_mode 217, custom_mode 23

## telemetry: QGroundControl (laptop) -> drone

- 30 packets 192.168.65.254 -> 172.28.0.11:51454
- 30 packets 192.168.65.254 -> 172.28.0.13:44569
- 30 packets 192.168.65.254 -> 172.28.0.12:41019
- Message types: HEARTBEAT 90
- Readable: sysid 255 HEARTBEAT: type 6, autopilot 8, base_mode 192, custom_mode 0

## Verdict

- **Encrypted: NO.** 12325 of 12325 packets (100%) decode as plain MAVLink with valid checksums.
- **Signed: NO.** 0 of 12325 MAVLink frames carry a signature.
- Anyone who can see this network can read every drone's position and state in the clear.
- Without signatures a receiver cannot check who sent a MAVLink message, so a forged or replayed message looks the same as a real one.

Devices seen: 192.168.65.254 (10003), 172.28.0.12 (4209), 172.28.0.13 (4202), 172.28.0.11 (3914), 172.28.0.100 (1565), 172.28.0.10 (757)
