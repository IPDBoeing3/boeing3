#!/usr/bin/env python3
"""Flag a run's measurements that fall outside the clean baseline's normal ranges (deterministic, no AI).

    check_baseline.py TEST_DIR [BASELINE_JSON]

Reads the run's metrics.json (and radio-check.json for the system IDs seen on the radio), compares
each measure with the matching range in baseline.json, and writes in TEST_DIR:
    baseline-check.json   every measure: value, baseline range, in/out
    baseline-check.md     the same, human-readable, with a verdict

A measure is flagged when its value is outside [min, max] seen across the clean baseline runs.
Ground-control and QGroundControl packet rates vary a lot between clean runs, so they are listed
but kept out of the headline verdict; the radio rates, formation error, gaps and signed-frame count
are the reliable ones. Attack signatures are also checked straight from the run:
  - a drone switching to RTL before ground control ordered the landing (forced return-to-launch)
  - radio frames claiming system IDs that are not swarm drones (heartbeat flood or spoofing)
  - radio frames transmitted by a radio that is not a swarm drone, and frames whose claimed ID differs
    from the radio that sent them (from radio_check.py's reading of the receive-gated radio's envelopes)

BASELINE_JSON defaults to baseline.json next to TEST_DIR's parent (where `mission_test.sh summary`
writes it). Exit code is 1 when the run looks anomalous, 0 when it looks clean.
"""
import collections
import csv
import json
import os
import sys


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def drones_in(m):
    ids = {int(i) for i in m.get("gcs", {})} | {int(i) for i in m.get("formation", {})}
    return max(ids) if ids else 0


def run_measures(m):
    """The same measures mission_test.py's `summary` builds the baseline from, for one run."""
    out = []

    def add(name, unit, value):
        if value is not None:
            out.append((name, unit, value))

    add("Time to get into formation", "s", m.get("follow_s"))
    add("Flight time, takeoff to landing", "s", m.get("flight_s"))
    for i in sorted(m.get("formation", {}), key=int):
        add(f"drone{i} formation error, typical", "m", m["formation"][i].get("median"))
        add(f"drone{i} formation error, worst", "m", m["formation"][i].get("max"))
    for i in sorted(m.get("gcs", {}), key=int):
        add(f"drone{i} longest gap at ground control", "s", m["gcs"][i].get("max_gap_s"))
    links = (m.get("capture", {}) or {}).get("links", {}) or {}
    for n in sorted(links):
        add(n, "packets/s", links[n].get("per_s"))
    add("Signed MAVLink frames", "per run", (m.get("capture", {}) or {}).get("signed"))
    return out


def is_noisy(name):
    return "ground control" in name or "QGroundControl" in name


MARGIN = float(os.environ.get("BASELINE_MARGIN", "0.15"))


def compare(m, ranges):
    """A measure is OUT when it leaves the clean runs' [min, max] by more than MARGIN x their median.

    A baseline of a few runs under-states normal variation, so a small tolerance stops a clean run that is
    just outside the few values seen so far from being called an anomaly. Counts that are zero in every clean
    run (signed frames) get no tolerance: any appearance is flagged.
    """
    rows = []
    for name, unit, value in run_measures(m):
        rng = ranges.get(f"{name} ({unit})")
        row = {"measure": name, "unit": unit, "value": value, "noisy": is_noisy(name)}
        if not rng:
            row["status"] = "no baseline"
        else:
            pad = MARGIN * abs(rng.get("median", 0) or 0)
            row["min"], row["max"] = rng["min"], rng["max"]
            row["low"], row["high"] = round(rng["min"] - pad, 3), round(rng["max"] + pad, 3)
            row["status"] = "OUT" if (value < row["low"] or value > row["high"]) else "ok"
        rows.append(row)
    return rows


def early_rtl(m, test_dir):
    """Drones that switched to RTL before ground control's landing order, with how many seconds early.

    Every mission ends with the drones flying home, so RTL by itself is normal; RTL *before* the landing
    order is not. Uses ground control's timestamped view (gcs-track.csv) and the landing-order time
    (events.json). Returns (drones that went early, None), or ({}, reason) when the check cannot be made.
    """
    ev = read_json(os.path.join(test_dir, "events.json"), {}) or {}
    land_t = ev.get(f"{ev.get('label', 'radio')}_land")
    if not isinstance(land_t, (int, float)):
        return {}, "early-RTL check skipped: the landing-order time is not in this run's events.json"
    first = {}
    try:
        with open(os.path.join(test_dir, "gcs-track.csv")) as f:
            for r in csv.DictReader(f):
                if r.get("mode") == "RTL":
                    first.setdefault(r["sysid"], float(r["time"]))
    except (OSError, ValueError, KeyError):
        return {}, "early-RTL check skipped: no readable gcs-track.csv in this run"
    return {s: round(land_t - t, 1) for s, t in first.items() if t < land_t - 1.0}, None


def signatures(m, test_dir, drones):
    sig, notes = [], []
    early, skipped = early_rtl(m, test_dir)
    if skipped:
        notes.append(skipped)
    if early:
        who = ", ".join(f"drone{s} ({sec:.0f} s before the landing order)"
                        for s, sec in sorted(early.items(), key=lambda kv: int(kv[0])))
        sig.append(f"{who} switched to RTL before ground control ordered the landing "
                   "(forced return-to-launch signature)")
    if not os.path.isfile(os.path.join(test_dir, "radio-check.json")):
        notes.append("radio identity checks skipped: no radio-check.json in this run")
    rc = read_json(os.path.join(test_dir, "radio-check.json"), {}) or {}
    radio = {n: L for n, L in rc.get("links", {}).items() if n.startswith("radio:")}
    claimed = {int(s) for L in radio.values() for s in L.get("sysids", [])}
    unknown_claimed = sorted(s for s in claimed if not 1 <= s <= drones)
    if unknown_claimed:
        sig.append(f"radio frames claim system IDs {unknown_claimed}, which are not swarm drones "
                   "(heartbeat-flood or spoofing signature)")
    physical = collections.Counter()
    for L in radio.values():
        for s, n in (L.get("physical_senders") or {}).items():
            physical[int(s)] += n
    outsiders = {s: n for s, n in physical.items() if not 1 <= s <= drones}
    if outsiders:
        sig.append(f"{sum(outsiders.values())} radio frames were transmitted by a radio that is not one of the "
                   f"swarm's drones (radio {', '.join(str(s) for s in sorted(outsiders))})")
    mismatch = sum(L.get("identity_mismatch", 0) for L in radio.values())
    if mismatch:
        sig.append(f"{mismatch} radio frames claim a different drone ID than the radio that actually sent them "
                   "(identity spoofing)")
    return sig, notes


def d(v):
    return (f"{v:.2f}".rstrip("0").rstrip(".")) if isinstance(v, (int, float)) else str(v)


def markdown(res, noisy_out):
    out = [f"# Baseline check {res['run_id']}", "", f"**{res['verdict']}**", "",
           f"Compared against baseline runs: {', '.join(res['baseline_runs'] or [])}. A measure is flagged when it "
           f"leaves the normal range by more than {MARGIN:.0%} of its typical value.", ""]
    if res["attack_signatures"]:
        out += ["## Attack signatures seen", ""] + [f"- {s}" for s in res["attack_signatures"]] + [""]
    if res.get("notes"):
        out += [f"_Note: {n}._" for n in res["notes"]] + [""]
    out += ["## Every measure", "", "| Measure | Value | Normal range | Status |", "|---|---:|---|---|"]
    for r in res["measures"]:
        rng = f"{d(r['min'])}–{d(r['max'])} {r['unit']}" if "min" in r else "-"
        r = dict(r, value=d(r["value"]))
        tag = {"OUT": "**OUT**", "ok": "ok", "no baseline": "no baseline"}[r["status"]]
        if r["status"] == "OUT" and r["noisy"]:
            tag = "out (noisy, ignored)"
        out.append(f"| {r['measure']} | {r['value']} {r['unit']} | {rng} | {tag} |")
    if noisy_out:
        out += ["", "_Ground-control and QGroundControl rates vary between clean runs, so their being out of "
                "range is not treated as an anomaly._"]
    out.append("")
    return "\n".join(out)


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    test_dir = argv[1]
    m = read_json(os.path.join(test_dir, "metrics.json"))
    if not m:
        print(f"no metrics.json in {test_dir}", file=sys.stderr)
        return 1
    base_path = argv[2] if len(argv) > 2 else os.path.join(os.path.dirname(test_dir.rstrip("/")), "baseline.json")
    baseline = read_json(base_path)
    if not baseline:
        print(f"no baseline.json at {base_path}; build it with: bash network/mission_test.sh summary", file=sys.stderr)
        return 1
    ranges = baseline.get("ranges", {})
    drones = drones_in(m)
    rows = compare(m, ranges)
    sig, notes = signatures(m, test_dir, drones)
    out_reliable = [r for r in rows if r.get("status") == "OUT" and not r["noisy"]]
    noisy_out = [r for r in rows if r.get("status") == "OUT" and r["noisy"]]
    anomalous = bool(out_reliable or sig)
    if anomalous:
        parts = [f"{r['measure']} = {d(r['value'])} (normal {d(r['min'])}–{d(r['max'])} {r['unit']})"
                 for r in out_reliable]
        verdict = "ANOMALOUS: " + "; ".join(parts + sig)
    else:
        verdict = "Looks like a clean run (every reliable measure within the baseline)."
    result = {"run_id": m.get("stamp"), "baseline_runs": baseline.get("clean_runs"),
              "anomalous": anomalous, "verdict": verdict, "attack_signatures": sig, "notes": notes, "measures": rows}
    with open(os.path.join(test_dir, "baseline-check.json"), "w") as f:
        json.dump(result, f, indent=2)
    with open(os.path.join(test_dir, "baseline-check.md"), "w") as f:
        f.write(markdown(result, noisy_out))
    print(markdown(result, noisy_out))
    return 1 if anomalous else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
