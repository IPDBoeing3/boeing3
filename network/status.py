#!/usr/bin/env python3
"""Shows who hears whom on the swarm network, what each drone is doing, and checks the pass rules."""
import argparse
import json
import os
import sys
import time

STATUS_DIR = os.environ.get("STATUS_DIR", "/data/network")
LOST_AFTER = float(os.environ.get("LOST_AFTER", "5"))


def load(name):
    try:
        with open(os.path.join(STATUS_DIR, name + ".json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def fresh(doc, now):
    """A node whose status file stopped updating is treated as down."""
    return doc is not None and now - doc.get("updated", 0) <= LOST_AFTER


def heard(entry, now):
    return bool(entry) and entry.get("last_seen") is not None and now - entry["last_seen"] <= LOST_AFTER


def snapshot(ids):
    now = time.time()
    gcs = load("gcs")
    gcs_ok = fresh(gcs, now)
    gcs_hears = {i: gcs_ok and heard(gcs["drones"].get(str(i)), now) for i in ids}
    peer = {}
    for i in ids:
        doc = load(f"drone{i}")
        alive = fresh(doc, now)
        for j in ids:
            if i != j:
                peer[(i, j)] = alive and heard(doc["peers"].get(str(j)), now)
    return gcs_ok, gcs_hears, peer


def table(ids, gcs_ok, gcs_hears, peer):
    mark = lambda ok: "yes" if ok else "NO"
    head = ["", "GCS hears it"] + [f"hears drone{j}" for j in ids]
    rows = [head]
    for i in ids:
        rows.append([f"drone{i}", mark(gcs_hears[i])] + ["-" if i == j else mark(peer[(i, j)]) for j in ids])
    widths = [max(len(r[c]) for r in rows) for c in range(len(head))]
    lines = ["  ".join(cell.ljust(w) for cell, w in zip(r, widths)) for r in rows]
    if not gcs_ok:
        lines.insert(0, "ground control is not running (no fresh gcs.json)")
    return "\n".join(lines)


def evaluate(expect, lost, check, gcs_ok, gcs_hears, peer):
    problems = []
    if check in ("gcs", "all"):
        if not gcs_ok:
            problems.append("ground control is not running")
        problems += [f"ground control does not hear drone{i}" for i in expect if not gcs_hears[i]]
        problems += [f"ground control still hears drone{i}" for i in lost if gcs_hears[i]]
    if check in ("peers", "all"):
        problems += [f"drone{a} does not hear drone{b}" for a in expect for b in expect if a != b and not peer[(a, b)]]
        problems += [f"drone{a} still hears drone{b}" for a in expect for b in lost if peer[(a, b)]]
    return problems


def flight_table():
    """One line per drone: what it is doing in the air right now."""
    now = time.time()
    mission = load("mission") or {}
    if mission.get("active"):
        how = (mission.get("params") or {}).get("follow_by", "radio")
        head = f"mission: '{mission.get('name')}' running  (followers find the leader by {how})"
    elif mission.get("name"):
        head = f"mission: none running (last: '{mission.get('name')}', {mission.get('reason', 'stopped')})"
    else:
        head = "mission: none started yet - run: bash network/swarm.sh start"
    air = load("air")
    if fresh(air, now):
        head += "\nradio: UAVLnQ's ns-3 Wi-Fi mesh (air container)"
    else:
        head += "\nradio: direct over the Docker network"
    lines = [head, f"{'':7} {'flight':12} {'mode':9} {'armed':5} {'alt m':>6} {'formation err m':>15}  note"]
    for doc in live_drones(now):
        alt = (doc.get("position") or {}).get("alt_m")
        err = doc.get("formation_error_m")
        note = doc.get("flight_note", "")
        if doc.get("compromised"):
            note = "COMPROMISED - companion forwarding injected commands" + (f" | {note}" if note else "")
        lines.append(f"{doc['node']:7} {doc.get('flight', '-'):12} {str(doc.get('mode', '-')):9} "
                     f"{'yes' if doc.get('armed') else 'no':5} {('%.1f' % alt) if alt is not None else '-':>6} "
                     f"{('%.1f' % err) if err is not None else '-':>15}  {note}")
    return "\n".join(lines)


def live_drones(now):
    """Status of every drone that is running right now, in number order."""
    docs = []
    for path in os.listdir(STATUS_DIR):
        if path.startswith("drone") and path.endswith(".json"):
            doc = load(path[:-5])
            if fresh(doc, now):
                docs.append(doc)
    return sorted(docs, key=lambda d: d.get("sysid", 0))


def swarm_ready(count):
    """At least `count` drones are on the ground with GPS and nothing in progress."""
    ready = [d for d in live_drones(time.time())
             if d.get("autopilot") == "OK" and d.get("gps_fix", 0) >= 3 and d.get("flight") in ("IDLE", "LANDED")]
    return len(ready) >= count


def mission_done():
    """No mission running and every drone back on the ground."""
    mission = load("mission") or {}
    drones = live_drones(time.time())
    return not mission.get("active") and all(d.get("flight") in ("IDLE", "LANDED") and not d.get("armed") for d in drones)


def ids_arg(text):
    return sorted({int(x) for x in text.split(",") if x.strip()})


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--expect", type=ids_arg, default=None, help="drones that must be heard, e.g. 1,2,3")
    ap.add_argument("--lost", type=ids_arg, default=[], help="drones that must NOT be heard, e.g. 3")
    ap.add_argument("--check", choices=["gcs", "peers", "all"], default="all")
    ap.add_argument("--wait", type=float, default=0, help="keep checking for up to this many seconds")
    ap.add_argument("--flight", action="store_true", help="show what each drone is doing in the air")
    ap.add_argument("--ready", type=int, metavar="N", help="exit 0 once N drones are on the ground with GPS")
    ap.add_argument("--done", action="store_true", help="exit 0 once no mission is running and all drones have landed")
    args = ap.parse_args()

    if args.flight:
        print(flight_table())
        return 0
    if args.ready is not None:
        return 0 if swarm_ready(args.ready) else 1
    if args.done:
        return 0 if mission_done() else 1

    expect = args.expect
    if expect is None:
        gcs = load("gcs") or {"drones": {}}
        expect = sorted(int(k) for k in gcs["drones"]) or [1, 2, 3]
    ids = sorted(set(expect) | set(args.lost))

    deadline = time.time() + args.wait
    while True:
        snap = snapshot(ids)
        problems = evaluate(expect, args.lost, args.check, *snap)
        if not problems or time.time() >= deadline:
            break
        time.sleep(2)

    print(table(ids, *snap))
    if problems:
        print("FAIL: " + "; ".join(problems))
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
