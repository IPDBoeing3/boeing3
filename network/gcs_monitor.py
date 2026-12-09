#!/usr/bin/env python3
"""Ground control for the swarm, on UDP 14550.

Sprint 2: records which drones it hears and from which address.
Sprint 3 (3.1.7): also asks every drone for its position, speed, battery and GPS once a second, and keeps
the latest values in /data/network/gcs.json. Without asking, ArduPilot sends ground control only HEARTBEAT
and TIMESYNC (seen in the #105 capture: 89 heartbeats and 9 timesyncs, nothing else), so ground control
knew a drone was alive but not where it was.

How it asks: MAV_CMD_SET_MESSAGE_INTERVAL, sent back to the address each drone's autopilot sends from
(drone.sh: --serial0 udpclient:172.28.0.10:14550). ArduPilot applies it to that link only, so the drones'
own swarm link (serial1) and QGroundControl (serial2) are not affected. A drone that restarts forgets the
request, so ground control asks again whenever a drone's position has not arrived for a few seconds.

  python3 gcs_monitor.py           run ground control (what the gcs container does)
  python3 gcs_monitor.py --show    print what ground control knows about each drone right now
"""
import json
import os
import select
import socket
import sys
import time

from pymavlink import mavutil
from pymavlink.dialects.v20 import ardupilotmega as mavlink2

NODE_IP = os.environ.get("NODE_IP", "172.28.0.10")
LISTEN_IP = os.environ.get("GCS_LISTEN_IP", "0.0.0.0")
LISTEN_PORT = int(os.environ.get("GCS_LISTEN_PORT", "14550"))
STATUS_DIR = os.environ.get("STATUS_DIR", "/data/network")
LOST_AFTER = float(os.environ.get("LOST_AFTER", "5"))

GCS_SYSID = int(os.environ.get("GCS_SYSID", "255"))     # ArduPilot's default ground-station id (SYSID_MYGCS)
GCS_COMPID = mavutil.mavlink.MAV_COMP_ID_MISSIONPLANNER  # 190
TELEMETRY_HZ = float(os.environ.get("GCS_TELEMETRY_HZ", "1"))
STALE_S = 3.0          # no position for this long: ask again
ASK_EVERY_S = 5.0      # but at most this often
REQUESTED = {          # what ground control asks each drone for
    "GLOBAL_POSITION_INT": mavutil.mavlink.MAVLINK_MSG_ID_GLOBAL_POSITION_INT,  # position, height, velocity, heading
    "VFR_HUD": mavutil.mavlink.MAVLINK_MSG_ID_VFR_HUD,                          # ground speed, climb rate
    "SYS_STATUS": mavutil.mavlink.MAVLINK_MSG_ID_SYS_STATUS,                    # battery voltage and % left
    "GPS_RAW_INT": mavutil.mavlink.MAVLINK_MSG_ID_GPS_RAW_INT,                  # GPS fix and satellites
}
FIX = {0: "none", 1: "none", 2: "2D", 3: "3D", 4: "DGPS", 5: "RTK float", 6: "RTK fixed"}


def write_status(drones):
    """Write this node's view atomically so status.py never reads half a file."""
    path = os.path.join(STATUS_DIR, "gcs.json")
    with open(path + ".tmp", "w") as f:
        json.dump({"node": "gcs", "ip": NODE_IP, "updated": time.time(), "drones": drones}, f, indent=2)
    os.replace(path + ".tmp", path)


def describe(sysid, d, now):
    """One line: what ground control knows about one drone."""
    if now - d.get("last_seen", 0) > LOST_AFTER:
        return f"drone{sysid} LOST (last heard {now - d.get('last_seen', 0):.0f} s ago)"
    text = f"drone{sysid} OK"
    if d.get("mode"):
        text += f" {d['mode']}{' armed' if d.get('armed') else ''}"
    pos = d.get("position")
    if pos and now - d.get("telemetry_seen", 0) <= LOST_AFTER:
        text += f" | {pos['lat']:.6f}, {pos['lon']:.6f}, {pos['rel_alt_m']:.1f} m up"
        if d.get("groundspeed_ms") is not None:
            text += f", {d['groundspeed_ms']:.1f} m/s"
        bat = d.get("battery") or {}
        if bat.get("remaining_pct") is not None or bat.get("voltage_v") is not None:
            pct = f"{bat['remaining_pct']}%" if bat.get("remaining_pct") is not None else "?%"
            volt = f" {bat['voltage_v']:.1f} V" if bat.get("voltage_v") is not None else ""
            text += f" | battery {pct}{volt}"
        gps = d.get("gps") or {}
        if gps:
            text += f" | GPS {FIX.get(gps.get('fix_type'), gps.get('fix_type'))}, {gps.get('satellites')} sats"
    else:
        text += " | no position yet (asked " + str(d.get("requests_sent", 0) // len(REQUESTED)) + " times)"
    return text


def print_table(drones):
    now = time.time()
    if not drones:
        print("gcs: no drones heard yet", flush=True)
        return
    for sysid in sorted(drones, key=int):
        print("gcs: " + describe(sysid, drones[sysid], now), flush=True)


def show():
    """--show: print ground control's current view from gcs.json (for people and for tests)."""
    try:
        with open(os.path.join(STATUS_DIR, "gcs.json")) as f:
            doc = json.load(f)
    except (OSError, ValueError):
        print("ground control is not running (no gcs.json)")
        return 1
    now = time.time()
    if now - doc.get("updated", 0) > LOST_AFTER:
        print(f"ground control's status is {now - doc.get('updated', 0):.0f} s old: is the gcs container running?")
    drones = doc.get("drones", {})
    if not drones:
        print("ground control hears no drones yet")
    for sysid in sorted(drones, key=int):
        print(describe(sysid, drones[sysid], now))
    return 0


def update(d, msg, now):
    """Keep the latest value of each telemetry message."""
    t = msg.get_type()
    counts = d.setdefault("messages", {})
    counts[t] = counts.get(t, 0) + 1
    if t == "GLOBAL_POSITION_INT":
        d["position"] = {"lat": msg.lat / 1e7, "lon": msg.lon / 1e7, "alt_msl_m": round(msg.alt / 1000, 2),
                         "rel_alt_m": round(msg.relative_alt / 1000, 2),
                         "heading_deg": None if msg.hdg == 65535 else msg.hdg / 100}
        d["velocity_ms"] = {"north": msg.vx / 100, "east": msg.vy / 100, "down": msg.vz / 100}
        d["telemetry_seen"] = now
    elif t == "VFR_HUD":
        d["groundspeed_ms"] = round(msg.groundspeed, 2)
        d["climb_ms"] = round(msg.climb, 2)
    elif t == "SYS_STATUS":
        d["battery"] = {"voltage_v": None if msg.voltage_battery == 65535 else round(msg.voltage_battery / 1000, 2),
                        "remaining_pct": None if msg.battery_remaining < 0 else msg.battery_remaining}
    elif t == "GPS_RAW_INT":
        d["gps"] = {"fix_type": msg.fix_type, "satellites": None if msg.satellites_visible == 255 else msg.satellites_visible}
    elif t == "COMMAND_ACK" and msg.command == mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL:
        key = "requests_accepted" if msg.result == mavutil.mavlink.MAV_RESULT_ACCEPTED else "requests_refused"
        d[key] = d.get(key, 0) + 1


def ask_for_telemetry(sock, mav, sysid, addr):
    """Ask one drone's autopilot to stream the REQUESTED messages to us."""
    interval_us = int(1e6 / TELEMETRY_HZ)
    for msgid in REQUESTED.values():
        msg = mav.command_long_encode(int(sysid), 1, mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL, 0,
                                      msgid, interval_us, 0, 0, 0, 0, 0)
        sock.sendto(msg.pack(mav), addr)
        mav.seq = (mav.seq + 1) % 256


def main():
    os.makedirs(STATUS_DIR, exist_ok=True)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((LISTEN_IP, LISTEN_PORT))
    mav = mavlink2.MAVLink(None, srcSystem=GCS_SYSID, srcComponent=GCS_COMPID)
    # One parser per sender, so packets from different drones never get mixed into one message.
    parsers = {}
    addrs = {}  # sysid -> the (ip, port) its autopilot sends from, where requests must go
    print(f"gcs: listening on {LISTEN_IP}:{LISTEN_PORT}; asking each drone for "
          f"{', '.join(REQUESTED)} at {TELEMETRY_HZ:g} Hz", flush=True)
    drones = {}
    next_write = next_print = 0.0
    while True:
        ready, _, _ = select.select([sock], [], [], 0.5)
        now = time.time()
        if ready:
            data, addr = sock.recvfrom(65535)
            parser = parsers.get(addr)
            if parser is None:
                parser = parsers[addr] = mavlink2.MAVLink(None)
                parser.robust_parsing = True
            for msg in parser.parse_buffer(data) or []:
                # Only the autopilots (component 1), so other ground stations and helper programs are ignored.
                if msg.get_type() == "BAD_DATA" or msg.get_srcComponent() != 1:
                    continue
                sysid = str(msg.get_srcSystem())
                if msg.get_type() == "HEARTBEAT":
                    if msg.type == mavutil.mavlink.MAV_TYPE_GCS:
                        continue
                    d = drones.setdefault(sysid, {"heartbeats": 0, "first_seen": now})
                    d["heartbeats"] += 1
                    d["last_seen"] = now
                    d["ip"] = addr[0]
                    d["armed"] = bool(msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
                    d["custom_mode"] = msg.custom_mode
                    d["mode"] = mavutil.mode_string_v10(msg)
                    addrs[sysid] = addr
                elif sysid in drones:
                    update(drones[sysid], msg, now)
        # Ask any drone whose position is missing or stale (a new drone, or one that restarted).
        for sysid, d in drones.items():
            if (sysid in addrs and now - d.get("last_seen", 0) <= LOST_AFTER
                    and now - d.get("telemetry_seen", 0) > STALE_S and now - d.get("asked_at", 0) > ASK_EVERY_S):
                ask_for_telemetry(sock, mav, sysid, addrs[sysid])
                d["asked_at"] = now
                d["requests_sent"] = d.get("requests_sent", 0) + len(REQUESTED)
        if now >= next_write:
            write_status(drones)
            next_write = now + 1
        if now >= next_print:
            print_table(drones)
            next_print = now + 5


if __name__ == "__main__":
    if "--show" in sys.argv[1:]:
        sys.exit(show())
    main()
