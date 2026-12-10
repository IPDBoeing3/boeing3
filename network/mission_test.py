#!/usr/bin/env python3
"""Helper for network/mission_test.sh, the full-mission test (3.1.6 and 2.1.3; its runs are also the
acceptance log for 3.1.12 and the clean baseline for #106). It runs inside the ground control container,
except `clean` (a one-off container before the swarm starts) and `summary` (on the saved results).

  mission_test.py clean       TEST_DIR                  archive the last run's files (same as the follow test)
  mission_test.py ready       TEST_DIR N TIMEOUT        wait until N drones are on the ground with GPS
  mission_test.py gcs-ground  TEST_DIR N TIMEOUT        ground control has position, GPS and battery for N drones
  mission_test.py mark        TEST_DIR EVENT            record when something happened
  mission_test.py track       TEST_DIR                  save ground control's view once a second until landing
  mission_test.py follow      TEST_DIR LABEL TIMEOUT    wait until every follower is FOLLOWING (LABEL radio|sensor)
  mission_test.py fly         TEST_DIR SECONDS          keep flying the route, printing ground control's view
  mission_test.py capture     TEST_DIR PCAP SECONDS     check the capture: every drone heard on the radio and by ground control
  mission_test.py landed      TEST_DIR LABEL TIMEOUT    wait until the mission is over and every drone is down
  mission_test.py fail        TEST_DIR KEY DETAIL       record a failure found by the shell script
  mission_test.py report      TEST_DIR                  write report.md, results.txt and metrics.json
  mission_test.py summary     RESULTS_DIR               combine every saved run into baseline.md and baseline.json

It reuses the follow test's steps (network/swarm_test.py) for the clean start, GPS, formation and landing,
and adds what the follow test does not check: what ground control sees (3.1.7) and what the network
capture shows (2.1.3, network/radio_check.py).
"""
import csv
import glob
import json
import os
import shutil
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import swarm_test as st  # noqa: E402  (the follow test's helpers: clean, ready, follow, landed, formation logs)

GCS_JSON = os.path.join(st.STATUS_DIR, "gcs.json")
DRONES = st.DRONES
GAP_LIMIT_S = float(os.environ.get("GAP_LIMIT_S", "3"))     # ground control must never go longer without a position
FLEW_M = float(os.environ.get("FLEW_M", "10"))               # height that proves ground control saw the takeoff
DOWN_M = float(os.environ.get("DOWN_M", "1"))                # height that counts as "on the ground"
TRACK_MAX_S = float(os.environ.get("TRACK_MAX_S", "1500"))   # the tracker stops by itself after this long

TESTS = {
    "clean": "Run starts clean",
    "ready": f"{DRONES} drones on the ground with GPS",
    "gcs:ground": "Ground control sees every drone on the ground (position, GPS, battery)",
    "follow": "Followers get into formation",
    "formation": "Followers hold the formation",
    "gcs:tracked": "Ground control tracks every drone for the whole flight",
    "capture:radio": "Capture: every drone is heard on the radio",
    "capture:gcs": "Capture: every drone's position reaches ground control",
    "landed": "Every drone lands",
    "gcs:landed": "Ground control sees every drone land",
}
# The follow test's steps record keys like "radio:follow"; give them this test's names.
for _label in ("radio", "sensor"):
    TESTS[f"{_label}:follow"] = TESTS["follow"]
    TESTS[f"{_label}:landed"] = TESTS["landed"]
st.TESTS.clear()
st.TESTS.update(TESTS)
ORDER = ["clean", "ready", "gcs:ground", "follow", "formation", "gcs:tracked", "capture:radio", "capture:gcs",
         "landed", "gcs:landed"]


def norm(key):
    """radio:follow -> follow, sensor:landed -> landed: one name per check, whatever the mission."""
    return key.split(":", 1)[1] if key.split(":", 1)[0] in ("radio", "sensor") else key


def gcs_doc():
    return st.read_json(GCS_JSON, None)


def fix_name(fix):
    return {2: "2D", 3: "3D", 4: "DGPS", 5: "RTK float", 6: "RTK fixed"}.get(fix, f"fix {fix}")


# ---------------------------------------------------------------- steps
def cmd_gcs_ground(test_dir, count, timeout):
    """Before takeoff: ground control has a fresh position, a 3D GPS fix and a battery reading for every drone."""
    count, timeout = int(count), float(timeout)
    start = time.time()
    while True:
        doc = gcs_doc() or {}
        up = doc.get("updated", 0)
        drones = doc.get("drones", {})
        good, notes = [], []
        for i in range(1, count + 1):
            d = drones.get(str(i))
            if not d:
                notes.append(f"drone{i}: not heard by ground control")
                continue
            pos, gps, bat = d.get("position"), d.get("gps") or {}, d.get("battery") or {}
            fresh = d.get("telemetry_seen") and up - d["telemetry_seen"] <= GAP_LIMIT_S
            if fresh and pos and gps.get("fix_type", 0) >= 3 and bat.get("remaining_pct") is not None:
                good.append(i)
                notes.append(f"drone{i} at {pos['lat']:.6f}, {pos['lon']:.6f}, GPS {fix_name(gps['fix_type'])} "
                             f"({gps.get('satellites')} sats), battery {bat['remaining_pct']}%")
            else:
                notes.append(f"drone{i}: position {'fresh' if fresh else 'missing or old'}, "
                             f"GPS fix {gps.get('fix_type')}, battery {bat.get('remaining_pct')}")
        if len(good) == count:
            st.mark(test_dir, "gcs_ground", time.time())
            return st.record(test_dir, "gcs:ground", True, "; ".join(notes))
        if time.time() - start > timeout:
            return st.record(test_dir, "gcs:ground", False, "; ".join(notes))
        time.sleep(1)


def cmd_track(test_dir):
    """Runs in the background from takeoff to landing: one row per drone each time gcs.json is rewritten."""
    path = os.path.join(test_dir, "gcs-track.csv")
    start, last = time.time(), None
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "sysid", "position_age_s", "rel_alt_m", "groundspeed_ms", "battery_pct", "mode", "armed"])
        while time.time() - start < TRACK_MAX_S:
            if "mission_landed" in st.events(test_dir):
                break
            doc = gcs_doc()
            if doc and doc.get("updated") != last:
                last = up = doc["updated"]
                for sysid, d in sorted(doc.get("drones", {}).items(), key=lambda kv: int(kv[0])):
                    pos = d.get("position") or {}
                    seen = d.get("telemetry_seen")
                    w.writerow([round(up, 2), sysid, round(up - seen, 2) if seen else "", pos.get("rel_alt_m", ""),
                                d.get("groundspeed_ms", ""), (d.get("battery") or {}).get("remaining_pct", ""),
                                d.get("mode", ""), int(bool(d.get("armed")))])
                f.flush()
            time.sleep(0.5)
    return 0


def cmd_fly(test_dir, seconds):
    """Let the swarm fly its route for SECONDS, printing what ground control sees every 15 s."""
    import gcs_monitor as gm
    seconds = float(seconds)
    start = next_print = time.time()
    st.mark(test_dir, "fly_start", start)
    while time.time() - start < seconds:
        now = time.time()
        if not (st.read_json(os.path.join(st.STATUS_DIR, "mission.json"), {}) or {}).get("active"):
            st.mark(test_dir, "mission_ended_early", now)
            print("  the mission ended by itself", flush=True)
            break
        if now >= next_print:
            drones = (gcs_doc() or {}).get("drones", {})
            print(f"  ground control, {now - start:.0f} s:", flush=True)
            for sysid in sorted(drones, key=int):
                print("    " + gm.describe(sysid, drones[sysid], now), flush=True)
            next_print = now + 15
        time.sleep(1)
    st.mark(test_dir, "fly_end")
    return 0


def cmd_capture(test_dir, pcap, seconds):
    """2.1.3: the capture taken while the swarm flew shows every drone on the radio and at ground control."""
    want = set(range(1, DRONES + 1))
    if not pcap or pcap == "none" or not os.path.isfile(pcap):
        st.record(test_dir, "capture:radio", False, "no capture was saved (see the capture output above)")
        return st.record(test_dir, "capture:gcs", False, "no capture was saved")
    shutil.copy(pcap, os.path.join(test_dir, "capture.pcap"))
    out = os.path.join(test_dir, "radio-check.json")
    r = subprocess.run([sys.executable, os.path.join(HERE, "radio_check.py"), pcap,
                        "--md", os.path.join(test_dir, "radio-check.md"), "--json", out],
                       capture_output=True, text=True)
    if r.returncode != 0 or not os.path.isfile(out):
        msg = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["no output"]
        st.record(test_dir, "capture:radio", False, f"radio_check.py failed: {msg[0]}")
        return st.record(test_dir, "capture:gcs", False, "radio_check.py failed")
    rc = st.read_json(out, {})
    st.mark(test_dir, "capture_seconds", float(seconds))
    links = rc.get("links", {})

    # The radio: what each drone sends into ns-3 (or straight to the others when RADIO=direct).
    radio = {n: L for n, L in links.items() if n in ("radio: drone -> air (into ns-3)", "radio: drone -> drone (direct)")}
    heard = {int(s) for L in radio.values() for s in L["sysids"]}
    pk = {i: sum(sum(L["per_sysid"].get(str(i), {}).values()) for L in radio.values()) for i in sorted(want)}
    via = next(iter(radio), "the radio")
    missing = sorted(want - heard)
    detail = ", ".join(f"drone{i} {pk[i]}" for i in sorted(want)) + f" messages on '{via}' in {float(seconds):.0f} s"
    st.record(test_dir, "capture:radio", not missing,
              detail if not missing else f"not heard: {', '.join(f'drone{i}' for i in missing)}; {detail}")

    # Ground control: every drone's position messages reach it (this is what 3.1.7 added).
    g = links.get("telemetry: drone -> ground control", {"per_sysid": {}})
    pos = {i: g["per_sysid"].get(str(i), {}).get("GLOBAL_POSITION_INT", 0) for i in sorted(want)}
    missing = [i for i, n in pos.items() if n == 0]
    detail = ", ".join(f"drone{i} {n}" for i, n in pos.items()) + " positions"
    detail += f"; {rc.get('readable_packets', 0)} of {rc.get('udp_packets', 0)} packets plain MAVLink, " \
              f"{rc.get('signed_frames', 0)} signed"
    return st.record(test_dir, "capture:gcs", not missing,
                     detail if not missing else f"no position from {', '.join(f'drone{i}' for i in missing)}; {detail}")


# ---------------------------------------------------------------- the report
def track_rows(test_dir):
    rows = []
    try:
        with open(os.path.join(test_dir, "gcs-track.csv")) as f:
            for r in csv.DictReader(f):
                rows.append(r)
    except OSError:
        pass
    return rows


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def tracking_check(ev, rows, label):
    """From takeoff to landing, ground control never went more than GAP_LIMIT_S without each drone's position."""
    start, end = ev.get("mission_start"), ev.get(f"{label}_landed") or ev.get("mission_landed")
    if start is None or not rows:
        return {"key": "gcs:tracked", "pass": False, "detail": "nothing to measure (the mission did not start)"}, {}
    end = end or max(float(r["time"]) for r in rows)
    stats, ok, parts = {}, True, []
    for i in range(1, DRONES + 1):
        mine = [r for r in rows if r["sysid"] == str(i) and start <= float(r["time"]) <= end]
        if not mine:
            ok = False
            parts.append(f"drone{i}: never seen by ground control during the flight")
            continue
        ages = [a for a in (num(r["position_age_s"]) for r in mine) if a is not None]
        alts = [a for a in (num(r["rel_alt_m"]) for r in mine) if a is not None]
        bats = [b for b in (num(r["battery_pct"]) for r in mine) if b is not None]
        modes = []
        for r in mine:
            if r["mode"] and (not modes or modes[-1] != r["mode"]):
                modes.append(r["mode"])
        s = {"samples": len(mine), "max_gap_s": max(ages) if ages else None, "max_alt_m": max(alts) if alts else None,
             "battery_start": bats[0] if bats else None, "battery_end": bats[-1] if bats else None,
             "armed": any(r["armed"] == "1" for r in mine), "modes": modes}
        stats[i] = s
        good = (s["max_gap_s"] is not None and s["max_gap_s"] <= GAP_LIMIT_S and s["max_alt_m"] is not None
                and s["max_alt_m"] >= FLEW_M and s["armed"])
        ok = ok and good
        parts.append(f"drone{i} {len(mine)} updates, longest gap {s['max_gap_s']:.1f} s, up to {s['max_alt_m']:.1f} m, "
                     f"battery {s['battery_start']:.0f}% to {s['battery_end']:.0f}%, modes {' > '.join(modes)}"
                     if s["max_gap_s"] is not None and s["max_alt_m"] is not None and bats
                     else f"drone{i}: incomplete data ({len(mine)} updates)")
    return {"key": "gcs:tracked", "pass": ok,
            "detail": "; ".join(parts) + f"; limits: gap at most {GAP_LIMIT_S:.0f} s, height at least {FLEW_M:.0f} m"}, stats


def landed_check(rows):
    """After landing, ground control's last view of every drone: on the ground and disarmed."""
    parts, ok = [], True
    for i in range(1, DRONES + 1):
        mine = [r for r in rows if r["sysid"] == str(i)]
        if not mine:
            ok = False
            parts.append(f"drone{i}: no data")
            continue
        last = mine[-1]
        alt, armed = num(last["rel_alt_m"]), last["armed"] == "1"
        down = alt is not None and alt <= DOWN_M and not armed
        ok = ok and down
        parts.append(f"drone{i} {alt:.1f} m, {'armed' if armed else 'disarmed'}, {last['mode']}" if alt is not None
                     else f"drone{i}: no height")
    return {"key": "gcs:landed", "pass": ok, "detail": "; ".join(parts) + " (ground control's last view)"}


def formation_check(label, ev):
    rows = st.formation_rows()
    start, end = ev.get(f"{label}_following"), ev.get(f"{label}_land")
    limit = st.FORMATION_LIMIT_M[label]
    if start is None or end is None:
        return {"key": "formation", "pass": False, "detail": "nothing to measure (no formation, or no landing recorded)"}, {}
    stats, ok, parts = {}, True, []
    for i in st.FOLLOWERS:
        vals = [e for d, t, how, e in rows if d == i and how == label and start + st.WARMUP_S <= t < end]
        if len(vals) < 5:
            ok = False
            parts.append(f"drone{i}: only {len(vals)} samples")
            continue
        s = {"n": len(vals), "median": statistics.median(vals), "p95": st.p95(vals), "max": max(vals)}
        stats[i] = s
        ok = ok and s["median"] <= limit
        parts.append(f"drone{i} typical {s['median']:.1f} m (worst {s['max']:.1f} m)")
    return {"key": "formation", "pass": ok,
            "detail": "; ".join(parts) + f"; limit {limit:.0f} m typical, judged while flying the route"}, stats


def since(ev, name):
    """Seconds from the mission start to an event, or None."""
    return ev[name] - ev["mission_start"] if ev.get(name) and ev.get("mission_start") else None


def cmd_report(test_dir):
    ev = st.events(test_dir)
    label = ev.get("label", "radio")
    computed = ("formation", "gcs:tracked", "gcs:landed")
    results = [dict(r, key=norm(r["key"])) for r in st.read_json(os.path.join(test_dir, "results.json"), [])
               if norm(r["key"]) not in computed and r["detail"] != "did not run"]
    rows = track_rows(test_dir)
    form, form_stats = formation_check(label, ev)
    tracked, gcs_stats = tracking_check(ev, rows, label)
    landed = landed_check(rows) if rows and ev.get("mission_start") else \
        {"key": "gcs:landed", "pass": False, "detail": "nothing to measure (the mission did not start)"}
    results += [form, tracked, landed]
    have = {r["key"] for r in results}
    results += [{"key": k, "pass": False, "detail": "did not run"} for k in ORDER if k not in have]
    for r in results:
        r["test"] = TESTS.get(r["key"], r["key"])
    results.sort(key=lambda r: ORDER.index(r["key"]) if r["key"] in ORDER else len(ORDER))
    st.write_json(os.path.join(test_dir, "results.json"), results)

    # Evidence: this run's formation logs, the status files, and ground control's view.
    for sub, pattern in (("formation", "formation-drone*.csv"), ("status", "*.json")):
        os.makedirs(os.path.join(test_dir, sub), exist_ok=True)
        for p in glob.glob(os.path.join(st.STATUS_DIR, pattern)):
            shutil.copy(p, os.path.join(test_dir, sub))

    rc = st.read_json(os.path.join(test_dir, "radio-check.json"), {})
    secs = ev.get("capture_seconds") or 0
    metrics = {
        "stamp": os.path.basename(test_dir.rstrip("/")).replace("mission-test-", ""),
        "mission": ev.get("mission"), "label": label, "radio": ev.get("radio_type"),
        "attack": ev.get("attack"), "attack_at": ev.get("attack_at"),
        "passed": sum(r["pass"] for r in results), "checks": len(results),
        "results": {r["key"]: r["pass"] for r in results},
        "follow_s": since(ev, f"{label}_following"),
        "flight_s": since(ev, f"{label}_landed"),
        "formation": {str(i): s for i, s in form_stats.items()},
        "gcs": {str(i): s for i, s in gcs_stats.items()},
        "capture": {"seconds": secs, "udp_packets": rc.get("udp_packets"), "readable": rc.get("readable_packets"),
                    "signed": rc.get("signed_frames"),
                    "links": {n: {"packets": L["packets"], "per_s": round(L["packets"] / secs, 1) if secs else None,
                                  "types": L["types"]} for n, L in rc.get("links", {}).items()}},
    }
    st.write_json(os.path.join(test_dir, "metrics.json"), metrics)

    stamp = metrics["stamp"]
    failed = [r for r in results if not r["pass"]]
    lines = [f"Full-mission test, {stamp} UTC", *(f"{'PASS' if r['pass'] else 'FAIL'}  {r['test']}" for r in results)]
    with open(os.path.join(test_dir, "results.txt"), "w") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(test_dir, "report.md"), "w") as f:
        f.write(markdown(metrics, ev, results))

    print("\n================ RESULTS ================")
    for r in results:
        print(f"{'PASS' if r['pass'] else 'FAIL'}  {r['test']}")
    print(f"\n{len(results) - len(failed)} of {len(results)} passed", flush=True)
    return 1 if failed else 0


def markdown(m, ev, results):
    radio = {"ns3": "UAVLnQ's ns-3 Wi-Fi mesh (air container)", "direct": "direct over the Docker network"}.get(
        m.get("radio"), str(m.get("radio")))
    out = [f"# Full-mission test, {m['stamp']} UTC", "",
           f"- **Mission:** `{m.get('mission')}`, followers find the leader by {m['label']}",
           f"- **Radio between the drones:** {radio}",
           f"- **Result:** {m['passed']} of {m['checks']} checks passed",
           "", "## Results", "", "| Result | Check | Detail |", "|---|---|---|"]
    out += [f"| {'PASS' if r['pass'] else '**FAIL**'} | {r['test']} | {r['detail']} |" for r in results]
    out += ["", "## What ground control saw (from takeoff to landing)", "",
            "| Drone | Updates | Longest gap (s) | Highest (m) | Battery | Modes |", "|---|---:|---:|---:|---|---|"]
    for i, s in sorted(m["gcs"].items(), key=lambda kv: int(kv[0])):
        bat = f"{s['battery_start']:.0f}% → {s['battery_end']:.0f}%" if s.get("battery_start") is not None else "-"
        gap = f"{s['max_gap_s']:.1f}" if s.get("max_gap_s") is not None else "-"
        alt = f"{s['max_alt_m']:.1f}" if s.get("max_alt_m") is not None else "-"
        out.append(f"| drone{i} | {s['samples']} | {gap} | {alt} | {bat} | {' → '.join(s['modes'])} |")
    if m["formation"]:
        out += ["", "## Formation error (metres from each follower's spot in the V)", "",
                "| Drone | Typical | 95% of the time under | Worst |", "|---|---:|---:|---:|"]
        out += [f"| drone{i} | {s['median']:.1f} | {s['p95']:.1f} | {s['max']:.1f} |" for i, s in m["formation"].items()]
    cap = m["capture"]
    if cap.get("links"):
        out += ["", f"## Network capture ({cap['seconds']:.0f} s while flying)", "",
                f"{cap['readable']} of {cap['udp_packets']} packets were plain MAVLink; {cap['signed']} signed. "
                "Full report: `radio-check.md`.", "",
                "| Link | Packets | Per second | Main messages |", "|---|---:|---:|---|"]
        for n, L in cap["links"].items():
            top = ", ".join(f"{t} {c}" for t, c in sorted(L["types"].items(), key=lambda kv: -kv[1])[:4])
            out.append(f"| {n} | {L['packets']} | {L['per_s']} | {top} |")
    t0 = ev.get("clean") or min((v for v in ev.values() if isinstance(v, (int, float)) and v > 1e9), default=0)
    out += ["", "## Timeline", "", "| Seconds from start | Event |", "|---|---|"]
    for name, t in sorted(((k, v) for k, v in ev.items() if isinstance(v, (int, float)) and v > 1e9), key=lambda kv: kv[1]):
        out.append(f"| {t - t0:.0f} | {name.replace('_', ' ')} |")
    out += ["", "## Files", "", "- `results.txt`: the PASS/FAIL lines", "- `metrics.json`: the numbers, used by `summary`",
            "- `gcs-track.csv`: ground control's view of every drone, once a second, takeoff to landing",
            "- `capture.pcap`, `radio-check.md`, `radio-check.json`: the network capture and its check",
            "- `formation/`, `status/`: formation logs and status files at the end of the run", ""]
    return "\n".join(out)


# ---------------------------------------------------------------- several runs: the baseline
def spread(values):
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return {"runs": len(vals), "min": min(vals), "median": statistics.median(vals), "max": max(vals)}


def cmd_summary(results_dir):
    runs = []
    for p in sorted(glob.glob(os.path.join(results_dir, "mission-test-*", "metrics.json"))):
        m = st.read_json(p, None)
        if m:
            runs.append(m)
    if not runs:
        print(f"No runs found in {results_dir}. Run: bash network/mission_test.sh", file=sys.stderr)
        return 1
    # The baseline is the normal range of a clean flight: only runs with no attack that passed every check.
    clean = [m for m in runs if m["passed"] == m["checks"] and not m.get("attack")]
    rows = []

    def add(name, unit, values):
        s = spread(values)
        if s:
            rows.append((name, unit, s))

    add("Time to get into formation", "s", [m.get("follow_s") for m in clean])
    add("Flight time, takeoff to landing", "s", [m.get("flight_s") for m in clean])
    for i in sorted({k for m in clean for k in m["formation"]}, key=int):
        add(f"drone{i} formation error, typical", "m", [m["formation"].get(i, {}).get("median") for m in clean])
        add(f"drone{i} formation error, worst", "m", [m["formation"].get(i, {}).get("max") for m in clean])
    for i in sorted({k for m in clean for k in m["gcs"]}, key=int):
        add(f"drone{i} longest gap at ground control", "s", [m["gcs"].get(i, {}).get("max_gap_s") for m in clean])
    for n in sorted({n for m in clean for n in m["capture"]["links"]}):
        add(f"{n}", "packets/s", [m["capture"]["links"].get(n, {}).get("per_s") for m in clean])
    add("Signed MAVLink frames", "per run", [m["capture"].get("signed") for m in clean])
    # Radio quality from the radio's own logs (managed runs, experiment_metrics.py): loss, latency, jitter, size.
    extra = {}
    for m in clean:
        for x in m.get("extra_measures") or []:
            extra.setdefault((x["name"], x["unit"]), []).append(x["value"])
    for (name, unit), values in sorted(extra.items()):
        add(name, unit, values)
    # Every MAVLink message type seen on the radio in a clean run; anything else is "unexpected" (#108).
    radio_types = sorted({t for m in clean for n, L in m["capture"]["links"].items() if n.startswith("radio:")
                          for t in (L.get("types") or {})})

    out = ["# Baseline: full-mission test, no attacks", "",
           f"{len(runs)} runs saved, {len(clean)} clean (no attack, every check passed). The numbers below come "
           "from the clean runs only; an attack run is compared against these ranges.", "",
           "| Run (UTC) | Mission | Radio | Attack | Checks passed |", "|---|---|---|---|---|"]
    out += [f"| {m['stamp']} | {m.get('mission')} | {m.get('radio')} | {m.get('attack') or 'none'} | "
            f"{m['passed']} of {m['checks']} |" for m in runs]
    out += ["", "## Normal ranges", "", "| Measure | Unit | Runs | Min | Median | Max |", "|---|---|---:|---:|---:|---:|"]
    out += [f"| {n} | {u} | {s['runs']} | {s['min']:.1f} | {s['median']:.1f} | {s['max']:.1f} |" for n, u, s in rows]
    out.append("")
    with open(os.path.join(results_dir, "baseline.md"), "w") as f:
        f.write("\n".join(out))
    st.write_json(os.path.join(results_dir, "baseline.json"),
                  {"runs": [m["stamp"] for m in runs], "clean_runs": [m["stamp"] for m in clean],
                   "ranges": {f"{n} ({u})": s for n, u, s in rows}, "radio_types": radio_types})
    print("\n".join(out))
    print(f"Saved: {os.path.join(results_dir, 'baseline.md')}")
    return 0


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    cmd, target, rest = argv[1], argv[2], argv[3:]
    if cmd == "summary":
        return cmd_summary(target)
    if cmd == "clean":
        return st.cmd_clean(target)
    if not os.path.isdir(target):
        print(f"{target} does not exist; run the whole test with: bash network/mission_test.sh", file=sys.stderr)
        return 2
    steps = {"ready": st.cmd_ready, "gcs-ground": cmd_gcs_ground, "track": cmd_track, "follow": st.cmd_follow,
             "fly": cmd_fly, "capture": cmd_capture, "landed": st.cmd_landed, "report": cmd_report}
    if cmd == "mark":
        st.mark(target, rest[0], float(rest[1]) if len(rest) > 1 and rest[1].replace(".", "", 1).isdigit() else None)
        return 0
    if cmd == "set":  # store a text value in events.json (the mission name, the radio)
        ev = st.events(target)
        ev[rest[0]] = rest[1]
        st.write_json(os.path.join(target, "events.json"), ev)
        return 0
    if cmd == "fail":
        return st.record(target, rest[0], False, " ".join(rest[1:]))
    if cmd in steps:
        return steps[cmd](target, *rest)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
