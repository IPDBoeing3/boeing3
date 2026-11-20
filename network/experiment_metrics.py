#!/usr/bin/env python3
"""Turn managed experiment runs (bash network/swarm.sh run ...) into mission-test results, for #106.

    experiment_metrics.py experiment-results/RUN_ID [more run folders] [--out attack-test-results]
    experiment_metrics.py --all experiment-results [--out attack-test-results]

The managed runner flies the mission, fires the attack (or none) and saves experiment-results/RUN_ID/:
manifest.json, timeline.jsonl (snapshots of every drone, ground control and the radio), report.md and the
radio's packet logs. For each finished run this writes OUT/mission-test-<UTC stamp>-<attack>/ with the files
mission_test.sh produces, so run_summary.py, check_baseline.py and ai_summary.py work on it unchanged and
`mission_test.py summary OUT` builds the clean baseline from the --attack none runs:

    events.json       mission start, formation reached, attack start, landing ordered, landed
    gcs-track.csv     ground control's view of every drone over time (from the timeline)
    metrics.json      the mission test's measures plus the attack and the run's validity
    radio-check.json  per radio link: packets, claimed system IDs, the radios that physically sent them
    results.txt, report.md, experiment-report.md (the runner's own report)

Measured exactly like mission_test.py (its functions are reused): formation error from 10 s after the
followers reach formation until the mission ends, ground control's longest gap from mission start to
landing, and whether every drone landed. Radio packet rates come from the radio's packet logs over the same
mission window, instead of from a capture. The mission ends at the first of: the leader finishing its route
(it then heads home by itself), the runner's landing phase, or the mission switching off.
"""
import argparse
import collections
import csv
import datetime
import glob
import json
import os
import re
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

TYPES = {0: "HEARTBEAT", 1: "SYS_STATUS", 11: "SET_MODE", 24: "GPS_RAW_INT", 33: "GLOBAL_POSITION_INT",
         74: "VFR_HUD", 76: "COMMAND_LONG", 77: "COMMAND_ACK", 111: "TIMESYNC", 144: "FOLLOW_TARGET"}
OUT_LINK, IN_LINK = "radio: air -> drone (out of ns-3)", "radio: drone -> air (into ns-3)"


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def load_timeline(path):
    snaps = []
    try:
        with open(path) as f:
            for line in f:
                try:
                    s = json.loads(line)
                    if isinstance(s.get("at"), (int, float)) and isinstance(s.get("state"), dict):
                        snaps.append(s)
                except ValueError:
                    continue
    except OSError:
        pass
    return snaps


def first(snaps, test):
    for s in snaps:
        try:
            if test(s):
                return s["at"]
        except (KeyError, TypeError, AttributeError):
            continue
    return None


def drone(s, i):
    return s["state"].get(f"drone{i}") or {}


def route_complete(snaps, leader):
    """When the leader finished its route and headed home by itself, or None.

    At the end of the route the leader switches to RTL on its own, while the runner orders the followers'
    landing some time later. That RTL is the normal end of the mission, not an attack. The leader counts as
    finished when it leaves its mission (flight no longer MISSION, or mode RTL) after its flight note
    ("waypoint X of Y") reached the last waypoint. Leaving earlier is not a finished route.
    """
    flying, best, total = False, 0, None
    for s in snaps:
        d = drone(s, leader)
        if d.get("flight") == "MISSION" and d.get("mode") != "RTL":
            flying = True
            found = re.findall(r"(\d+) of (\d+)", d.get("flight_note") or "")
            if found:
                best, total = max(best, int(found[-1][0])), int(found[-1][1])
        elif flying:
            return s["at"] if total and best >= total else None
    return None


def validity(run_dir):
    try:
        with open(os.path.join(run_dir, "report.md")) as f:
            text = f.read()
    except OSError:
        return None
    return "INVALID" if "INVALID" in text[:400] else "VALID" if "VALID" in text[:400] else None


# ---------------------------------------------------------------- the radio's packet logs
def radio_links(run_dir, drones, window, mt_frames):
    """Counts what the drones sent into ns-3 and what they received from it, from the packet logs."""
    links = {}

    def link(name):
        return links.setdefault(name, {"packets": 0, "bytes": 0, "readable": 0, "frames": 0, "v1": 0, "v2": 0,
                                       "signed": 0, "not_mavlink": 0, "sysids": set(), "types": collections.Counter(),
                                       "per_sysid": {}, "enveloped": 0, "physical": collections.Counter(),
                                       "mismatch": 0, "mismatch_pairs": collections.Counter()})

    files = [p for p in glob.glob(os.path.join(run_dir, "**", "*.jsonl"), recursive=True)
             if os.path.basename(p) != "timeline.jsonl"]
    files.sort(key=lambda p: not os.path.basename(p).startswith("air"))  # the radio's own log first: send times
    sent = {}      # tx id -> (sender, monotonic send time, payload bytes) for drone transmissions in the window
    got = []       # (tx id, receiver, latency s) for deliveries of drone transmissions
    for path in files:
        with open(path) as f:
            for line in f:
                if '"container_receive"' not in line and '"transmitted"' not in line:
                    continue  # skip other evidence rows without parsing them
                try:
                    j = json.loads(line)
                except ValueError:
                    continue
                kind, sender = j.get("event"), j.get("sender")
                if kind == "container_receive":
                    name = OUT_LINK
                elif kind == "transmitted" and isinstance(sender, int) and 1 <= sender <= drones:
                    name = IN_LINK
                else:
                    continue
                t = j.get("observed_at", j.get("wall_time"))  # drone rows: observed_at; radio rows: wall_time
                if window and isinstance(t, (int, float)) and not window[0] <= t <= window[1]:
                    continue
                if name == IN_LINK and j.get("tx") is not None:
                    sent[j["tx"]] = (sender, j.get("monotonic_time"), len(j.get("payload") or "") // 2)
                elif name == OUT_LINK and isinstance(sender, int) and 1 <= sender <= drones and j.get("tx") in sent:
                    t0, t1 = sent[j["tx"]][1], j.get("observed_monotonic")
                    got.append((j["tx"], j.get("receiver"),
                                t1 - t0 if isinstance(t0, (int, float)) and isinstance(t1, (int, float)) else None))
                try:
                    payload = bytes.fromhex(j.get("payload") or "")
                except ValueError:
                    payload = b""
                L = link(name)
                L["packets"] += 1
                L["bytes"] += len(payload)
                L["enveloped"] += 1
                L["physical"][str(sender)] += 1
                frames, leftover = mt_frames(payload)
                if not frames:
                    L["not_mavlink"] += 1
                    continue
                for fr in frames:
                    L["frames"] += 1
                    L["v2" if fr["version"] == 2 else "v1"] += 1
                    L["signed"] += fr["signed"]
                    L["sysids"].add(fr["sysid"])
                    mtype = TYPES.get(fr["msgid"], f"msgid {fr['msgid']}")
                    L["types"][mtype] += 1
                    L["per_sysid"].setdefault(fr["sysid"], collections.Counter())[mtype] += 1
                    if isinstance(sender, int) and fr["sysid"] != sender:
                        L["mismatch"] += 1
                        L["mismatch_pairs"][f"radio {sender} sent a frame claiming system ID {fr['sysid']}"] += 1
                L["readable"] += leftover == 0
    return links, radio_quality(sent, got, drones)


def radio_quality(sent, got, drones):
    """Drone-to-drone radio quality, from send and receive records (the team's #108 baseline metrics).

    delivery ratio: deliveries of drone broadcasts / (broadcasts x the other drones), so 100 - packet loss
    latency: from the radio taking a drone's message to the receiving drone's container getting it
    jitter: the spread (standard deviation) of that latency
    """
    out = []
    if sent and drones > 1:
        delivered = len({(tx, r) for tx, r, _ in got})
        out.append(("Radio delivery ratio, drone to drone", "%", round(100 * delivered / (len(sent) * (drones - 1)), 1)))
        sizes = [s[2] for s in sent.values() if s[2]]
        if sizes:
            out.append(("Radio message size, mean", "bytes", round(statistics.mean(sizes), 1)))
    lat = sorted(x * 1000 for _, _, x in got if isinstance(x, (int, float)) and x >= 0)
    if len(lat) >= 10:
        out.append(("Radio latency, median", "ms", round(statistics.median(lat), 2)))
        out.append(("Radio latency, 95th percentile", "ms", round(lat[int(0.95 * (len(lat) - 1))], 2)))
        out.append(("Radio jitter (latency spread)", "ms", round(statistics.pstdev(lat), 2)))
    return [{"name": n, "unit": u, "value": v} for n, u, v in out]


# ---------------------------------------------------------------- one run
def convert(run_dir, out_root):
    man = read_json(os.path.join(run_dir, "manifest.json"))
    if not man:
        print(f"skip {run_dir}: no manifest.json")
        return None
    valid = validity(run_dir)
    if valid is None:
        print(f"skip {run_dir}: no report.md yet (still running?)")
        return None
    drones = int(man.get("drones") or 3)
    os.environ["TEST_DRONES"] = str(drones)  # mission_test/swarm_test read it when imported
    import swarm_test as st
    import mission_test as mt
    from radio_check import mavlink_frames

    cfg = man.get("config") or {}
    attack = cfg.get("attack") if cfg.get("attack") not in (None, "", "none") else None
    at = cfg.get("at") if attack else None
    snaps = load_timeline(os.path.join(run_dir, "timeline.jsonl"))
    if not snaps:
        print(f"skip {run_dir}: empty timeline.jsonl")
        return None
    followers = [i for i in range(1, drones + 1) if i != st.LEADER]
    label = next((drone(s, followers[0]).get("follow_by") for s in snaps if drone(s, followers[0]).get("follow_by")),
                 "radio") if followers else "radio"

    # ---- when things happened
    start = first(snaps, lambda s: s["state"]["mission"].get("active") is True) \
        or first(snaps, lambda s: s["phase"] == "Waiting for formation")
    following = first(snaps, lambda s: all(drone(s, i).get("flight") == "FOLLOWING" for i in followers))
    ready = first(snaps, lambda s: s["phase"] in ("Waiting for radio clock acknowledgement", "Running mission and attack"))
    after = [s for s in snaps if start and s["at"] > start]
    land_phase = first(snaps, lambda s: s["phase"].startswith("Landing"))
    mission_off = first(after, lambda s: s["state"]["mission"].get("active") is False)
    route_done = route_complete(after, st.LEADER)
    ends = [t for t in (land_phase, mission_off, route_done) if t]
    land = min(ends) if ends else None
    landed = first([s for s in snaps if land and s["at"] >= land],
                   lambda s: all(drone(s, i).get("armed") is False for i in range(1, drones + 1)))
    stamp = datetime.datetime.fromtimestamp(man.get("started") or snaps[0]["at"], datetime.timezone.utc) \
        .strftime("%Y%m%d_%H%M%S") + f"-{attack or 'none'}"
    out_dir = os.path.join(out_root, f"mission-test-{stamp}")
    os.makedirs(out_dir, exist_ok=True)
    ev = {"label": label, "mission": man.get("mission"), "radio_type": "ns3", "experiment_run": man.get("run"),
          "clean": man.get("started"), "mission_start": start, f"{label}_following": following,
          "formation_ready": ready, "route_complete": route_done, "runner_landing": land_phase,
          f"{label}_land": land, f"{label}_landed": landed, "mission_landed": landed}
    if attack:
        ev.update(attack=attack, attack_at=at)
        if ready is not None and isinstance(at, (int, float)):
            ev["attack_start"] = ready + at
    ev = {k: v for k, v in ev.items() if v is not None}
    st.write_json(os.path.join(out_dir, "events.json"), ev)

    # ---- ground control's view, the same rows mission_test.py's tracker writes
    with open(os.path.join(out_dir, "gcs-track.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "sysid", "position_age_s", "rel_alt_m", "groundspeed_ms", "battery_pct", "mode", "armed"])
        last = None
        for s in snaps:
            g = s["state"].get("gcs") or {}
            up = g.get("updated")
            if not isinstance(up, (int, float)) or up == last:
                continue
            last = up
            for sysid, d in sorted((g.get("drones") or {}).items(), key=lambda kv: int(kv[0])):
                pos, seen = d.get("position") or {}, d.get("telemetry_seen")
                w.writerow([round(up, 2), sysid, round(up - seen, 2) if seen else "", pos.get("rel_alt_m", ""),
                            d.get("groundspeed_ms", ""), (d.get("battery") or {}).get("remaining_pct", ""),
                            d.get("mode", ""), int(bool(d.get("armed")))])
    rows = mt.track_rows(out_dir)

    # ---- formation error, measured like mission_test.formation_check but from the timeline
    limit = st.FORMATION_LIMIT_M.get(label, 8)
    form_stats, form_ok, parts = {}, following is not None and land is not None, []
    for i in followers if form_ok else []:
        seen, vals = set(), []
        for s in snaps:
            d = drone(s, i)
            if d.get("updated") in seen:
                continue
            seen.add(d.get("updated"))
            if (d.get("flight") == "FOLLOWING" and isinstance(d.get("formation_error_m"), (int, float))
                    and following + st.WARMUP_S <= s["at"] < land):
                vals.append(float(d["formation_error_m"]))
        if len(vals) < 5:
            form_ok = False
            parts.append(f"drone{i}: only {len(vals)} samples")
            continue
        form_stats[i] = {"n": len(vals), "median": statistics.median(vals), "p95": st.p95(vals), "max": max(vals)}
        form_ok = form_ok and form_stats[i]["median"] <= limit
        parts.append(f"drone{i} typical {form_stats[i]['median']:.1f} m (worst {form_stats[i]['max']:.1f} m)")
    formation = {"key": "formation", "pass": form_ok,
                 "detail": ("; ".join(parts) + f"; limit {limit:.0f} m typical") if parts else
                 "nothing to measure (no formation, or no landing recorded)"}
    tracked, gcs_stats = mt.tracking_check(ev, rows, label)
    landed_gcs = mt.landed_check(rows) if rows and start else \
        {"key": "gcs:landed", "pass": False, "detail": "nothing to measure"}
    end = snaps[-1]
    down = all(drone(end, i).get("armed") is False for i in range(1, drones + 1))
    results = [
        {"key": "evidence", "pass": valid == "VALID", "detail": f"the runner's evidence audit says {valid}"},
        {"key": "follow", "pass": following is not None,
         "detail": f"followers FOLLOWING {following - start:.0f} s after mission start" if following and start
         else "followers never all reached formation"},
        formation, tracked,
        {"key": "landed", "pass": down, "detail": "every drone disarmed at the end of the run" if down
         else "a drone was still armed at the end of the run"},
        landed_gcs,
    ]
    tests = dict(mt.TESTS, evidence="Run is valid (the radio's evidence audit)")
    for r in results:
        r["test"] = tests.get(r["key"], r["key"])
    st.write_json(os.path.join(out_dir, "results.json"), results)

    # ---- the radio, over the mission window
    window = (start, land) if start and land else None
    secs = (land - start) if window else None
    links, quality = radio_links(run_dir, drones, window, mavlink_frames)
    rc = {"source": f"experiment-results/{man.get('run')} packet logs", "udp_packets": sum(L["packets"] for L in links.values()),
          "readable_packets": sum(L["readable"] for L in links.values()),
          "signed_frames": sum(L["signed"] for L in links.values()), "links": {
              n: {"packets": L["packets"], "bytes": L["bytes"], "readable": L["readable"], "frames": L["frames"],
                  "v1": L["v1"], "v2": L["v2"], "signed": L["signed"], "not_mavlink": L["not_mavlink"],
                  "sysids": sorted(L["sysids"]), "types": dict(L["types"]),
                  "per_sysid": {str(k): dict(c) for k, c in sorted(L["per_sysid"].items())},
                  "enveloped": L["enveloped"], "physical_senders": dict(L["physical"]),
                  "identity_mismatch": L["mismatch"], "mismatch_examples": dict(L["mismatch_pairs"].most_common(8))}
              for n, L in links.items()}}
    st.write_json(os.path.join(out_dir, "radio-check.json"), rc)

    metrics = {
        "stamp": stamp, "experiment_run": man.get("run"), "experiment_validity": valid,
        "mission": man.get("mission"), "label": label, "radio": "ns3", "attack": attack, "attack_at": at,
        "passed": sum(r["pass"] for r in results), "checks": len(results),
        "results": {r["key"]: r["pass"] for r in results},
        "follow_s": following - start if following and start else None,
        "flight_s": landed - start if landed and start else None,
        "formation": {str(i): s for i, s in form_stats.items()},
        "gcs": {str(i): s for i, s in gcs_stats.items()},
        "capture": {"seconds": round(secs, 1) if secs else None, "udp_packets": rc["udp_packets"],
                    "readable": rc["readable_packets"], "signed": rc["signed_frames"],
                    "links": {n: {"packets": L["packets"], "per_s": round(L["packets"] / secs, 1) if secs else None,
                                  "types": L["types"]} for n, L in rc["links"].items()}},
        "extra_measures": quality,
    }
    st.write_json(os.path.join(out_dir, "metrics.json"), metrics)
    with open(os.path.join(out_dir, "results.txt"), "w") as f:
        f.write("\n".join([f"Managed run {man.get('run')}, attack {attack or 'none'}, {stamp}",
                           *(f"{'PASS' if r['pass'] else 'FAIL'}  {r['test']}" for r in results)]) + "\n")
    report = mt.markdown(metrics, ev, results).replace(
        "# Full-mission test,", "# Managed experiment run (converted),", 1)
    report += (f"\nConverted from the managed run `experiment-results/{man.get('run')}` (attack: {attack or 'none'}"
               + (f", started {at} s after formation readiness" if attack else "") + "). Radio rates come from the "
               "radio's packet logs over the mission window, not from a capture.\n")
    with open(os.path.join(out_dir, "report.md"), "w") as f:
        f.write(report)
    try:
        with open(os.path.join(run_dir, "report.md")) as src, open(os.path.join(out_dir, "experiment-report.md"), "w") as dst:
            dst.write(src.read())
    except OSError:
        pass
    print(f"{out_dir}: {metrics['passed']} of {metrics['checks']} checks, attack {attack or 'none'}, "
          f"{rc['udp_packets']} radio packets in the mission window")
    return out_dir


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("runs", nargs="*", help="experiment-results/RUN_ID folders")
    ap.add_argument("--all", help="convert every finished run folder in this directory")
    ap.add_argument("--out", default="attack-test-results")
    a = ap.parse_args(argv[1:])
    runs = list(a.runs)
    if a.all:
        runs += sorted((d for d in glob.glob(os.path.join(a.all, "*")) if os.path.isdir(d)), key=os.path.getmtime)
    if not runs:
        ap.error("give run folders, or --all experiment-results")
    done = [d for d in (convert(r, a.out) for r in runs) if d]
    print(f"\n{len(done)} runs converted into {a.out}/. Next: python3 network/mission_test.py summary {a.out}")
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
