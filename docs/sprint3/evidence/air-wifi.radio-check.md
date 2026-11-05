# Radio encryption check: air-wifi.pcap

Capture: `/w/docs/sprint3/evidence/air-wifi.pcap`  
Packets in the file: 3597 (link type 127 802.11 + radiotap); 1 cut-off packet at the end skipped  
UDP packets: 3597  

| Link | Packets | Plain MAVLink (valid checksum) | Signed MAVLink 2 frames | Not MAVLink | Drones (sysid) |
|---|---:|---:|---:|---:|---|
| ns-3 Wi-Fi: inside the simulation (802.11a) | 3597 | 3597 (100%) | 0 of 3597 | 0 | 1, 2, 3 |

## ns-3 Wi-Fi: inside the simulation (802.11a)

- 1340 packets 10.1.1.1 -> 10.1.1.255:20000
- 1304 packets 10.1.1.2 -> 10.1.1.255:20000
- 953 packets 10.1.1.3 -> 10.1.1.255:20000
- Message types: GLOBAL_POSITION_INT 2977, HEARTBEAT 620
- Readable: sysid 1 HEARTBEAT: type 18, autopilot 8, base_mode 0, custom_mode 0
- Readable: sysid 1 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413900, height 0.0 m, speed N/E 0.0/0.0 m/s
- Readable: sysid 2 GLOBAL_POSITION_INT: lat 37.229600, lon -80.413750, height 0.0 m, speed N/E 0.0/0.0 m/s
- Readable: sysid 2 HEARTBEAT: type 18, autopilot 8, base_mode 0, custom_mode 0

## Verdict

- **Wi-Fi encryption: NONE.** 0 of 3597 802.11 data frames have the Protected bit set (plus 0 management/control frames such as beacons and ACKs).
- **Encrypted: NO.** 3597 of 3597 packets (100%) decode as plain MAVLink with valid checksums.
- **Signed: NO.** 0 of 3597 MAVLink frames carry a signature.
- Anyone who can see this network can read every drone's position and state in the clear.
- Without signatures a receiver cannot check who sent a MAVLink message, so a forged or replayed message looks the same as a real one.

Devices seen: 10.1.1.255 (3597), 10.1.1.1 (1340), 10.1.1.2 (1304), 10.1.1.3 (953)
