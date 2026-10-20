#!/usr/bin/env python3
"""Sprint 2 network: shares this drone's position with every other drone over UDP and records what it hears back."""
import json
import os
import socket
import time

from pymavlink import mavutil
from pymavlink.dialects.v20 import ardupilotmega as mavlink2

SYSID = int(os.environ["SYSID"])
NODE_IP = os.environ.get("NODE_IP", f"172.28.0.{10 + SYSID}")
SUBNET_PREFIX = os.environ.get("SUBNET_PREFIX", "172.28.0.")
PEER_IDS = [int(x) for x in os.environ.get("PEER_IDS", "1,2,3").split(",") if x.strip()]
PEER_PORT = int(os.environ.get("PEER_PORT", "15000"))
SITL_LINK = os.environ.get("SITL_LINK", "udpin:127.0.0.1:14560")
STATUS_DIR = os.environ.get("STATUS_DIR", "/data/network")
LOST_AFTER = float(os.environ.get("LOST_AFTER", "5"))
AGENT_COMPONENT = 191  # MAV_COMP_ID_ONBOARD_COMPUTER: marks messages that come from this agent, not the autopilot.


def peer_ip(peer_id):
    """Drone N lives at <prefix>(10+N), the same address plan as docker-compose.yml."""
    return f"{SUBNET_PREFIX}{10 + peer_id}"


def position_of(msg):
    return {"lat": msg.lat / 1e7, "lon": msg.lon / 1e7, "alt_m": round(msg.relative_alt / 1000.0, 2)}


class SwarmLink:
    def __init__(self):
        self.peers = {
            str(p): {"ip": peer_ip(p), "messages": 0, "last_seen": None, "position": None}
            for p in PEER_IDS if p != SYSID
        }
        self.sitl = mavutil.mavlink_connection(SITL_LINK, source_system=SYSID, source_component=AGENT_COMPONENT)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((NODE_IP, PEER_PORT))
        self.sock.setblocking(False)
        self.encoder = mavlink2.MAVLink(None, srcSystem=SYSID, srcComponent=AGENT_COMPONENT)
        self.parser = mavlink2.MAVLink(None)
        self.parser.robust_parsing = True
        self.autopilot_seen = None
        self.last_position_msg = None
        self.sent = self.send_errors = 0
        self.next_interval_request = 0.0

    def poll_autopilot(self, now):
        """Read this drone's own autopilot and keep its latest position."""
        while True:
            msg = self.sitl.recv_match(blocking=False)
            if msg is None:
                break
            if msg.get_srcSystem() != SYSID or msg.get_srcComponent() != 1:
                continue
            if msg.get_type() == "HEARTBEAT":
                self.autopilot_seen = now
            elif msg.get_type() == "GLOBAL_POSITION_INT":
                self.last_position_msg = msg
        # Ask the autopilot for one position message per second until it arrives.
        if self.autopilot_seen and self.last_position_msg is None and now >= self.next_interval_request:
            self.sitl.mav.command_long_send(
                SYSID, 1, mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL, 0,
                mavutil.mavlink.MAVLINK_MSG_ID_GLOBAL_POSITION_INT, 1_000_000, 0, 0, 0, 0, 0)
            self.next_interval_request = now + 5

    def heartbeat_bytes(self):
        msg = self.encoder.heartbeat_encode(
            mavutil.mavlink.MAV_TYPE_ONBOARD_CONTROLLER, mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0,
            mavutil.mavlink.MAV_STATE_ACTIVE)
        data = msg.pack(self.encoder)
        self.encoder.seq = (self.encoder.seq + 1) % 256
        return bytes(data)

    def send_to_peers(self):
        """Send a heartbeat and, once known, the autopilot's own position message to every other drone."""
        packets = [self.heartbeat_bytes()]
        if self.last_position_msg is not None:
            packets.append(bytes(self.last_position_msg.get_msgbuf()))
        for peer in self.peers.values():
            for data in packets:
                try:
                    self.sock.sendto(data, (peer["ip"], PEER_PORT))
                    self.sent += 1
                except OSError:
                    # A missing or cut-off peer is expected (removed drone, link turned off); count it and move on.
                    self.send_errors += 1

    def receive_from_peers(self, now):
        while True:
            try:
                data, _addr = self.sock.recvfrom(4096)
            except BlockingIOError:
                break
            except OSError:
                break
            for msg in self.parser.parse_buffer(data) or []:
                if msg.get_type() == "BAD_DATA":
                    continue
                peer = self.peers.get(str(msg.get_srcSystem()))
                if peer is None:
                    continue
                peer["messages"] += 1
                peer["last_seen"] = now
                if msg.get_type() == "GLOBAL_POSITION_INT":
                    peer["position"] = position_of(msg)

    def write_status(self, now):
        status = {
            "node": f"drone{SYSID}",
            "sysid": SYSID,
            "ip": NODE_IP,
            "updated": now,
            "autopilot": "OK" if self.autopilot_seen and now - self.autopilot_seen <= LOST_AFTER else "WAITING",
            "position": position_of(self.last_position_msg) if self.last_position_msg else None,
            "sent": self.sent,
            "send_errors": self.send_errors,
            "peers": self.peers,
        }
        path = os.path.join(STATUS_DIR, f"drone{SYSID}.json")
        with open(path + ".tmp", "w") as f:
            json.dump(status, f, indent=2)
        os.replace(path + ".tmp", path)

    def summary(self, now):
        parts = []
        for pid in sorted(self.peers, key=int):
            p = self.peers[pid]
            ok = p["last_seen"] is not None and now - p["last_seen"] <= LOST_AFTER
            parts.append(f"drone{pid} {'OK' if ok else ('LOST' if p['last_seen'] else 'NEVER')} ({p['messages']} msgs)")
        ap = "autopilot OK" if self.autopilot_seen else "autopilot waiting"
        return f"drone{SYSID}: {ap} | hears " + " | ".join(parts)

    def run(self):
        os.makedirs(STATUS_DIR, exist_ok=True)
        print(f"drone{SYSID}: swarm link on {NODE_IP}:{PEER_PORT}, peers "
              + ", ".join(p["ip"] for p in self.peers.values()), flush=True)
        next_send = next_write = next_print = 0.0
        while True:
            now = time.time()
            self.poll_autopilot(now)
            self.receive_from_peers(now)
            if now >= next_send:
                self.send_to_peers()
                next_send = now + 1
            if now >= next_write:
                self.write_status(now)
                next_write = now + 1
            if now >= next_print:
                print(self.summary(now), flush=True)
                next_print = now + 10
            time.sleep(0.05)


if __name__ == "__main__":
    SwarmLink().run()
