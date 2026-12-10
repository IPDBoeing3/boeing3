#!/usr/bin/env python3
"""Sprint 3 (#105): checks a swarm packet capture for encryption and MAVLink signing.

Reads a .pcap from `bash network/swarm.sh capture`, sorts every UDP packet into the testbed's links
(drone -> air radio, air -> drone radio, drone -> ground control, drone -> QGroundControl), decodes each
packet as MAVLink and reports, per link:
  - how many packets decode as MAVLink with a valid checksum (= plain text anyone on the network can read)
  - how many MAVLink 2 frames carry a signature (= the receiver can check who sent it)
  - which message types and which drones were seen, plus a few readable values as evidence
Anything that does not decode as MAVLink is reported with its byte entropy (random-looking bytes would
suggest encryption). It also reads ns-3's own capture of the simulated Wi-Fi (802.11 with radiotap, from
`AIR_PCAP=1 bash network/swarm.sh up`) and counts frames with the 802.11 Protected (encrypted) bit set.

Run it inside the ground-control container, where pymavlink is installed and the runs volume is at /data:
    docker exec boeing3-gcs-1 python3 /opt/network/radio_check.py                 # newest capture
    docker exec boeing3-gcs-1 python3 /opt/network/radio_check.py /data/network/capture-....pcap
It also writes the report as Markdown next to the capture (capture-....radio-check.md).

Sprint 4: the receive-gated radio (network/radio_bridge.py, protocol 2) wraps each drone-to-drone frame in a
small JSON envelope, {"v":2, "event":"uplink"|"delivery", "sender":N, ..., "payload":"<hex MAVLink frame>"}.
Those packets are unwrapped and the MAVLink frame inside is checked as usual. The envelope's "sender" is the
radio that physically transmitted the frame (set by the radio, not by the packet's contents), so the report
also counts each link's physical senders and the frames whose claimed MAVLink system ID does not match the
radio that sent them (a spoofed identity).
"""
import argparse
import collections
import json
import glob
import ipaddress
import math
import os
import struct
import sys

try:
    from pymavlink.dialects.v20 import ardupilotmega as mavlink2
except ImportError:  # still works, but frames are only checked by their structure, not their checksum
    mavlink2 = None

CAPTURE_DIR = "/data/network"
WIFI = {"frames": 0, "data": 0, "protected": 0, "other": 0}  # only filled for 802.11 captures
CUT_OFF = [0]  # packets cut off at the end of the file (copied while still being written)


# ---------------------------------------------------------------- reading the capture (pcap or pcapng)

def read_packets(path):
    """Yields (linktype, frame bytes) for every packet in a pcap or pcapng file."""
    with open(path, "rb") as f:
        data = f.read()
    magic = data[:4]
    if magic == b"\x0a\x0d\x0d\x0a":
        yield from _read_pcapng(data)
        return
    for endian, ok in (("<", (0xA1B2C3D4, 0xA1B23C4D)), (">", (0xA1B2C3D4, 0xA1B23C4D))):
        if struct.unpack(endian + "I", magic)[0] in ok:
            break
    else:
        raise ValueError(f"{path} is not a pcap or pcapng file")
    linktype = struct.unpack(endian + "I", data[20:24])[0] & 0x0FFFFFFF
    pos = 24
    while pos + 16 <= len(data):
        incl = struct.unpack(endian + "I", data[pos + 8:pos + 12])[0]
        if pos + 16 + incl > len(data):
            # The file was copied while it was still being written: skip the cut-off last packet, like Wireshark.
            CUT_OFF[0] += 1
            break
        yield linktype, data[pos + 16:pos + 16 + incl]
        pos += 16 + incl
    if 0 < len(data) - pos < 16:
        CUT_OFF[0] += 1


def _read_pcapng(data):
    pos, endian, linktypes = 0, "<", []
    while pos + 12 <= len(data):
        btype = struct.unpack(endian + "I", data[pos:pos + 4])[0]
        if btype == 0x0A0D0D0A:  # section header: work out the byte order
            endian = "<" if data[pos + 8:pos + 12] == b"\x4d\x3c\x2b\x1a" else ">"
            linktypes = []
        blen = struct.unpack(endian + "I", data[pos + 4:pos + 8])[0]
        if blen < 12 or pos + blen > len(data):
            CUT_OFF[0] += pos + blen > len(data)
            break
        body = data[pos + 8:pos + blen - 4]
        if btype == 1:  # interface description
            linktypes.append(struct.unpack(endian + "H", body[:2])[0])
        elif btype == 6:  # enhanced packet
            iface, _, _, caplen = struct.unpack(endian + "IIII", body[:16])[:4]
            yield (linktypes[iface] if iface < len(linktypes) else 1), body[20:20 + caplen]
        elif btype == 3:  # simple packet
            yield (linktypes[0] if linktypes else 1), body[4:]
        pos += blen


def udp_of(linktype, frame):
    """Returns (src ip, dst ip, src port, dst port, payload) for an IPv4 UDP packet, else None."""
    if linktype in (105, 127):  # 802.11, bare or with a radiotap header (ns-3's simulated Wi-Fi)
        dot11 = frame[struct.unpack("<H", frame[2:4])[0]:] if linktype == 127 else frame
        if len(dot11) < 24:
            return None
        fc0, fc1 = dot11[0], dot11[1]
        WIFI["frames"] += 1
        if (fc0 >> 2) & 0x3 != 2:  # management or control frame (beacons, ACKs): no data inside
            WIFI["other"] += 1
            return None
        WIFI["data"] += 1
        if fc1 & 0x40:  # the Protected bit: the frame body is encrypted (WEP/WPA)
            WIFI["protected"] += 1
            return None
        hdr = 30 if fc1 & 0x03 == 0x03 else 24
        if fc0 & 0x80:  # QoS data adds 2 bytes
            hdr += 2
        llc = dot11[hdr:hdr + 8]
        if llc[:3] != b"\xaa\xaa\x03":
            return None
        frame, off, ethertype = dot11, hdr + 8, struct.unpack("!H", llc[6:8])[0]
    elif linktype == 1:  # Ethernet
        off, ethertype = 14, struct.unpack("!H", frame[12:14])[0]
        while ethertype in (0x8100, 0x88A8):  # VLAN tags
            ethertype, off = struct.unpack("!H", frame[off + 2:off + 4])[0], off + 4
    elif linktype == 113:  # Linux cooked capture
        off, ethertype = 16, struct.unpack("!H", frame[14:16])[0]
    elif linktype == 276:  # Linux cooked capture v2
        off, ethertype = 20, struct.unpack("!H", frame[0:2])[0]
    elif linktype in (12, 101, 228):  # raw IPv4
        off, ethertype = 0, 0x0800
    else:
        return None
    if ethertype != 0x0800 or len(frame) < off + 20:
        return None
    ip = frame[off:]
    ihl = (ip[0] & 0x0F) * 4
    frag = struct.unpack("!H", ip[6:8])[0]
    if ip[9] != 17 or frag & 0x3FFF:  # not UDP, or an IP fragment
        return None
    total = struct.unpack("!H", ip[2:4])[0]
    udp = ip[ihl:total] if total >= ihl + 8 else ip[ihl:]
    if len(udp) < 8:
        return None
    sport, dport, ulen = struct.unpack("!HHH", udp[:6])
    src, dst = str(ipaddress.IPv4Address(ip[12:16])), str(ipaddress.IPv4Address(ip[16:20]))
    return src, dst, sport, dport, udp[8:ulen] if 8 <= ulen <= len(udp) else udp[8:]


# ---------------------------------------------------------------- MAVLink

def mavlink_frames(payload):
    """Splits a UDP payload into MAVLink frames. Returns (frames, leftover byte count)."""
    frames, i, n = [], 0, len(payload)
    while i < n:
        stx = payload[i]
        if stx == 0xFD and i + 10 <= n:
            plen, incompat = payload[i + 1], payload[i + 2]
            size = 12 + plen + (13 if incompat & 0x01 else 0)
            if i + size <= n:
                msgid = payload[i + 7] | payload[i + 8] << 8 | payload[i + 9] << 16
                frames.append({"version": 2, "bytes": payload[i:i + size], "signed": bool(incompat & 0x01),
                               "sysid": payload[i + 5], "compid": payload[i + 6], "msgid": msgid})
                i += size
                continue
        elif stx == 0xFE and i + 6 <= n:
            size = 8 + payload[i + 1]
            if i + size <= n:
                frames.append({"version": 1, "bytes": payload[i:i + size], "signed": False,
                               "sysid": payload[i + 3], "compid": payload[i + 4], "msgid": payload[i + 5]})
                i += size
                continue
        break
    return frames, n - i


def unwrap_envelope(payload):
    """Returns (MAVLink bytes, envelope) for a protocol-2 radio envelope, else (None, None)."""
    if payload[:1] != b"{":
        return None, None
    try:
        env = json.loads(payload)
        if (not isinstance(env, dict) or env.get("v") != 2 or env.get("event") not in ("uplink", "delivery")
                or not isinstance(env.get("payload"), str)):
            return None, None
        return bytes.fromhex(env["payload"]), env
    except (ValueError, UnicodeDecodeError, TypeError):
        return None, None


class Decoder:
    def __init__(self):
        self.mav = mavlink2.MAVLink(None) if mavlink2 else None

    def decode(self, frame):
        """Returns (checksum ok, message type name, decoded message or None)."""
        if self.mav is None:
            return None, f"msgid {frame['msgid']}", None
        try:
            msg = self.mav.decode(bytearray(frame["bytes"]))
            return True, msg.get_type(), msg
        except Exception as exc:  # bad checksum, or a message id this dialect does not know
            text = str(exc).lower()
            if "unknown" in text:
                return None, f"unknown msgid {frame['msgid']}", None
            return False, f"msgid {frame['msgid']}", None


def entropy(data):
    if not data:
        return 0.0
    counts = collections.Counter(data)
    return -sum(c / len(data) * math.log2(c / len(data)) for c in counts.values())


# ---------------------------------------------------------------- sorting packets into links

def link_name(src, dst, sport, dport, a):
    if a.sim_port in (sport, dport):
        return "ns-3 Wi-Fi: inside the simulation (802.11a)"
    radio = a.radio_port in (sport, dport)
    if radio and dst == a.air:
        return "radio: drone -> air (into ns-3)"
    if radio and src == a.air:
        return "radio: air -> drone (out of ns-3)"
    if radio:
        return "radio: drone -> drone (direct)"
    if a.gcs_port in (sport, dport):
        if dst == a.gcs:
            return "telemetry: drone -> ground control"
        if src == a.gcs:
            return "telemetry: ground control -> drone"
        if dport == a.gcs_port:
            return "telemetry: drone -> QGroundControl (laptop)"
        return "telemetry: QGroundControl (laptop) -> drone"
    return f"other: UDP {min(sport, dport)}"


def evidence(msg, frame):
    """A short readable line from a decoded message, to show the content is plain text."""
    t = msg.get_type()
    who = f"sysid {frame['sysid']}"
    if t == "GLOBAL_POSITION_INT":
        return (f"{who} GLOBAL_POSITION_INT: lat {msg.lat / 1e7:.6f}, lon {msg.lon / 1e7:.6f}, "
                f"height {msg.relative_alt / 1000:.1f} m, speed N/E {msg.vx / 100:.1f}/{msg.vy / 100:.1f} m/s")
    if t == "FOLLOW_TARGET":
        return f"{who} FOLLOW_TARGET: lat {msg.lat / 1e7:.6f}, lon {msg.lon / 1e7:.6f}, alt {msg.alt:.1f} m"
    if t == "GPS_RAW_INT":
        return f"{who} GPS_RAW_INT: lat {msg.lat / 1e7:.6f}, lon {msg.lon / 1e7:.6f}, satellites {msg.satellites_visible}"
    if t == "HEARTBEAT":
        return f"{who} HEARTBEAT: type {msg.type}, autopilot {msg.autopilot}, base_mode {msg.base_mode}, custom_mode {msg.custom_mode}"
    if t in ("COMMAND_LONG", "COMMAND_INT"):
        return f"{who} {t}: command {msg.command}, target sysid {msg.target_system}"
    if t == "SET_POSITION_TARGET_GLOBAL_INT":
        return f"{who} {t}: lat {msg.lat_int / 1e7:.6f}, lon {msg.lon_int / 1e7:.6f}, alt {msg.alt:.1f} m"
    return None


# ---------------------------------------------------------------- main

def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("pcap", nargs="?", help="capture file (default: newest capture-*.pcap in /data/network)")
    p.add_argument("--air", default=os.environ.get("AIR_IP", "172.28.0.100"))
    p.add_argument("--gcs", default=os.environ.get("GCS_IP", "172.28.0.10"))
    p.add_argument("--radio-port", type=int, default=int(os.environ.get("PEER_PORT", "15000")))
    p.add_argument("--gcs-port", type=int, default=14550)
    p.add_argument("--sim-port", type=int, default=20000, help="UDP port inside the ns-3 simulation")
    p.add_argument("--md", help="where to write the Markdown report (default: next to the capture)")
    p.add_argument("--json", help="also write the numbers as JSON here (used by mission_test.py)")
    a = p.parse_args()

    path = a.pcap
    if not path:
        found = sorted(glob.glob(os.path.join(CAPTURE_DIR, "capture-*.pcap")), key=os.path.getmtime)
        if not found:
            sys.exit(f"No capture found in {CAPTURE_DIR}. Run: bash network/swarm.sh capture 30")
        path = found[-1]
    if not os.path.isfile(path):
        sys.exit(f"No such capture: {path}")
    try:
        packets = list(read_packets(path))
    except (ValueError, struct.error) as exc:
        sys.exit(f"Could not read {path}: {exc}")

    dec = Decoder()
    links = collections.OrderedDict()
    devices = collections.Counter()
    total_udp = 0
    for linktype, frame in packets:
        u = udp_of(linktype, frame)
        if not u:
            continue
        src, dst, sport, dport, payload = u
        total_udp += 1
        devices[src] += 1
        devices[dst] += 1
        name = link_name(src, dst, sport, dport, a)
        L = links.setdefault(name, {"packets": 0, "bytes": 0, "readable": 0, "frames": 0, "v1": 0, "v2": 0,
                                    "signed": 0, "bad_crc": 0, "unknown": 0, "not_mavlink": 0, "ent": [],
                                    "types": collections.Counter(), "sysids": set(), "evidence": {},
                                    "pairs": collections.Counter(), "per_sysid": {},
                                    "enveloped": 0, "physical": collections.Counter(), "mismatch": 0,
                                    "mismatch_pairs": collections.Counter()})
        L["packets"] += 1
        L["bytes"] += len(payload)
        L["pairs"][f"{src} -> {dst}:{dport}"] += 1
        inner, env = unwrap_envelope(payload)
        sender = None
        if env is not None:
            L["enveloped"] += 1
            sender = env.get("sender")
            L["physical"][str(sender)] += 1
            payload = inner
        frames, leftover = mavlink_frames(payload)
        if not frames:
            L["not_mavlink"] += 1
            L["ent"].append(entropy(payload))
            continue
        all_ok = leftover == 0
        for fr in frames:
            L["frames"] += 1
            L["v2" if fr["version"] == 2 else "v1"] += 1
            L["signed"] += fr["signed"]
            L["sysids"].add(fr["sysid"])
            if isinstance(sender, int) and fr["sysid"] != sender:
                L["mismatch"] += 1
                L["mismatch_pairs"][f"radio {sender} sent a frame claiming system ID {fr['sysid']}"] += 1
            ok, mtype, msg = dec.decode(fr)
            L["types"][mtype] += 1
            L["per_sysid"].setdefault(fr["sysid"], collections.Counter())[mtype] += 1
            if ok is False:
                L["bad_crc"] += 1
                all_ok = False
            elif ok is None and dec.mav is not None:
                L["unknown"] += 1
            if msg is not None:
                line = evidence(msg, fr)
                key = (mtype, fr["sysid"])
                if line and key not in L["evidence"] and len(L["evidence"]) < 4:
                    L["evidence"][key] = line
        L["readable"] += all_ok

    # ---- report
    out = []
    w = out.append
    w(f"# Radio encryption check: {os.path.basename(path)}\n")
    w(f"Capture: `{path}`  ")
    kinds = {1: "Ethernet", 105: "802.11", 127: "802.11 + radiotap", 113: "Linux cooked", 276: "Linux cooked v2"}
    lts = sorted({lt for lt, _ in packets})
    w(f"Packets in the file: {len(packets)} (link type {', '.join(f'{lt} {kinds.get(lt, chr(63))}' for lt in lts) or '-'})"
      + (f"; {CUT_OFF[0]} cut-off packet at the end skipped" if CUT_OFF[0] else "") + "  ")
    w(f"UDP packets: {total_udp}  ")
    if dec.mav is None:
        w("**pymavlink is not installed here, so frames were checked by structure only (no checksums).**  ")
    w("")
    w("| Link | Packets | Plain MAVLink (valid checksum) | Signed MAVLink 2 frames | Not MAVLink | Drones (sysid) |")
    w("|---|---:|---:|---:|---:|---|")
    total_frames = total_signed = total_readable = total_not = 0
    for name, L in links.items():
        pct = 100 * L["readable"] / L["packets"] if L["packets"] else 0
        not_m = f"{L['not_mavlink']}" + (f" (entropy {sum(L['ent']) / len(L['ent']):.1f} bits/byte)" if L["ent"] else "")
        w(f"| {name} | {L['packets']} | {L['readable']} ({pct:.0f}%) | {L['signed']} of {L['v2']} | {not_m} | "
          f"{', '.join(str(s) for s in sorted(L['sysids'])) or '-'} |")
        total_frames += L["frames"]
        total_signed += L["signed"]
        total_readable += L["readable"]
        total_not += L["not_mavlink"]
    w("")
    for name, L in links.items():
        w(f"## {name}\n")
        for pair, n in L["pairs"].most_common(8):
            w(f"- {n} packets {pair}")
        top = ", ".join(f"{t} {n}" for t, n in L["types"].most_common(8))
        w(f"- Message types: {top or '-'}")
        if L["enveloped"]:
            senders = ", ".join(f"radio {s} ({n})" for s, n in sorted(L["physical"].items(), key=lambda kv: kv[0]))
            w(f"- Receive-gated radio envelopes: {L['enveloped']} (plain JSON, not encrypted); physical senders: {senders}")
            w(f"- Frames whose claimed system ID differs from the radio that sent them: {L['mismatch']}")
            for pair, n in L["mismatch_pairs"].most_common(4):
                w(f"  - {n}x {pair}")
        if L["v1"]:
            w(f"- MAVLink 1 frames: {L['v1']} (MAVLink 1 cannot be signed)")
        if L["bad_crc"] or L["unknown"]:
            w(f"- Frames with a bad checksum: {L['bad_crc']}; unknown message ids: {L['unknown']}")
        for line in L["evidence"].values():
            w(f"- Readable: {line}")
        w("")

    encrypted = total_not > 0 and total_readable == 0
    w("## Verdict\n")
    if WIFI["frames"]:
        w(f"- **Wi-Fi encryption: {'NONE' if WIFI['protected'] == 0 else 'YES' if WIFI['protected'] == WIFI['data'] else 'PARTLY'}.** "
          f"{WIFI['protected']} of {WIFI['data']} 802.11 data frames have the Protected bit set "
          f"(plus {WIFI['other']} management/control frames such as beacons and ACKs).")
    if total_udp == 0 and WIFI["protected"]:
        w("- Every data frame is encrypted, so nothing inside could be read.")
    elif total_udp == 0:
        w("- No UDP packets in this capture. Start the swarm and a mission, then capture again.")
    else:
        w(f"- **Encrypted: {'POSSIBLY' if encrypted else 'NO'}.** {total_readable} of {total_udp} packets "
          f"({100 * total_readable / total_udp:.0f}%) decode as plain MAVLink with valid checksums"
          + (f"; {total_not} not MAVLink (see entropy above)." if total_not else "."))
        w(f"- **Signed: {'YES' if total_signed == total_frames and total_frames else 'NO' if total_signed == 0 else 'PARTLY'}.** "
          f"{total_signed} of {total_frames} MAVLink frames carry a signature.")
        if not encrypted:
            w("- Anyone who can see this network can read every drone's position and state in the clear.")
        if total_signed == 0:
            w("- Without signatures a receiver cannot check who sent a MAVLink message, so a forged or replayed "
              "message looks the same as a real one.")
    w("")
    w("Devices seen: " + ", ".join(f"{ip} ({n})" for ip, n in devices.most_common()))

    if a.json:
        doc = {"capture": path, "packets_in_file": len(packets), "cut_off": CUT_OFF[0], "udp_packets": total_udp,
               "readable_packets": total_readable, "frames": total_frames, "signed_frames": total_signed,
               "not_mavlink": total_not, "encrypted": encrypted, "wifi": WIFI, "links": {
                   name: {"packets": L["packets"], "bytes": L["bytes"], "readable": L["readable"], "frames": L["frames"],
                          "v1": L["v1"], "v2": L["v2"], "signed": L["signed"], "not_mavlink": L["not_mavlink"],
                          "sysids": sorted(L["sysids"]), "types": dict(L["types"]), "pairs": dict(L["pairs"]),
                          "per_sysid": {str(s): dict(c) for s, c in sorted(L["per_sysid"].items())},
                          "enveloped": L["enveloped"], "physical_senders": dict(L["physical"]),
                          "identity_mismatch": L["mismatch"], "mismatch_examples": dict(L["mismatch_pairs"].most_common(8))}
                   for name, L in links.items()}}
        with open(a.json, "w") as f:
            json.dump(doc, f, indent=2)

    report = "\n".join(out)
    print(report)
    md = a.md or os.path.splitext(path)[0] + ".radio-check.md"
    try:
        with open(md, "w") as f:
            f.write(report + "\n")
        print(f"\nSaved: {md}")
    except OSError as exc:
        print(f"\n(Could not save the report to {md}: {exc})")


if __name__ == "__main__":
    main()
