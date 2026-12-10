"""Leader search waypoints and post-flight scoring for the SITL testbed."""

import math
from pathlib import Path


SIZE_M = 100
PASS_SPACING_M = 12
DETECTION_RADIUS_M = 3.048
MIN_AIRBORNE_ALT_M = 0.5
MAX_SAMPLE_GAP_US = 1_000_000  # Normal SITL POS interval is about 100 ms.


def sweep_waypoints():
    """Return the leader's (north, east) offsets from the southwest corner."""
    for column, east in enumerate(range(0, SIZE_M + 1, PASS_SPACING_M)):
        edges = (0, SIZE_M) if column % 2 == 0 else (SIZE_M, 0)
        for north in edges:
            yield north, east


def segment_distance(point, start, end):
    """Horizontal distance in metres to the airborne portion of a segment."""
    east, north, alt = start
    de, dn, da = (b - a for a, b in zip(start, end))
    if max(alt, end[2]) < MIN_AIRBORNE_ALT_M:
        return math.inf
    lo, hi = 0.0, 1.0
    if alt < MIN_AIRBORNE_ALT_M:
        lo = (MIN_AIRBORNE_ALT_M - alt) / da
    elif end[2] < MIN_AIRBORNE_ALT_M:
        hi = (MIN_AIRBORNE_ALT_M - alt) / da
    length_squared = de * de + dn * dn
    fraction = ((point[0] - east) * de + (point[1] - north) * dn) / length_squared if length_squared else lo
    fraction = min(hi, max(lo, fraction))
    return math.hypot(point[0] - (east + fraction * de), point[1] - (north + fraction * dn))


def score_log(messages, origin, point, stopped):
    lat0, lon0 = origin
    metres_per_degree = 111_320.0  # Same local projection as the companion waypoint controller.
    east_scale = metres_per_degree * math.cos(math.radians(lat0))
    armed_at = None
    previous = None
    closest = math.inf
    saw_flight_record = False
    incomplete = False
    for msg in messages:
        kind = msg.get_type()
        if kind == "ARM":
            if msg.ArmState:
                if armed_at is not None:
                    incomplete = True
                armed_at = msg.TimeUS
                previous = None
            elif armed_at is not None:
                incomplete |= previous is None or msg.TimeUS - previous[0] > MAX_SAMPLE_GAP_US
                armed_at = None
                previous = None
        elif kind == "POS" and armed_at is not None:
            position = ((msg.Lng - lon0) * east_scale, (msg.Lat - lat0) * metres_per_degree, msg.RelHomeAlt)
            if not all(math.isfinite(value) for value in position):
                incomplete = True
                previous = None
                continue
            saw_flight_record = True
            closest = min(closest, segment_distance(point, position, position))
            if previous is None:
                incomplete |= not 0 <= msg.TimeUS - armed_at <= MAX_SAMPLE_GAP_US
            elif 0 < msg.TimeUS - previous[0] <= MAX_SAMPLE_GAP_US:
                closest = min(closest, segment_distance(point, previous[1], position))
            else:
                incomplete = True
            previous = msg.TimeUS, position
    if armed_at is not None and not stopped:
        incomplete = True
    return closest, saw_flight_record and not incomplete


def score_run(data_dir, origin, point, participants, stopped):
    """The managed runner archives old logs before starting each run."""
    from pymavlink import mavutil

    drones = {}
    for drone_id in participants:
        closest = math.inf
        errors = []
        logs = sorted((Path(data_dir) / f"drone{drone_id}" / "logs").glob("*.BIN"))
        if not logs:
            errors.append("No onboard flight log")
        for index, path in enumerate(logs):
            try:
                reader = mavutil.mavlink_connection(str(path))
                try:
                    messages = iter(lambda: reader.recv_match(type=["ARM", "POS"]), None)
                    distance, complete = score_log(
                        messages, origin, point, drone_id in stopped and index == len(logs) - 1
                    )
                finally:
                    reader.close()
            except Exception as exc:
                errors.append(f"{path.name}: {exc}")
                continue
            closest = min(closest, distance)
            if not complete:
                errors.append(f"{path.name}: Incomplete flight position history")
        drones[drone_id] = {"closest_distance_m": closest if math.isfinite(closest) else None,
                            "logs": [path.name for path in logs], "errors": errors}

    observed = [(doc["closest_distance_m"], drone_id) for drone_id, doc in drones.items()
                if doc["closest_distance_m"] is not None]
    distance, drone_id = min(observed, default=(None, None))
    incomplete = [drone_id for drone_id, doc in drones.items() if doc["errors"]]
    if distance is not None and distance <= DETECTION_RADIUS_M:
        status = "SEARCH SUCCESS"
    elif incomplete:
        status = "INSUFFICIENT DATA"
    else:
        status = "SEARCH FAIL"
    return dict(status=status, point_m=point, origin=origin, radius_m=DETECTION_RADIUS_M,
                closest_distance_m=distance, closest_drone=drone_id, incomplete_drones=incomplete, drones=drones)
