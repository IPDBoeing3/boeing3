#!/usr/bin/env python3
"""Helper for network/swarm_test.sh, the automatic follow test. It runs inside the ground control
container (the `clean` step runs in a one-off container before the swarm starts).

  swarm_test.py clean     TEST_DIR                      archive the last run's files, so this run starts clean
  swarm_test.py ready     TEST_DIR N TIMEOUT            wait until N drones are on the ground with GPS
  swarm_test.py mark      TEST_DIR EVENT                record when something happened (all times use one clock)
  swarm_test.py follow    TEST_DIR radio|sensor TIMEOUT wait until every follower is FOLLOWING
  swarm_test.py after-cut TEST_DIR radio|sensor         watch the followers after the leader's radio is cut
  swarm_test.py landed    TEST_DIR radio|sensor TIMEOUT wait until the mission is over and every drone is down
  swarm_test.py fail      TEST_DIR KEY DETAIL           record a failure found by the shell script
  swarm_test.py report    TEST_DIR                      write report.md, results.txt and formation.png

What "following" means comes from network/swarm_link.py: each follower writes its flight state to
/data/network/droneN.json once a second, and while FOLLOWING it logs its formation error (metres from
its spot in the V, measured against the leader's TRUE position) to /data/network/formation-droneN-*.csv.
"""
import csv
import glob
import json
import os
import shutil
import statistics
import sys
import time

DATA = os.environ.get("DATA_DIR", "/data")
STATUS_DIR = os.path.join(DATA, "network")
WORLD_DIR = os.path.join(DATA, "world")
LOST_AFTER = 5.0
LEADER = int(os.environ.get("LEADER_ID", "1"))
DRONES = int(os.environ.get("TEST_DRONES", "3"))
FOLLOWERS = [i for i in range(1, DRONES + 1) if i != LEADER]
FLYING = ("TAKEOFF", "FORM_UP", "MISSION", "START_FOLLOW", "FOLLOWING", "RETURNING")

# PASS limits. The formation limit is for the TYPICAL error (the median), because the error always
# spikes for a few seconds when the leader turns a corner; the worst value is reported but not judged.
# A follower that has stopped following drifts 30-50 m off within seconds, so these limits separate
# "following" from "not following" with room to spare. The sensor limit is higher because the sensor is noisy
# and lags at corners (network/README.md: radio 0.5-6 m, sensor 4-8 m).
WARMUP_S = float(os.environ.get("WARMUP_S", "10"))         # first seconds of following, still settling in
FORMATION_LIMIT_M = {"radio": float(os.environ.get("RADIO_LIMIT_M", "8")),
                     "sensor": float(os.environ.get("SENSOR_LIMIT_M", "15"))}
LEAVE_WITHIN_S = float(os.environ.get("LEAVE_WITHIN_S", "20"))  # radio: swarm_link.py gives up after 10 s of silence
STAY_FOR_S = float(os.environ.get("STAY_FOR_S", "20"))          # sensor: must still be following this long after the cut

MISSION_NAME = {"radio": "Radio mission", "sensor": "Sensor mission"}
TESTS = {
    "clean": "Run starts clean",
    "ready": "3 drones on the ground with GPS",
    "radio:follow": "Radio mission: followers get into formation",
    "radio:formation": "Radio mission: followers hold the formation",
    "radio:cut": "Radio mission: followers go home when the leader's radio is cut",
    "radio:landed": "Radio mission: every drone lands",
    "sensor:follow": "Sensor mission: followers get into formation",
    "sensor:formation": "Sensor mission: followers hold the formation",
    "sensor:cut": "Sensor mission: followers keep following with the leader's radio cut",
    "sensor:landed": "Sensor mission: every drone lands",
}


# ---------------------------------------------------------------- small helpers
def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, doc):
    with open(path + ".tmp", "w") as f:
        json.dump(doc, f, indent=2)
    os.replace(path + ".tmp", path)


def drone(i, now):
    """Drone i's own status file, or None if that drone is not running."""
    doc = read_json(os.path.join(STATUS_DIR, f"drone{i}.json"), None)
    return doc if doc and now - doc.get("updated", 0) <= LOST_AFTER else None


def describe(i, doc):
    if doc is None:
        return f"drone{i} not running"
    note = f" ({doc['flight_note']})" if doc.get("flight_note") else ""
    return f"drone{i} {doc.get('flight')}{note}"


def names(ids):
    ids = [f"drone{i}" for i in ids]
    return ids[0] if len(ids) == 1 else ", ".join(ids[:-1]) + " and " + ids[-1]


def events(test_dir):
    return read_json(os.path.join(test_dir, "events.json"), {})


def mark(test_dir, event, when=None):
    ev = events(test_dir)
    ev[event] = when if when is not None else time.time()
    write_json(os.path.join(test_dir, "events.json"), ev)


def record(test_dir, key, ok, detail):
    results = read_json(os.path.join(test_dir, "results.json"), [])
    results.append({"key": key, "test": TESTS.get(key, key), "pass": bool(ok), "detail": detail})
    write_json(os.path.join(test_dir, "results.json"), results)
    print(f"{'PASS' if ok else 'FAIL'}  {TESTS.get(key, key)}: {detail}", flush=True)
    return 0 if ok else 1


# ---------------------------------------------------------------- steps
def cmd_clean(test_dir):
    """Backlog 2.2.5: move everything the last run left behind into an archive folder.

    That covers the status files, the formation logs, the mission file, the simulator's world
    positions and each drone's folder, including eeprom.bin, where ArduPilot keeps parameters a
    mission changed. Without eeprom.bin, every drone starts from the default parameters again.
    """
    stamp = os.path.basename(test_dir.rstrip("/")).replace("swarm-test-", "")
    archive = os.path.join(DATA, "archive", f"before-{stamp}")
    sources = []
    for folder in (STATUS_DIR, WORLD_DIR):
        if os.path.isdir(folder):
            sources += [os.path.join(folder, n) for n in sorted(os.listdir(folder))]
    sources += sorted(p for p in glob.glob(os.path.join(DATA, "drone*")) if os.path.isdir(p))
    for src in sources:
        dst = os.path.join(archive, os.path.relpath(src, DATA))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
    os.makedirs(test_dir, exist_ok=True)
    mark(test_dir, "clean")
    left = (glob.glob(os.path.join(DATA, "drone*", "eeprom.bin")) + glob.glob(os.path.join(STATUS_DIR, "*.json"))
            + glob.glob(os.path.join(STATUS_DIR, "formation-*.csv")) + glob.glob(os.path.join(WORLD_DIR, "*.json")))
    if left:
        return record(test_dir, "clean", False, "still there: " + ", ".join(left))
    where = f"moved {len(sources)} files and folders to {archive}" if sources else "nothing to clear"
    return record(test_dir, "clean", True, f"{where}; every drone starts from default parameters")


def cmd_ready(test_dir, count, timeout):
    count, timeout = int(count), float(timeout)
    start = time.time()
    next_print = start + 15
    while True:
        now = time.time()
        docs = {i: drone(i, now) for i in range(1, count + 1)}
        ready = [i for i, d in docs.items() if d and d.get("autopilot") == "OK" and d.get("gps_fix", 0) >= 3
                 and d.get("flight") in ("IDLE", "LANDED")]
        if len(ready) == count:
            radio = (docs[LEADER] or {}).get("radio", "?")
            mark(test_dir, "ready", now)
            mark(test_dir, "radio_type", "ns3" if radio == "ns3" else radio)
            return record(test_dir, "ready", True, f"after {now - start:.0f} s")
        if now - start > timeout:
            return record(test_dir, "ready", False, f"after {timeout:.0f} s: " + "; ".join(
                f"drone{i} gps_fix={d.get('gps_fix')} autopilot={d.get('autopilot')}" if d else f"drone{i} not running"
                for i, d in docs.items()))
        if now >= next_print:
            print(f"  waiting for GPS: {len(ready)} of {count} drones ready", flush=True)
            next_print = now + 15
        time.sleep(1)


def cmd_follow(test_dir, label, timeout):
    timeout = float(timeout)
    start = events(test_dir).get(f"{label}_start", time.time())
    next_print = time.time() + 15
    while True:
        now = time.time()
        docs = {i: drone(i, now) for i in FOLLOWERS}
        if all(d and d.get("flight") == "FOLLOWING" for d in docs.values()):
            mark(test_dir, f"{label}_following", now)
            return record(test_dir, f"{label}:follow", True,
                          f"{names(FOLLOWERS)} following the leader {now - start:.0f} s after the mission started")
        gave_up = [i for i, d in docs.items() if d and d.get("flight") in ("RETURNING", "LANDED") and now - start > 10]
        if gave_up or now - start > timeout:
            why = "gave up" if gave_up else f"not following after {timeout:.0f} s"
            return record(test_dir, f"{label}:follow", False,
                          f"{why}: " + "; ".join(describe(i, d) for i, d in docs.items()))
        if now >= next_print:
            print("  " + "; ".join(describe(i, d) for i, d in docs.items()), flush=True)
            next_print = now + 15
        time.sleep(1)


def cmd_after_cut(test_dir, label):
    """Radio mission: the followers must notice the leader is silent and fly home.
    Sensor mission: the followers must keep following, because they never needed the radio."""
    seconds = LEAVE_WITHIN_S if label == "radio" else STAY_FOR_S
    cut = events(test_dir)[f"{label}_cut"]
    left, notes, leader_flight = {}, {}, None
    while True:
        now = time.time()
        for i in FOLLOWERS:
            d = drone(i, now)
            flight = d.get("flight") if d else "GONE"
            note = (d or {}).get("flight_note", "")
            if i not in left and flight != "FOLLOWING":
                left[i] = (now - cut, flight, note)
                mark(test_dir, f"{label}_left_drone{i}", now)
            elif flight == "FOLLOWING":
                notes[i] = note
        leader = drone(LEADER, now)
        leader_flight = leader.get("flight") if leader else "GONE"
        if (label == "radio" and len(left) == len(FOLLOWERS)) or now - cut > seconds:
            break
        time.sleep(0.5)
    mark(test_dir, f"{label}_cut_end", now)
    leader_text = ("the leader kept flying its route alone" if leader_flight in FLYING
                   else f"the leader was {leader_flight}")
    if label == "radio":
        ok = len(left) == len(FOLLOWERS) and all("lost the leader" in n for _, _, n in left.values())
        parts = [f"drone{i} {'flew home' if f == 'RETURNING' else f} {t:.0f} s after the cut ({n})"
                 for i, (t, f, n) in sorted(left.items())]
        stayed = [i for i in FOLLOWERS if i not in left]
        if stayed:
            parts.append(f"{names(stayed)} still following after {seconds:.0f} s")
        return record(test_dir, "radio:cut", ok, "; ".join(parts) + f"; {leader_text}")
    if left:
        return record(test_dir, "sensor:cut", False, "; ".join(
            f"drone{i} stopped following {t:.0f} s after the cut: {f} ({n})" for i, (t, f, n) in sorted(left.items())))
    sample = notes.get(FOLLOWERS[0], "")
    return record(test_dir, "sensor:cut", True,
                  f"{names(FOLLOWERS)} still following {seconds:.0f} s after the cut ({sample})")


def cmd_landed(test_dir, label, timeout):
    timeout = float(timeout)
    start = time.time()
    while True:
        now = time.time()
        mission = read_json(os.path.join(STATUS_DIR, "mission.json"), {})
        docs = {i: drone(i, now) for i in range(1, DRONES + 1)}
        down = [i for i, d in docs.items() if d and d.get("flight") in ("IDLE", "LANDED") and not d.get("armed")]
        if not mission.get("active") and len(down) == DRONES:
            mark(test_dir, f"{label}_landed", now)
            return record(test_dir, f"{label}:landed", True, f"all {DRONES} drones down {now - start:.0f} s after landing was ordered")
        if now - start > timeout:
            return record(test_dir, f"{label}:landed", False,
                          f"after {timeout:.0f} s: " + "; ".join(describe(i, d) for i, d in docs.items()))
        time.sleep(2)


# ---------------------------------------------------------------- the report
def formation_rows():
    """Every formation-error sample this run: drone, time, how it follows, error in metres."""
    rows = []
    for path in sorted(glob.glob(os.path.join(STATUS_DIR, "formation-drone*.csv"))):
        sysid = int(os.path.basename(path).split("-")[1].replace("drone", ""))
        with open(path) as f:
            for r in csv.DictReader(f):
                try:
                    rows.append((sysid, float(r["time"]), r["follow_by"], float(r["formation_error_m"])))
                except (KeyError, TypeError, ValueError):
                    continue
    return rows


def p95(values):
    return sorted(values)[max(0, int(round(0.95 * len(values))) - 1)]


def formation_check(label, ev, rows):
    """Typical (median) formation error per follower while it follows normally, from settling in until:

    Radio: the leader's radio is cut (after that, losing the leader is the point of the test).
    Sensor: landing is ordered, so before AND after the cut, because cutting the radio must not change
    anything for a sensor follower. The longer window also spans several corners, which keeps the
    typical value steady.
    If the cut never happened (a step failed), both are measured until landing."""
    start, land = ev.get(f"{label}_following"), ev.get(f"{label}_land")
    cut = ev.get(f"{label}_cut") if ev.get(f"{label}_cut_end") is not None else None  # None: the cut failed or never ran
    if label == "radio" and cut is not None:
        end, span = cut, "measured before the radio cut"
    elif cut is not None:
        end, span = land or ev.get(f"{label}_cut_end"), "measured before and after the radio cut"
    else:
        end = land or ev.get(f"{label}_landed") or ev.get(f"{label}_cut")
        span = "measured until landing (the radio cut did not happen)"
    limit = FORMATION_LIMIT_M[label]
    if start is None or end is None:
        why = "the followers never got into formation" if start is None else "no end of the mission was recorded"
        return {"key": f"{label}:formation", "test": TESTS[f"{label}:formation"], "pass": False,
                "detail": f"nothing to measure ({why})"}, {}
    stats, ok, parts = {}, True, []
    for i in FOLLOWERS:
        vals = [e for d, t, how, e in rows if d == i and how == label and start + WARMUP_S <= t < end]
        if len(vals) < 5:
            ok = False
            parts.append(f"drone{i}: only {len(vals)} samples")
            continue
        s = {"n": len(vals), "median": statistics.median(vals), "p95": p95(vals), "max": max(vals)}
        stats[i] = s
        ok = ok and s["median"] <= limit
        parts.append(f"drone{i} typical {s['median']:.1f} m (worst {s['max']:.1f} m)")
    return {"key": f"{label}:formation", "test": TESTS[f"{label}:formation"], "pass": ok,
            "detail": "; ".join(parts) + f"; {span}; limit {limit:.0f} m typical"}, stats


def after_cut_stats(label, ev, rows):
    cut, end = ev.get(f"{label}_cut"), ev.get(f"{label}_cut_end")
    out = {}
    if cut is None or end is None:
        return out
    for i in FOLLOWERS:
        vals = [e for d, t, how, e in rows if d == i and how == label and cut <= t <= end]
        if vals:
            out[i] = {"n": len(vals), "median": statistics.median(vals), "max": max(vals)}
    return out


def draw_chart(path, ev, rows):
    """Formation error around the moment the leader's radio was cut, one panel per mission."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    surface, ink, ink2, grid = "#fcfcfb", "#0b0b0b", "#52514e", "#e6e5e0"
    series = {FOLLOWERS[0]: "#2a78d6"}
    if len(FOLLOWERS) > 1:
        series[FOLLOWERS[1]] = "#eb6834"
    plt.rcParams.update({"font.size": 11, "text.color": ink, "axes.labelcolor": ink2,
                         "xtick.color": ink2, "ytick.color": ink2, "axes.edgecolor": grid})
    fig, axes = plt.subplots(2, 1, figsize=(10, 7.5), sharex=True, facecolor=surface)
    titles = {"radio": "Radio mission: followers steer by the leader's broadcast position",
              "sensor": "Sensor mission: followers measure where the leader is themselves"}
    for ax, label in zip(axes, ("radio", "sensor")):
        ax.set_facecolor(surface)
        ax.grid(axis="y", color=grid, linewidth=0.8)
        ax.set_axisbelow(True)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.set_title(titles[label], loc="left", fontsize=12, color=ink)
        ax.set_ylabel("Formation error (m)")
        cut = ev.get(f"{label}_cut")
        if cut is None:
            ax.text(0.5, 0.5, "no radio cut in this run", transform=ax.transAxes, ha="center", color=ink2)
            continue
        start = ev.get(f"{label}_following", cut - 40)
        ax.axvspan(start - cut - 1, start - cut + WARMUP_S, color=grid, alpha=0.6, linewidth=0)
        ax.annotate("settling in\n(not judged)", xy=(start - cut + WARMUP_S / 2, 1), xycoords=("data", "axes fraction"),
                    xytext=(0, -26), textcoords="offset points", ha="center", color=ink2, fontsize=9)
        for i in FOLLOWERS:
            pts = sorted((t - cut, e) for d, t, how, e in rows if d == i and how == label and start - 1 <= t <= cut + 30)
            if not pts:
                continue
            xs, ys = zip(*pts)
            ax.plot(xs, ys, color=series.get(i, ink2), linewidth=2, label=f"drone{i}", solid_capstyle="round")
            left = ev.get(f"{label}_left_drone{i}")
            if left is not None and label == "radio":
                ax.plot([xs[-1]], [ys[-1]], marker="o", markersize=8, color=series.get(i, ink2),
                        markeredgecolor=surface, markeredgewidth=2)
        ax.axvline(0, color=ink2, linewidth=1.2, linestyle=(0, (4, 3)))
        cut_text = "leader's radio cut" if ev.get(f"{label}_cut_end") is not None else "radio cut FAILED (see report)"
        ax.annotate(cut_text, xy=(0, 1), xycoords=("data", "axes fraction"), xytext=(6, -14),
                    textcoords="offset points", color=ink2, fontsize=10)
        limit = FORMATION_LIMIT_M[label]
        ax.axhline(limit, color=ink2, linewidth=0.8, linestyle=":")
        ax.annotate(f"PASS limit {limit:.0f} m (typical)", xy=(0, limit), xycoords=("axes fraction", "data"),
                    xytext=(4, 4), textcoords="offset points", color=ink2, fontsize=9)
        if label == "radio":
            ax.annotate("dot: the follower gives up and flies home", xy=(1, 0), xycoords="axes fraction",
                        xytext=(-4, 6), textcoords="offset points", ha="right", color=ink2, fontsize=9)
        ax.set_ylim(bottom=0)
    handles, labels = axes[0].get_legend_handles_labels()
    if not handles:
        handles, labels = axes[1].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper right", ncol=len(handles) or 1, frameon=False)
    axes[-1].set_xlabel("Seconds from the moment the leader's radio was cut")
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    fig.savefig(path, dpi=120, facecolor=surface)
    plt.close(fig)


def cmd_report(test_dir):
    ev = events(test_dir)
    # Keep only what the steps recorded, so the report can be run again on the same test folder.
    results = [r for r in read_json(os.path.join(test_dir, "results.json"), [])
               if not r["key"].endswith(":formation") and r["detail"] != "did not run"]
    rows = formation_rows()
    stats, after = {}, {}
    for label in ("radio", "sensor"):
        check, stats[label] = formation_check(label, ev, rows)
        after[label] = after_cut_stats(label, ev, rows)
        # Put the formation result straight after "followers get into formation".
        pos = next((n + 1 for n, r in enumerate(results) if r["key"] == f"{label}:follow"), len(results))
        results.insert(pos, check)
    expected = [k for k in TESTS if k not in {r["key"] for r in results}]
    for k in expected:
        results.append({"key": k, "test": TESTS[k], "pass": False, "detail": "did not run"})
    order = list(TESTS)
    results.sort(key=lambda r: order.index(r["key"]) if r["key"] in order else len(order))
    write_json(os.path.join(test_dir, "results.json"), results)

    # Evidence: this run's formation logs and the status files as they are now.
    for sub, pattern in (("formation", "formation-drone*.csv"), ("status", "*.json")):
        os.makedirs(os.path.join(test_dir, sub), exist_ok=True)
        for p in glob.glob(os.path.join(STATUS_DIR, pattern)):
            shutil.copy(p, os.path.join(test_dir, sub))
    try:
        draw_chart(os.path.join(test_dir, "formation.png"), ev, rows)
        chart = "formation.png"
    except Exception as exc:  # the test result must not depend on the chart
        chart = None
        print(f"(could not draw the chart: {exc})", flush=True)

    stamp = os.path.basename(test_dir.rstrip("/")).replace("swarm-test-", "")
    failed = [r for r in results if not r["pass"]]
    lines = [f"Swarm follow test, {stamp} UTC", *(f"{'PASS' if r['pass'] else 'FAIL'}  {r['test']}" for r in results)]
    with open(os.path.join(test_dir, "results.txt"), "w") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(test_dir, "report.md"), "w") as f:
        f.write(markdown(stamp, ev, results, stats, after, chart))

    print("\n================ RESULTS ================")
    for r in results:
        print(f"{'PASS' if r['pass'] else 'FAIL'}  {r['test']}")
    print(f"\n{len(results) - len(failed)} of {len(results)} passed", flush=True)
    return 1 if failed else 0


def markdown(stamp, ev, results, stats, after, chart):
    def tag(name):
        try:
            return open(f"/opt/ardupilot/.boeing3-ardupilot-{name}").read().strip()
        except OSError:
            return "?"
    radio = {"ns3": "UAVLnQ's ns-3 Wi-Fi mesh (air container)", "direct": "direct over the Docker network"}.get(
        ev.get("radio_type"), str(ev.get("radio_type", "?")))
    t0 = ev.get("clean") or min((v for v in ev.values() if isinstance(v, (int, float))), default=0)
    out = [f"# Swarm follow test, {stamp} UTC", "",
           f"- **Radio between the drones:** {radio}",
           f"- **ArduPilot:** {tag('tag')} (commit {tag('commit')[:12]})",
           f"- **Limits:** typical formation error at most {FORMATION_LIMIT_M['radio']:.0f} m (radio) and "
           f"{FORMATION_LIMIT_M['sensor']:.0f} m (sensor), measured after a {WARMUP_S:.0f} s settling-in period; "
           f"after the leader's radio is cut, radio followers must give up within {LEAVE_WITHIN_S:.0f} s and "
           f"sensor followers must still be following {STAY_FOR_S:.0f} s later.",
           "", "## Results", "", "| Result | Test | Detail |", "|---|---|---|"]
    out += [f"| {'PASS' if r['pass'] else '**FAIL**'} | {r['test']} | {r['detail']} |" for r in results]
    out += ["", "## Formation error (metres from each follower's spot in the V)", "",
            "| Mission | Drone | Judged window: typical | 95% of the time under | worst | After the cut: typical | worst |",
            "|---|---|---|---|---|---|---|"]
    for label in ("radio", "sensor"):
        for i in FOLLOWERS:
            b, a = stats.get(label, {}).get(i), after.get(label, {}).get(i)
            if not b and not a:
                continue
            fmt = lambda s, k: f"{s[k]:.1f}" if s else "-"
            out.append(f"| {MISSION_NAME[label]} | drone{i} | {fmt(b, 'median')} | {fmt(b, 'p95')} | {fmt(b, 'max')} | "
                       f"{fmt(a, 'median')} | {fmt(a, 'max')} |")
    out += ["", "The judged window is the time the followers follow normally: before the radio cut for the radio "
            "mission, and before and after it for the sensor mission. After the cut in the radio mission, a "
            "follower logs only until it gives up and flies home.", ""]
    if chart:
        out += [f"![Formation error around the radio cut]({chart})", ""]
    out += ["## Timeline", "", "| Seconds from start | Event |", "|---|---|"]
    for name, t in sorted(((k, v) for k, v in ev.items() if isinstance(v, (int, float))), key=lambda kv: kv[1]):
        out.append(f"| {t - t0:.0f} | {name.replace('_', ' ')} |")
    out += ["", "## Files", "", "- `results.txt`: the PASS/FAIL lines",
            "- `formation/`: each follower's formation-error log (one row per second while FOLLOWING)",
            "- `status/`: every drone's and ground control's status file at the end of the run",
            "- `events.json`: when each step happened (seconds since 1970, one clock for every container)", ""]
    return "\n".join(out)


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    cmd, test_dir, rest = argv[1], argv[2], argv[3:]
    if cmd == "clean":
        return cmd_clean(test_dir)
    if not os.path.isdir(test_dir):
        print(f"{test_dir} does not exist; run the whole test with: bash network/swarm_test.sh", file=sys.stderr)
        return 2
    if cmd == "ready":
        return cmd_ready(test_dir, *rest)
    if cmd == "mark":
        mark(test_dir, rest[0])
        return 0
    if cmd == "follow":
        return cmd_follow(test_dir, *rest)
    if cmd == "after-cut":
        return cmd_after_cut(test_dir, *rest)
    if cmd == "landed":
        return cmd_landed(test_dir, *rest)
    if cmd == "fail":
        return record(test_dir, rest[0], False, " ".join(rest[1:]))
    if cmd == "report":
        return cmd_report(test_dir)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
