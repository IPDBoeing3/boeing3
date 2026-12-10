#!/usr/bin/env python3
"""Companion computer for one drone: shares its position with the swarm and flies the active mission as leader or follower."""
import json
import math
import os
import random
import socket
import time

from search_mission import sweep_waypoints
from radio_bridge import RadioBridge, MAX_DATAGRAM
from pymavlink import mavutil
from pymavlink.dialects.v20 import ardupilotmega as mavlink2

SYSID = int(os.environ["SYSID"])
NODE_IP = os.environ.get("NODE_IP", f"172.28.0.{10 + SYSID}")
SUBNET_PREFIX = os.environ.get("SUBNET_PREFIX", "172.28.0.")
BROADCAST = os.environ.get("BROADCAST", SUBNET_PREFIX + "255")
# RADIO=direct: drones broadcast straight to each other over the Docker network (a perfect link).
# RADIO=ns3:    every message goes through UAVLnQ's ns-3 Wi-Fi mesh in the "air" container, which only
#               delivers it if the simulated radio gets it there.
RADIO = os.environ.get("RADIO", "direct")
AIR_IP = os.environ.get("AIR_IP", SUBNET_PREFIX + "100")
PEER_PORT = int(os.environ.get("PEER_PORT", "15000"))
SITL_LINK = os.environ.get("SITL_LINK", "udpin:127.0.0.1:14560")
STATUS_DIR = os.environ.get("STATUS_DIR", "/data/network")
WORLD_DIR = os.environ.get("WORLD_DIR", "/data/world")
MISSION_STATE = os.path.join(STATUS_DIR, "mission.json")
LOST_AFTER = float(os.environ.get("LOST_AFTER", "5"))
LEADER_ID = int(os.environ.get("LEADER_ID", "1"))
LEADER_LOST_RTL = float(os.environ.get("LEADER_LOST_RTL", "10"))
SENSOR_RANGE = float(os.environ.get("SENSOR_RANGE_M", "150"))
AGENT_COMPONENT = 191  # MAV_COMP_ID_ONBOARD_COMPUTER, so our messages are not mistaken for the autopilot's

GUIDED, RTL, FOLLOW = 4, 6, 23
MODE_NAMES = {0: "STABILIZE", 3: "AUTO", 4: "GUIDED", 5: "LOITER", 6: "RTL", 9: "LAND", 17: "BRAKE", 23: "FOLLOW"}
FLYING_STATES = ("TAKEOFF", "FORM_UP", "MISSION", "START_FOLLOW", "FOLLOWING")


def formation_spot(sysid):
    """Where a follower flies relative to the leader: metres forward, metres right, metres down (negative = above).

    Followers fill a V row by row: drones 2 and 3 are 15 m back, 4 and 5 are 30 m back, and so on,
    alternating right and left. Each one also flies 5 m higher than the last, so no two share a height.
    """
    k = sysid - 1
    row = (k + 1) // 2
    side = 1 if k % 2 else -1
    return (-15.0 * row, 15.0 * row * side, -5.0 * k)


def position_of(msg):
    return {"lat": msg.lat / 1e7, "lon": msg.lon / 1e7, "alt_m": round(msg.relative_alt / 1000.0, 2)}


def offset_latlon(lat, lon, north_m, east_m):
    return (lat + north_m / 111_320.0,
            lon + east_m / (111_320.0 * math.cos(math.radians(lat))))


def north_east_m(lat1, lon1, lat2, lon2):
    """Metres north and east from point 1 to point 2."""
    return ((lat2 - lat1) * 111_320.0,
            (lon2 - lon1) * 111_320.0 * math.cos(math.radians(lat1)))


def distance_m(lat1, lon1, lat2, lon2):
    return math.hypot(*north_east_m(lat1, lon1, lat2, lon2))


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_json(path, doc):
    with open(path + ".tmp", "w") as f:
        json.dump(doc, f, indent=2)
    os.replace(path + ".tmp", path)


class OnboardSensor:
    """A simulated range-and-bearing sensor (think radar, or a camera with a range finder) aimed at the leader.

    The simulator knows where every drone really is (WORLD_DIR, written by each drone from its own flight model).
    This class plays the part of the sensor hardware: it turns the true positions into what a real sensor would
    report - distance and direction with noise, and nothing at all past SENSOR_RANGE. The swarm logic only
    ever sees that measurement, never the leader's true position, and the leader sends nothing over the radio.
    """

    # Weight of each new reading (0-1): lower is steadier but slower to react.
    SENSOR_SMOOTH_ALPHA = 0.25
    # Min travel before heading is recomputed, so a hovering leader doesn't spin the followers.
    LEADER_HEADING_MIN_MOVE_M = 1.0

    def __init__(self):
        self.last_detection = None
        self.range_m = None
        self.bearing_deg = None
        self.estimate = None   # (lat, lon, relative alt m) of the leader, smoothed
        self.smoothed = None   # running average of measured (lat, lon, alt)
        self.heading = None    # leader's travel direction, degrees from north; None until it moves
        self.heading_from = None  # (lat, lon) where heading was last computed
        self.velocity = (0.0, 0.0, 0.0)
        self.prev = None

    def reset_track(self):
        """Drop the smoothed track so a returning leader isn't tracked from a stale position."""
        self.smoothed = self.heading = self.heading_from = None

    def update_heading(self):
        lat, lon = self.smoothed[0], self.smoothed[1]
        if self.heading_from is None:
            self.heading_from = (lat, lon)
            return
        dn, de = north_east_m(self.heading_from[0], self.heading_from[1], lat, lon)
        if math.hypot(dn, de) <= self.LEADER_HEADING_MIN_MOVE_M:
            return
        travel = math.degrees(math.atan2(de, dn)) % 360
        if self.heading is None:
            self.heading = travel
        else:
            # Turn the short way round: 350 -> 10 is +20, not -340.
            turn = (travel - self.heading + 180) % 360 - 180
            self.heading = (self.heading + self.SENSOR_SMOOTH_ALPHA * turn) % 360
        self.heading_from = (lat, lon)

    def measure(self, own, now):
        truth = read_json(os.path.join(WORLD_DIR, f"drone{LEADER_ID}.json"))
        if own is None or not truth or now - truth.get("t", 0) > 1.0:
            self.reset_track()
            return None  # leader not in the world (removed) or not moving yet
        my_lat, my_lon, my_alt = own.lat / 1e7, own.lon / 1e7, own.relative_alt / 1000.0
        dn, de = north_east_m(my_lat, my_lon, truth["lat"], truth["lon"])
        du = truth["rel_alt"] - my_alt
        if math.sqrt(dn * dn + de * de + du * du) > SENSOR_RANGE:
            self.reset_track()
            return None  # out of range: the sensor simply sees nothing
        rng = math.hypot(dn, de) * (1 + random.gauss(0, 0.01)) + random.gauss(0, 0.3)
        bearing = math.atan2(de, dn) + math.radians(random.gauss(0, 1.0))
        du += random.gauss(0, 0.3)
        lat, lon = offset_latlon(my_lat, my_lon, rng * math.cos(bearing), rng * math.sin(bearing))
        alt = my_alt + du
        if self.prev and now > self.prev[3]:
            # Speed from successive measurements, smoothed, because the sensor only measures position.
            dt = now - self.prev[3]
            vn, ve = north_east_m(self.prev[0], self.prev[1], lat, lon)
            raw = (vn / dt, ve / dt, (alt - self.prev[2]) / dt)
            self.velocity = tuple(0.7 * v + 0.3 * r for v, r in zip(self.velocity, raw))
        self.prev = (lat, lon, alt, now)
        # Filter noise before the autopilot sees it, like a real sensor's tracker.
        if self.smoothed is None:
            self.smoothed = (lat, lon, alt)
        else:
            a = self.SENSOR_SMOOTH_ALPHA
            self.smoothed = tuple(a * m + (1 - a) * s for m, s in zip((lat, lon, alt), self.smoothed))
        self.update_heading()
        self.estimate = self.smoothed
        self.range_m, self.bearing_deg = rng, math.degrees(bearing) % 360
        self.last_detection = now
        return self.estimate


class SwarmLink:
    def __init__(self):
        self.peers = {}  # filled in as other drones are heard, so drones can be added at any time
        self.sitl = mavutil.mavlink_connection(SITL_LINK, source_system=SYSID, source_component=AGENT_COMPONENT)
        # Like a real radio, each drone broadcasts to the whole network and listens to everyone.
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("", PEER_PORT))
        self.sock.setblocking(False)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        self.radio = RadioBridge(SYSID, AIR_IP, PEER_PORT, STATUS_DIR) if RADIO == "ns3" else None
        self.encoder = mavlink2.MAVLink(None, srcSystem=SYSID, srcComponent=AGENT_COMPONENT)
        self.parser = mavlink2.MAVLink(None)
        self.parser.robust_parsing = True
        # Sensor readings are handed to the autopilot as the leader's position, which is what Follow mode expects.
        self.sensor_encoder = mavlink2.MAVLink(None, srcSystem=LEADER_ID, srcComponent=1)
        self.sensor = OnboardSensor()

        self.autopilot_seen = None
        self.last_position_msg = None
        self.last_position_time = 0.0
        self.new_position = False
        self.gps_fix = 0
        self.armed = False
        self.mode = None
        self.sent = self.send_errors = 0
        self.next_interval_request = 0.0

        self.mission_id = None
        self.mission = None
        self.altitude = 20.0
        self.turns = False
        self.follow_by = "radio"
        self.flight = "IDLE"
        self.flight_note = ""
        self.state_since = time.time()
        self.next_action = 0.0
        self.wp_index = 0
        self.leader_was_high = False
        self.leader_low_since = None
        self.formation_error = None
        self.csv = None

    # ---------------------------------------------------------------- talking to our own autopilot
    def poll_autopilot(self, now):
        while True:
            msg = self.sitl.recv_match(blocking=False)
            if msg is None:
                break
            if msg.get_srcSystem() != SYSID or msg.get_srcComponent() != 1:
                continue
            kind = msg.get_type()
            if kind == "HEARTBEAT":
                self.autopilot_seen = now
                self.armed = bool(msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
                self.mode = msg.custom_mode
                if self.radio:
                    self.radio.record("autopilot_state", mode=self.mode, armed=self.armed)
            elif kind == "GLOBAL_POSITION_INT":
                self.last_position_msg = msg
                self.last_position_time = now
                self.new_position = True
            elif kind == "GPS_RAW_INT":
                self.gps_fix = msg.fix_type
            elif kind == "COMMAND_ACK":
                if self.radio:
                    self.radio.record("command_ack", command=msg.command, result=msg.result)
            elif kind == "STATUSTEXT":
                print(f"drone{SYSID} autopilot: {msg.text}", flush=True)

        # Position 5x a second and GPS once a second. Ask again if they stop, e.g. after the autopilot restarts.
        stale = now - self.last_position_time > 2 or not self.gps_fix
        if self.autopilot_seen and now - self.autopilot_seen < 3 and now >= self.next_interval_request and stale:
            self.command(mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL,
                         mavutil.mavlink.MAVLINK_MSG_ID_GLOBAL_POSITION_INT, 200_000)
            self.command(mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL,
                         mavutil.mavlink.MAVLINK_MSG_ID_GPS_RAW_INT, 1_000_000)
            self.next_interval_request = now + 5

    def command(self, cmd, p1=0, p2=0, p3=0, p4=0, p5=0, p6=0, p7=0):
        self.sitl.mav.command_long_send(SYSID, 1, cmd, 0, p1, p2, p3, p4, p5, p6, p7)

    def set_mode(self, mode):
        self.command(mavutil.mavlink.MAV_CMD_DO_SET_MODE, mavutil.mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, mode)

    def set_param(self, name, value):
        self.sitl.mav.param_set_send(SYSID, 1, name.encode(), float(value), mavutil.mavlink.MAV_PARAM_TYPE_REAL32)

    def goto(self, lat, lon, alt):
        self.sitl.mav.set_position_target_global_int_send(
            0, SYSID, 1, mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT, 0b0000111111111000,
            int(lat * 1e7), int(lon * 1e7), alt, 0, 0, 0, 0, 0, 0, 0, 0)

    def write_world(self, now):
        """Our true position, for the simulator's world model (the part a real sensor would be looking at)."""
        pos = self.last_position_msg
        if pos.lat == 0 and pos.lon == 0:
            return  # no GPS fix yet, so there is no real position to share
        write_json(os.path.join(WORLD_DIR, f"drone{SYSID}.json"), {
            "t": now, "lat": pos.lat / 1e7, "lon": pos.lon / 1e7, "rel_alt": pos.relative_alt / 1000.0,
            "alt_amsl": pos.alt / 1000.0})

    # ---------------------------------------------------------------- talking to the other drones
    def heartbeat_bytes(self):
        msg = self.encoder.heartbeat_encode(
            mavutil.mavlink.MAV_TYPE_ONBOARD_CONTROLLER, mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0,
            mavutil.mavlink.MAV_STATE_ACTIVE)
        data = msg.pack(self.encoder)
        self.encoder.seq = (self.encoder.seq + 1) % 256
        return bytes(data)

    def send_to_peers(self, packets):
        target = (AIR_IP, PEER_PORT) if RADIO == "ns3" else (BROADCAST, PEER_PORT)
        for data in packets:
            # Evidence/session failures must propagate, not be mistaken for a UDP loss.
            encoded = self.radio.encode(data) if self.radio else data
            if encoded is None:
                self.send_errors += 1
                continue
            try:
                self.sock.sendto(encoded, target)
                self.sent += 1
            except OSError:
                # A cut-off radio (link-off) makes sends fail; that is expected, so just count it.
                self.send_errors += 1

    def receive_from_peers(self, now):
        for _ in range(128):
            try:
                data, addr = self.sock.recvfrom(MAX_DATAGRAM + 1)
            except (BlockingIOError, OSError):
                break
            meta = None
            if self.radio:
                decoded = self.radio.decode(data, addr)
                if decoded is None:
                    continue
                data, meta = decoded
                if meta["sender"] == SYSID:
                    continue  # physical echo, not a claimed MAVLink identity
            # One complete frame per datagram; never combine bytes from two deliveries.
            try:
                msgs = mavlink2.MAVLink(None).parse_buffer(data) or []
            except Exception:
                msgs = []
            if len(msgs) != 1 or msgs[0].get_type() == "BAD_DATA" or bytes(msgs[0].get_msgbuf()) != data:
                if self.radio:
                    self.radio.record("malformed_frame", meta)
                continue
            msg = msgs[0]
            src = msg.get_srcSystem()
            if not self.radio and src == SYSID:
                continue
            kind = msg.get_type()
            if kind in ("SET_MODE", "COMMAND_LONG") and self.radio:
                self.sitl.write(data)  # bytes and autopilot target checks remain unchanged
                self.radio.record("sitl_forward", meta, message_type=kind)
                continue
            peer = self.peers.setdefault(str(src), {"ip": addr[0], "messages": 0, "last_seen": None,
                                                    "position": None, "heading": None})
            peer["messages"] += 1
            peer["last_seen"] = now
            if kind == "GLOBAL_POSITION_INT":
                peer["position"] = position_of(msg)
                peer["heading"] = None if msg.hdg == 65535 else msg.hdg / 100.0
                if src == LEADER_ID and SYSID != LEADER_ID and self.follow_by == "radio":
                    self.sitl.write(data)
                    if self.radio:
                        self.radio.record("sitl_forward", meta, message_type=kind)
            elif kind != "HEARTBEAT" and self.radio:
                self.radio.record("unhandled", meta, message_type=kind)

    def sense_leader(self, now):
        """Sensor following: measure the leader and hand the measurement to our autopilot."""
        est = self.sensor.measure(self.last_position_msg, now)
        if est is None:
            return
        lat, lon, alt = est
        own = self.last_position_msg
        vn, ve, vu = self.sensor.velocity
        # Send the leader's travel heading so Follow mode (FOLL_YAW_BEHAVE 2) yaws to match; 65535 = unknown.
        hdg = 65535 if self.sensor.heading is None else int(round(self.sensor.heading * 100)) % 36000
        msg = self.sensor_encoder.global_position_int_encode(
            int(now * 1000) % 2**32, int(lat * 1e7), int(lon * 1e7),
            int(own.alt + (alt - own.relative_alt / 1000.0) * 1000), int(alt * 1000),
            int(vn * 100), int(ve * 100), int(-vu * 100), hdg)
        data = msg.pack(self.sensor_encoder)
        self.sensor_encoder.seq = (self.sensor_encoder.seq + 1) % 256
        self.sitl.write(data)

    # ---------------------------------------------------------------- mission start / stop
    def check_mission(self):
        state = read_json(MISSION_STATE)
        if not state:
            if self.mission_id is None:
                self.mission_id = ""  # no mission file yet, so the next mission is a fresh start, not a late join
            return
        if state.get("id") == self.mission_id:
            return
        just_started = self.mission_id is None
        self.mission_id = state.get("id")
        if state.get("active"):
            # A drone added while a mission is running joins it straight away.
            self.start_flight(state.get("name", "?"), state.get("params", {}), joining=just_started)
        elif not just_started:
            self.go_home(state.get("reason") or "mission stopped")

    def end_mission(self, reason):
        """The leader marks the mission as over, so drones added later stay on the ground."""
        state = read_json(MISSION_STATE)
        state.update({"id": f"{time.time():.3f}", "active": False, "reason": reason})
        write_json(MISSION_STATE, state)
        self.mission_id = state["id"]

    def change(self, state, note=""):
        self.flight, self.flight_note, self.state_since = state, note, time.time()
        self.next_action = 0.0
        print(f"drone{SYSID} flight: {state}{(' - ' + note) if note else ''}", flush=True)

    def start_flight(self, name, params, joining=False):
        if self.flight not in ("IDLE", "LANDED"):
            return
        search = params.get("pattern") == "search"
        if search and (joining or SYSID not in params["participants"]):
            return
        self.altitude = float(params.get("altitude_m", 20))
        self.follow_by = params.get("follow_by", "radio")
        # formation_turns: true = the V turns with the leader; false = the V keeps pointing north and slides along.
        # A sensor only measures where the leader is, not which way it faces, so sensor following always uses false.
        self.turns = bool(params.get("formation_turns", False)) and self.follow_by == "radio"
        self.leader_was_high, self.leader_low_since, self.formation_error = False, None, None
        self.sensor = OnboardSensor()
        if self.csv:
            self.csv.close()
            self.csv = None
        if SYSID == LEADER_ID:
            self.mission = {"name": name, "pattern": params.get("pattern", "square"),
                            "size": float(params.get("size_m", 100)), "laps": max(1, int(params.get("laps", 1))),
                            "speed": float(params.get("speed_ms", 5)), "route": params.get("route", [])}
            if search:
                self.mission["origin"] = params["origin"]
            self.change("WAIT_GPS", f"leading '{name}'")
        else:
            self.mission = None
            self.change("SETUP_FOLLOW", f"{'joining' if joining else 'following'} '{name}' by {self.follow_by}")

    def go_home(self, why):
        if self.flight in ("IDLE", "LANDED"):
            return
        self.change("RETURNING", why)

    # ---------------------------------------------------------------- one step of the flight
    def step_flight(self, now):
        state, age = self.flight, now - self.state_since
        if state in ("IDLE", "LANDED") or now < self.next_action:
            return
        pos = self.last_position_msg
        alt = pos.relative_alt / 1000.0 if pos else 0.0
        is_leader = SYSID == LEADER_ID

        if state == "TAKEOFF" and not self.armed and age > 5:
            self.change("ARMING", "disarmed before takeoff, trying again")
            return
        # If the autopilot lands and disarms by itself (a safety action), stop pretending to fly.
        if state in FLYING_STATES and state != "TAKEOFF" and not self.armed and age > 5:
            if is_leader:
                self.end_mission("the leader landed by itself")
            self.change("LANDED", "landed by itself (autopilot safety action)")
            return

        if state == "SETUP_FOLLOW":
            fwd, right, down = formation_spot(SYSID)
            for name, value in (("FOLL_ENABLE", 1), ("FOLL_SYSID", LEADER_ID), ("FOLL_OFS_TYPE", 1 if self.turns else 0),
                                ("FOLL_OFS_X", fwd), ("FOLL_OFS_Y", right), ("FOLL_OFS_Z", down),
                                ("FOLL_ALT_TYPE", 1), ("FOLL_YAW_BEHAVE", 2), ("FOLL_POS_P", 0.3)):
                self.set_param(name, value)
            self.next_action = now + 1
            if age > 3:
                self.change("WAIT_GPS")

        elif state == "WAIT_GPS":
            if is_leader:
                self.set_param("WPNAV_SPEED", self.mission["speed"] * 100)
            if self.gps_fix >= 3 and pos is not None:
                self.change("ARMING")
            else:
                self.next_action = now + 1

        elif state == "ARMING":
            if self.armed and self.mode == GUIDED:
                self.change("TAKEOFF", f"climbing to {self.takeoff_alt():.0f} m")
                return
            self.set_mode(GUIDED)
            if not self.armed:
                # Try a normal arm first. If pre-arm checks still fail after 90 s, force it (simulation only).
                self.command(mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM, 1, 21196 if age > 90 else 0)
            self.next_action = now + 2

        elif state == "TAKEOFF":
            target = self.takeoff_alt()
            if alt >= target * 0.9:
                if is_leader:
                    self.change("FORM_UP", "hovering 15 s so the followers can get into place")
                else:
                    self.change("START_FOLLOW")
                return
            if alt > 1.0:
                # Already off the ground: ArduPilot refuses a takeoff command in the air, so fly up instead.
                self.goto(pos.lat / 1e7, pos.lon / 1e7, target)
            else:
                self.command(mavutil.mavlink.MAV_CMD_NAV_TAKEOFF, p7=target)
            self.next_action = now + 3

        elif state == "FORM_UP":
            if age >= 15:
                self.build_route()
                self.change("MISSION", f"waypoint 1 of {len(self.mission['points'])}")
            else:
                self.next_action = now + 1

        elif state == "MISSION":
            lat, lon, wp_alt = self.mission["points"][self.wp_index]
            tolerance = 1.0 if self.mission["pattern"] == "search" else 3.0
            if pos and distance_m(pos.lat / 1e7, pos.lon / 1e7, lat, lon) < tolerance:
                self.wp_index += 1
                if self.wp_index >= len(self.mission["points"]):
                    self.change("RETURNING", "route finished")
                    return
                self.flight_note = f"waypoint {self.wp_index + 1} of {len(self.mission['points'])}"
                print(f"drone{SYSID} flight: MISSION - {self.flight_note}", flush=True)
                lat, lon, wp_alt = self.mission["points"][self.wp_index]
            self.goto(lat, lon, wp_alt)
            self.next_action = now + 1

        elif state == "START_FOLLOW":
            if self.mode == FOLLOW:
                fwd, right, _ = formation_spot(SYSID)
                self.change("FOLLOWING", f"spot {-fwd:.0f} m back, {abs(right):.0f} m {'right' if right > 0 else 'left'}")
                return
            if self.leader_silent(now) > LEADER_LOST_RTL:
                self.go_home("can't find the leader")
                return
            self.set_mode(FOLLOW)
            self.next_action = now + 2

        elif state == "FOLLOWING":
            self.follow_checks(now)

        elif state == "RETURNING":
            if self.mode != RTL:
                self.set_mode(RTL)
                self.next_action = now + 2
            elif not self.armed:
                if is_leader and self.flight_note == "route finished":
                    self.end_mission("mission complete")
                self.change("LANDED")
            else:
                self.next_action = now + 1

    def takeoff_alt(self):
        # Followers climb straight to their formation height so they never cross the leader's level.
        return self.altitude if SYSID == LEADER_ID else self.altitude - formation_spot(SYSID)[2]

    def build_route(self):
        """Build the leader's waypoints as (latitude, longitude, altitude)."""
        lat0, lon0 = self.last_position_msg.lat / 1e7, self.last_position_msg.lon / 1e7
        m = self.mission
        if m["pattern"] == "search":
            lat0, lon0 = m["origin"]
            legs = [(north, east, self.altitude) for north, east in sweep_waypoints()]
        elif m["pattern"] == "route" and m["route"]:
            # Same format as UAVLnQ's mission files: metres east, metres north, metres up.
            legs = [(north, east, up) for east, north, up in m["route"]]
        elif m["pattern"] == "triangle":
            side = m["size"]
            legs = [
                (side, 0, self.altitude),
                (side / 2, side * math.sqrt(3) / 2, self.altitude),
                (0, 0, self.altitude),
            ]
        else:
            s = m["size"]
            legs = [(s, 0, self.altitude), (s, s, self.altitude), (0, s, self.altitude), (0, 0, self.altitude)]
        m["points"] = [offset_latlon(lat0, lon0, n, e) + (up,) for _ in range(m["laps"]) for n, e, up in legs]
        self.wp_index = 0

    def leader_silent(self, now):
        """Seconds since we last knew where the leader was - by radio or by sensor, depending on the mission."""
        if self.follow_by == "sensor":
            seen = self.sensor.last_detection
        else:
            seen = self.peers.get(str(LEADER_ID), {}).get("last_seen")
        return now - seen if seen else 1e9

    def leader_position(self):
        if self.follow_by == "sensor":
            if self.sensor.estimate is None:
                return None
            lat, lon, alt = self.sensor.estimate
            return {"lat": lat, "lon": lon, "alt_m": alt}
        return self.peers.get(str(LEADER_ID), {}).get("position")

    def follow_checks(self, now):
        silent = self.leader_silent(now)
        if silent > LEADER_LOST_RTL:
            self.go_home(f"lost the leader for {silent:.0f} s")
            return
        lp = self.leader_position()
        if self.follow_by == "sensor":
            self.flight_note = (f"sensor sees the leader {self.sensor.range_m:.0f} m away"
                                if silent < 1.5 else f"sensor lost the leader {silent:.0f} s ago")
        else:
            self.flight_note = "hears the leader by radio" if silent < 1.5 else f"no radio from the leader for {silent:.0f} s"
        if lp:
            if lp["alt_m"] > 5:
                self.leader_was_high = True
            if self.leader_was_high and lp["alt_m"] < 1.5:
                self.leader_low_since = self.leader_low_since or now
                if now - self.leader_low_since > 5:
                    self.go_home("the leader has landed")
                    return
            else:
                self.leader_low_since = None
            self.measure_formation(now, silent)
        self.next_action = now + 1

    def measure_formation(self, now, silent):
        """Formation error: metres between this drone and its spot, measured against the leader's TRUE position."""
        pos = self.last_position_msg
        truth = read_json(os.path.join(WORLD_DIR, f"drone{LEADER_ID}.json"))
        if pos is None or not truth:
            return
        fwd, right, _ = formation_spot(SYSID)
        heading = self.peers.get(str(LEADER_ID), {}).get("heading")
        h = math.radians(heading or 0.0) if self.turns else 0.0
        north = fwd * math.cos(h) - right * math.sin(h)
        east = fwd * math.sin(h) + right * math.cos(h)
        spot_lat, spot_lon = offset_latlon(truth["lat"], truth["lon"], north, east)
        self.formation_error = round(distance_m(pos.lat / 1e7, pos.lon / 1e7, spot_lat, spot_lon), 1)
        if self.csv is None:
            path = os.path.join(STATUS_DIR, f"formation-drone{SYSID}-{time.strftime('%Y%m%d_%H%M%S')}.csv")
            self.csv = open(path, "w")
            self.csv.write("time,state,follow_by,formation_error_m,leader_silent_s,alt_m\n")
        self.csv.write(f"{now:.1f},{self.flight},{self.follow_by},{self.formation_error},{silent:.1f},"
                       f"{pos.relative_alt / 1000.0:.1f}\n")
        self.csv.flush()

    # ---------------------------------------------------------------- status for status.py
    def write_status(self, now):
        write_json(os.path.join(STATUS_DIR, f"drone{SYSID}.json"), {
            "node": f"drone{SYSID}",
            "sysid": SYSID,
            "ip": NODE_IP,
            "updated": now,
            "autopilot": "OK" if self.autopilot_seen and now - self.autopilot_seen <= LOST_AFTER else "WAITING",
            "position": position_of(self.last_position_msg) if self.last_position_msg else None,
            "gps_fix": self.gps_fix,
            "armed": self.armed,
            "mode": MODE_NAMES.get(self.mode, self.mode),
            "flight": self.flight,
            "flight_note": self.flight_note,
            "follow_by": self.follow_by,
            "radio": RADIO,
            "radio_session": list(self.radio.session) if self.radio and self.radio.active() else None,
            "radio_rejected": self.radio.rejected if self.radio else 0,
            "radio_received": self.radio.received if self.radio else 0,
            "formation_error_m": self.formation_error if self.flight == "FOLLOWING" else None,
            "sensor": {"range_m": self.sensor.range_m, "bearing_deg": self.sensor.bearing_deg,
                       "last_detection": self.sensor.last_detection},
            "sent": self.sent,
            "send_errors": self.send_errors,
            "peers": self.peers,
        })

    def summary(self, now):
        heard = []
        for pid in sorted(self.peers, key=int):
            p = self.peers[pid]
            if p["last_seen"] is not None and now - p["last_seen"] <= LOST_AFTER:
                heard.append(f"drone{pid}")
        ap = "autopilot OK" if self.autopilot_seen else "autopilot waiting"
        return f"drone{SYSID}: {ap} | {self.flight} | hears {', '.join(heard) or 'nobody'}"

    def run(self):
        os.makedirs(STATUS_DIR, exist_ok=True)
        os.makedirs(WORLD_DIR, exist_ok=True)
        radio = f"UAVLnQ's ns-3 Wi-Fi mesh at {AIR_IP}" if RADIO == "ns3" else f"direct broadcast to {BROADCAST}"
        print(f"drone{SYSID}: swarm link on {NODE_IP}, radio: {radio}, port {PEER_PORT}", flush=True)
        next_beat = next_write = next_print = next_check = next_sense = 0.0
        while True:
            now = time.time()
            self.poll_autopilot(now)
            self.receive_from_peers(now)
            if self.new_position:
                self.write_world(now)
                # Radio sharing: every new position goes out straight away (5x a second).
                # In a sensor mission the drones keep their positions to themselves.
                if not (self.follow_by == "sensor" and self.flight != "IDLE" and self.flight != "LANDED"):
                    self.send_to_peers([bytes(self.last_position_msg.get_msgbuf())])
                self.new_position = False
            if now >= next_beat:
                self.send_to_peers([self.heartbeat_bytes()])
                next_beat = now + 1
            if now >= next_sense and SYSID != LEADER_ID and self.follow_by == "sensor" and self.flight in FLYING_STATES:
                self.sense_leader(now)
                next_sense = now + 0.2
            if now >= next_check:
                self.check_mission()
                next_check = now + 1
            self.step_flight(now)
            if now >= next_write:
                self.write_status(now)
                next_write = now + 1
            if now >= next_print:
                print(self.summary(now), flush=True)
                next_print = now + 10
            time.sleep(0.05)


if __name__ == "__main__":
    SwarmLink().run()
