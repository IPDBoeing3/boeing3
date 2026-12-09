# Is the swarm's radio encrypted? (#105)

| | |
|---|---|
| **Author** | Afeef (AliAI11) |
| **Issue** | #105 Connect initial Wireshark: evaluate the ns-3 configuration to see whether traffic is encrypted |
| **Files** | `network/radio_check.py` (checks a capture), `uavlnq/scratch/swarm-air/main.cc` (new `--pcap` option), `network/swarm.sh` (`AIR_PCAP=1`) |
| **Evidence** | `docs/sprint3/evidence/` |

## Short answer

**No.** Nothing in the testbed is encrypted or signed: not the simulated Wi-Fi inside ns-3, not the
drone-to-drone MAVLink messages, and not the telemetry to ground control or QGroundControl. In our captures,
**16,549 of 16,549 packets** were plain MAVLink 2 that anyone can read, and **none** carried a signature.
Anyone who can see the network can read every drone's position, and nothing lets a drone tell a real
message from a forged or replayed one.

## Where the traffic goes

```
 drone1 .11 ─┐  UDP 15000          ┌──────────── air .100 ────────────┐          UDP 15000  ┌─ drone1
 drone2 .12 ─┼────────────────────►│ ns-3: 802.11a ad-hoc Wi-Fi        │───────────────────►├─ drone2
 drone3 .13 ─┘  (Docker network)   │ "drone-mesh", nodes 10.1.1.x,     │ (Docker network)   └─ drone3
                                   │ UDP 20000, log-distance path loss │
                                   └───────────────────────────────────┘
 each drone ◄─── UDP 14550 ───► QGroundControl on the laptop   (Docker network, not through ns-3)
 each drone ──── UDP 14550 ───► ground control .10             (Docker network, not through ns-3)
```

Only the drone-to-drone radio goes through ns-3. Its messages cross the Docker network twice, before and
after the simulated Wi-Fi.

## 1. Configuration review

| What | Where | Finding |
|---|---|---|
| Search for any security setting | `uavlnq/scratch/swarm-air/`, `network/`, `uavlnq/drones_config.json` | `grep -rniE "encrypt\|wpa\|wep\|rsn\|security\|signing\|secret\|curve"` finds **nothing** |
| ns-3 Wi-Fi | `main.cc`: `WifiHelper` with `WIFI_STANDARD_80211a`, `AarfWifiManager`, `YansWifiChannel`, `AdhocWifiMac` with only `Ssid("drone-mesh")` | An **open** ad-hoc network. As far as we know, ns-3's Wi-Fi model has no WEP/WPA option, so this is not a setting someone left off |
| Inside the simulation | `main.cc`: each drone's node broadcasts to `10.1.1.255`, UDP port 20000 | Messages are sent as they are, with no extra layer |
| Radio messages | `network/swarm_link.py`: pymavlink `MAVLink(None, srcSystem=..., srcComponent=...)`, sent with `sendto` to port 15000 | **MAVLink 2**, created with no signing key, so it is **unsigned**. MAVLink 2 has no encryption at all; its optional signing only proves who sent a message |
| Telemetry | ArduPilot SITL to port 14550 | MAVLink 2, signing not set up |

## 2. Captures

Both captures were taken on Nov 5, 2026 during a live `square` mission with 3 drones, the ns-3 radio and
QGroundControl open on the laptop. `radio_check.py` decoded every packet.

**a) The Docker network** (`bash network/swarm.sh capture 30`): what anyone on `boeing3_net` sees.

| Link | Port | Packets in 30 s | Messages | Plain MAVLink | Signed |
|---|---|---:|---|---:|---:|
| Drone → air (into ns-3) | UDP 15000 | 532 (177–178 per drone) | GLOBAL_POSITION_INT 446, HEARTBEAT 86 | 100% | 0 |
| Air → drone (out of ns-3) | UDP 15000 | 835 (262–289 per drone) | GLOBAL_POSITION_INT 678, HEARTBEAT 157 | 100% | 0 |
| Drone → ground control | UDP 14550 | 98 | HEARTBEAT 89, TIMESYNC 9 | 100% | 0 |
| Drone → QGroundControl (laptop) | UDP 14550 | 9,888 | Full telemetry: attitude, position, GPS, battery and more | 100% | 0 |
| QGroundControl → drone | from UDP 14550 | 1,599 (533 per drone) | TERRAIN_DATA 1,509, HEARTBEAT 90, from system ID 255 | 100% | 0 |
| **Total** | | **12,952** | | **100%** | **0** |

Full report: `evidence/docker-capture.radio-check.md`. Capture: `evidence/docker-capture.pcap`.

**b) Inside ns-3** (`AIR_PCAP=1 bash network/swarm.sh up 3`): the simulated 802.11 frames themselves,
saved by ns-3 from the first node's radio in promiscuous mode, for the whole run. The file was copied while
ns-3 was still writing it, so its last frame was cut off; Wireshark and `radio_check.py` both skip it.

| Sender (ns-3 node) | Frames to 10.1.1.255:20000 |
|---|---:|
| Drone 1 (10.1.1.1) | 1,340 |
| Drone 2 (10.1.1.2) | 1,304 |
| Drone 3 (10.1.1.3) | 953 |
| **Total** | **3,597** |

**0 of 3,597** data frames have the 802.11 Protected (encrypted) bit set, and all 3,597 carry plain MAVLink
(GLOBAL_POSITION_INT 2,977, HEARTBEAT 620) with valid checksums and no signature. Full report:
`evidence/air-wifi.radio-check.md`. Capture: `evidence/air-wifi.pcap`.

**Reading one packet by hand** (`evidence/wireshark-radio.png`, packet 36, drone 1 → air on UDP 15000).
The 39 bytes after the UDP header are:

```
fd 1b 00 00 a8 01 01 21 00 00 | f9 5e 01 00  43 c9 30 16  03 d0 11 d0  f6 fa 09 00  20 4e 00 00 ... | 01 c1
```

| Bytes | Meaning |
|---|---|
| `fd` | MAVLink 2 |
| `1b` | 27 bytes of message follow |
| `00` (third byte) | Incompatibility flags: **not signed** (a signed frame has `01` here and 13 extra bytes at the end) |
| `01 01` | From system 1 (drone 1), component 1 |
| `21 00 00` | Message 33: GLOBAL_POSITION_INT |
| `43 c9 30 16` | Latitude 372296003 → **37.2296003°** |
| `03 d0 11 d0` | Longitude −804139005 → **−80.4139005°** |
| `20 4e 00 00` | Height above home 20000 mm → **20.0 m** |

No key or password is needed: the position is right there in the bytes.

**Wireshark screenshots** (`evidence/`):

| Screenshot | What it shows |
|---|---|
| `wireshark-radio.png` | A radio packet (UDP 15000) and its plain MAVLink bytes, decoded above |
| `wireshark-signed.png` | Docker capture with filter `udp.payload[0] == fd && udp.payload[2] == 01` (signed MAVLink 2): **Displayed: 0** of 12,952 |
| `wireshark-wifi-flag.png` | One ns-3 Wi-Fi frame opened up: `Protected flag: Data is not protected` |
| `wireshark-wifi.png` | ns-3 Wi-Fi capture with filter `wlan.fc.protected == 1` (encrypted 802.11): **Displayed: 0** of 3,597 |

## 3. What it means for the red team

| Weakness | What an attacker can do | Matching attack in the backlog |
|---|---|---|
| Nothing is encrypted | Read every drone's position, speed and state (passive spying) | Data capture for the red-team agent |
| Nothing is signed | Send a fake leader position or a fake heartbeat that looks real; followers cannot tell | 7.1.2: UAVLnQ's GPS spoofing, heartbeat flood, mission injection |
| No signatures or timestamps checked | Record real messages and play them back later | 7.3.2: replay and message-flood attacks |
| The radio crosses the Docker network in plain UDP | Any container on `boeing3_net` can read port 15000 or send to it without being "in radio range" inside ns-3 | **Team decision needed:** should attacks go through ns-3 (realistic) or may they use this side door (simpler)? |
| QGroundControl talks to each drone directly (system ID 255), unsigned and outside ns-3 | Pretend to be the ground station | Ground-station spoofing (UAVLnQ's QGroundControl attacks: battery spoofing, location spoofing, ghost drones) |

Defenses to test later, against the same attacks: MAVLink 2 signing (ArduPilot supports it), accepting
radio messages only from the air container's address, and noting that real radios would use WPA2/WPA3,
which ns-3 does not model.

## How to repeat it

```bash
AIR_PCAP=1 RADIO=ns3 bash network/swarm.sh up 3     # AIR_PCAP=1 also saves ns-3's Wi-Fi capture
bash network/swarm.sh start                          # after about 60 s
bash network/swarm.sh capture 30
bash network/swarm.sh land
docker cp network/radio_check.py boeing3-gcs-1:/tmp/radio_check.py
docker exec boeing3-gcs-1 python3 /tmp/radio_check.py                              # newest Docker capture
```

ns-3 writes its Wi-Fi capture in chunks, so check it after copying it out (or after `swarm.sh down`):

```bash
docker cp boeing3-gcs-1:/data/network/air-wifi.pcap docs/sprint3/evidence/air-wifi.pcap
docker run --rm --entrypoint python3 -v "$PWD":/w boeing3-base:local \
    /w/network/radio_check.py /w/docs/sprint3/evidence/air-wifi.pcap
```

Each run prints the report and saves it as Markdown next to the capture. Without `AIR_PCAP=1` the air
container saves nothing extra.
