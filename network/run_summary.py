#!/usr/bin/env python3
"""Write one summary file per mission-test run, for the database and the AI run-summary.

    run_summary.py TEST_DIR [--attack NAME] [--at SECONDS] [--target DRONE]

Reads the run's metrics.json (and events.json if present) and writes, in the same folder:
    run-summary.json   one record: the configuration (mission, drones, attack) and the key measurements
    run-summary.md     the same, human-readable

The configuration half is one row per run the way the database stores it (one record = one
configuration = mission + attack scenario). The measurement half is the numbers an attack run is
later compared against the baseline. Attack details come from --attack/--at/--target, or from
events.json (keys "attack", "attack_at", "attack_target") when the managed attack runner sets them.
"""
import argparse
import json
import os
import sys
import time


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def drones_in(m):
    ids = {int(i) for i in m.get("gcs", {})} | {int(i) for i in m.get("formation", {})}
    return max(ids) if ids else 0


def fmt(v):
    return f"{v:.1f}" if isinstance(v, (int, float)) else "-"


def resolve_attack(ev, args):
    if args.attack:
        return {"name": args.attack, "at_s": args.at, "target_drone": args.target}
    if ev.get("attack"):
        return {"name": ev.get("attack"), "at_s": num(ev.get("attack_at")),
                "target_drone": num(ev.get("attack_target"))}
    return None


def build(m, attack):
    gcs = m.get("gcs", {})
    formation = m.get("formation", {})
    cap = m.get("capture", {}) or {}
    links = cap.get("links", {}) or {}
    return {
        "run_id": m.get("stamp"),
        "config": {
            "mission": m.get("mission"),
            "drones": drones_in(m),
            "followers_find_leader_by": m.get("label"),
            "radio": m.get("radio"),
            "attack": attack,
        },
        "result": {
            "passed": m.get("passed"),
            "checks": m.get("checks"),
            "all_passed": m.get("passed") == m.get("checks"),
            "by_check": m.get("results", {}),
        },
        "measurements": {
            "time_to_formation_s": m.get("follow_s"),
            "flight_s": m.get("flight_s"),
            "formation_error_m": {i: {"typical": s.get("median"), "worst": s.get("max")}
                                  for i, s in formation.items()},
            "ground_control": {i: {"longest_gap_s": s.get("max_gap_s"), "updates": s.get("samples"),
                                   "modes": s.get("modes", [])} for i, s in gcs.items()},
            "network": {
                "capture_s": cap.get("seconds"),
                "udp_packets": cap.get("udp_packets"),
                "readable": cap.get("readable"),
                "signed": cap.get("signed"),
                "links_per_s": {n: L.get("per_s") for n, L in links.items()},
            },
        },
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def markdown(s):
    c, r, mm = s["config"], s["result"], s["measurements"]
    a = c["attack"]
    att = f"{a['name']} at {fmt(a.get('at_s'))} s on drone {a.get('target_drone')}" if a else "none (clean run)"
    out = [f"# Run summary {s['run_id']}", "", "## Configuration", "",
           f"- Mission: {c['mission']}", f"- Drones: {c['drones']}",
           f"- Followers find leader by: {c['followers_find_leader_by']}",
           f"- Radio: {c['radio']}", f"- Attack: {att}", "",
           f"## Result: {r['passed']} of {r['checks']} checks passed", "",
           "## Key measurements", "",
           f"- Time to formation: {fmt(mm['time_to_formation_s'])} s",
           f"- Flight time: {fmt(mm['flight_s'])} s", "",
           "| Drone | Formation typical (m) | Formation worst (m) | GC longest gap (s) |",
           "|---|---:|---:|---:|"]
    fe, gc = mm["formation_error_m"], mm["ground_control"]
    for i in sorted(set(fe) | set(gc), key=int):
        f_, g_ = fe.get(i, {}), gc.get(i, {})
        out.append(f"| drone{i} | {fmt(f_.get('typical'))} | {fmt(f_.get('worst'))} | {fmt(g_.get('longest_gap_s'))} |")
    net = mm["network"]
    out += ["", f"- Network capture: {net['capture_s']} s, {net['readable']} of {net['udp_packets']} packets "
            f"plain MAVLink, {net['signed']} signed", "", "| Link | Packets/s |", "|---|---:|"]
    for n, v in net["links_per_s"].items():
        out.append(f"| {n} | {fmt(v)} |")
    out.append("")
    return "\n".join(out)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("test_dir")
    ap.add_argument("--attack")
    ap.add_argument("--at", type=float)
    ap.add_argument("--target", type=int)
    a = ap.parse_args(argv[1:])
    m = read_json(os.path.join(a.test_dir, "metrics.json"))
    if not m:
        print(f"no metrics.json in {a.test_dir}; run the mission test first", file=sys.stderr)
        return 1
    ev = read_json(os.path.join(a.test_dir, "events.json"), {})
    s = build(m, resolve_attack(ev, a))
    with open(os.path.join(a.test_dir, "run-summary.json"), "w") as f:
        json.dump(s, f, indent=2)
    with open(os.path.join(a.test_dir, "run-summary.md"), "w") as f:
        f.write(markdown(s))
    print(f"wrote run-summary.json and run-summary.md in {a.test_dir}\n")
    print(markdown(s))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
