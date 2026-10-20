#!/usr/bin/env python3
"""Sprint 2 network: ground control listener that records which drones it hears on UDP 14550 and from which address."""
import json
import os
import select
import socket
import time

from pymavlink import mavutil
from pymavlink.dialects.v20 import ardupilotmega as mavlink2

NODE_IP = os.environ.get("NODE_IP", "172.28.0.10")
LISTEN_IP = os.environ.get("GCS_LISTEN_IP", "0.0.0.0")
LISTEN_PORT = int(os.environ.get("GCS_LISTEN_PORT", "14550"))
STATUS_DIR = os.environ.get("STATUS_DIR", "/data/network")
LOST_AFTER = float(os.environ.get("LOST_AFTER", "5"))


def write_status(drones):
    """Write this node's view atomically so status.py never reads half a file."""
    path = os.path.join(STATUS_DIR, "gcs.json")
    with open(path + ".tmp", "w") as f:
        json.dump({"node": "gcs", "ip": NODE_IP, "updated": time.time(), "drones": drones}, f, indent=2)
    os.replace(path + ".tmp", path)


def print_table(drones):
    now = time.time()
    if not drones:
        print("gcs: no drones heard yet", flush=True)
        return
    parts = []
    for sysid in sorted(drones, key=int):
        d = drones[sysid]
        state = "OK" if now - d["last_seen"] <= LOST_AFTER else "LOST"
        parts.append(f"drone{sysid} {state} ({d['heartbeats']} heartbeats from {d['ip']})")
    print("gcs: " + " | ".join(parts), flush=True)


def main():
    os.makedirs(STATUS_DIR, exist_ok=True)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((LISTEN_IP, LISTEN_PORT))
    # One parser per sender, so packets from different drones never get mixed into one message.
    parsers = {}
    print(f"gcs: listening on {LISTEN_IP}:{LISTEN_PORT}", flush=True)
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
                # Count autopilot heartbeats only, so other ground stations and helper programs are ignored.
                if (msg.get_type() != "HEARTBEAT" or msg.get_srcComponent() != 1
                        or msg.type == mavutil.mavlink.MAV_TYPE_GCS):
                    continue
                sysid = str(msg.get_srcSystem())
                d = drones.setdefault(sysid, {"heartbeats": 0, "first_seen": now})
                d["heartbeats"] += 1
                d["last_seen"] = now
                d["ip"] = addr[0]
                d["armed"] = bool(msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
                d["custom_mode"] = msg.custom_mode
        if now >= next_write:
            write_status(drones)
            next_write = now + 1
        if now >= next_print:
            print_table(drones)
            next_print = now + 5


if __name__ == "__main__":
    main()
