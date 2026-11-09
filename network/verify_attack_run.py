#!/usr/bin/env python3
"""Assert SITL acceptance criteria against a completed managed experiment."""
import argparse
import json
from pathlib import Path

from radio_bridge import check_evidence


def verify(folder, expected):
    folder = Path(folder)
    manifest = json.loads((folder / "manifest.json").read_text())
    report = json.loads((folder / "report.json").read_text())
    final = json.loads((folder / "final-state.json").read_text())
    audit = check_evidence(folder)
    errors = list(audit["errors"])
    if not report["valid"]: errors.append("Managed lifecycle reported an invalid experiment")
    if audit["counts"]["unconfirmed_bridge_deliveries"]:
        errors.append("Unconfirmed Docker bridge deliveries")
    if not final["air"]["closed"] or final["air"]["invalid"]:
        errors.append("Radio did not close cleanly")
    for i in range(1, manifest["drones"] + 1):
        if final[f"drone{i}"]["armed"]: errors.append(f"Drone {i} did not disarm")
    attack = "HeartbeatFlood" if expected == "flood" else "ForceRTL"
    if manifest["config"]["attack"] != attack: errors.append("Wrong attack recipe")
    if bool(manifest["test_drop"]) != (expected == "blocked-rtl"):
        errors.append("Unexpected deterministic loss configuration")
    if expected == "blocked-rtl" and set(manifest["test_drop"].split(",")) != {"2", "3"}:
        errors.append("Both original RTL targets must be blocked")

    first_forward = {}
    times = {}
    ordinary_times = []
    for path in list(folder.glob("air-*.jsonl")) + list(folder.glob("drone*.jsonl")):
        with path.open() as stream:
            for line in stream:
                row = json.loads(line)
                if row["run"] != manifest["run"] or row["epoch"] != final["air"]["epoch"]:
                    errors.append("Evidence from another run or radio incarnation")
                    break
                if row["event"] == "transmitted" and row["sender"] != 0:
                    ordinary_times.append(row["sim_time"])
                if row.get("sender") != 0: continue
                if row["event"] == "submitted":
                    times[row["sim_time"]] = times.get(row["sim_time"], 0) + 1
                if row["event"] == "sitl_forward":
                    receiver = str(row["receiver"])
                    first_forward[receiver] = min(first_forward.get(receiver, float("inf")), row["observed_monotonic"])
    interval, cutoff, burst = (0.05, 180, 17 * manifest["drones"]) if expected == "flood" else (1, 100, 2)
    emitted = sorted(times)
    zero = final["air"]["formation_sim_time"]
    if not emitted:
        errors.append("Attack never emitted")
    else:
        if abs(emitted[0] - zero - manifest["config"]["at"]) > 1e-6:
            errors.append("First emission did not use the formation-relative clock")
        if any(abs(b-a-interval) > 1e-6 for a,b in zip(emitted, emitted[1:])):
            errors.append("Attack repetition interval changed")
        if any(n != burst for n in times.values()) or emitted[-1] - zero > cutoff + interval + 1e-6:
            errors.append("Attack burst size or cutoff changed")
    for receiver in ([str(i) for i in range(1, manifest["drones"]+1)] if expected == "flood" else ["2", "3"]):
        events = audit["attack_counts_by_receiver"].get(receiver, {})
        if not events.get("transmitted"): errors.append(f"No attack PHY transmission toward drone {receiver}")
        if expected == "blocked-rtl":
            if not events.get("simulated_drop"): errors.append(f"No simulated drops at drone {receiver}")
            if any(events.get(k) for k in ("ns3_receive", "bridge_sent", "container_receive", "sitl_forward")):
                errors.append(f"Blocked packet reached drone {receiver}")
        else:
            if not events.get("container_receive"): errors.append(f"No attack receipt at drone {receiver}")
            if expected == "healthy-rtl":
                forwarded = first_forward.get(receiver)
                observations = audit["autopilot_observations"].get(receiver, [])
                if forwarded is None or not any(r["mode"] == 6 and r["armed"]
                        and forwarded <= r["observed_monotonic"] <= forwarded + 10 for r in observations):
                    errors.append(f"No armed RTL observation after command forwarding at drone {receiver}")
            elif events.get("sitl_forward"):
                errors.append("Heartbeat traffic was unexpectedly forwarded as an autopilot command")
    if not ordinary_times: errors.append("No ordinary traffic on the shared radio")
    overlapping = sum(emitted[0] <= t <= emitted[-1] for t in ordinary_times) if emitted else 0
    if expected == "flood" and not overlapping:
        errors.append("No ordinary transmissions during the flood emission window")
    return dict(valid=not errors, errors=errors, run=manifest["run"], expected=expected,
                ordinary_transmissions_during_attack=overlapping,
                attack_counts_by_receiver=audit["attack_counts_by_receiver"],
                autopilot_observations=audit["autopilot_observations"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder")
    parser.add_argument("--expect", required=True, choices=["healthy-rtl", "blocked-rtl", "flood"])
    args = parser.parse_args()
    result = verify(args.folder, args.expect)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["valid"] else 1)
