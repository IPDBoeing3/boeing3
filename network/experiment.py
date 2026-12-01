#!/usr/bin/env python3
"""Managed swarm experiments. Host dependencies: Python standard library, Docker."""
import argparse
import hashlib
import json
import math
import os
import re
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid

from radio_bridge import check_evidence
from search_mission import SIZE_M

ROOT = Path(__file__).resolve().parent.parent
BASE = os.environ.get("BOEING3_BASE_IMAGE", "boeing3-base:local")
AIR = os.environ.get("BOEING3_UAVLNQ_IMAGE", "boeing3-uavlnq:local")
CONTROL = "/data/network/experiment.json"
SUPPORTED = {"none": None, "ForceRTL": 100, "HeartbeatFlood": 180}
LEGACY = "ForceDisarm FlightTermination SpeedManipulation HomePositionHijack GPSSpoofing BatterySpoofing GhostDroneFlood QGCLocationSpoofing MissionInjection"
RADIO_CAPABILITIES = "swarm-air protocol 2 quiesce 1 target_selection 1"


def require_radio_capabilities(version):
    if version != RADIO_CAPABILITIES:
        raise RuntimeError("Rebuild the UAVLnQ image: protocol 2, quiesce, and target-selection support required")


def call(args, *, data=None, check=True, timeout=60):
    result = subprocess.run(args, cwd=ROOT, input=data, text=True, capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f"{' '.join(args[:5])}: {result.stderr or result.stdout}")
    return result


def helper(code, *args, data=None, gcs=True):
    if gcs:
        command = ["docker", "exec", "-i", "boeing3-gcs-1"]
    else:
        command = ["docker", "run", "--rm", "-i", "-v", "boeing3_runs:/data", "-v", f"{ROOT / 'network'}:/opt/network:ro", BASE]
    return call(command + ["python3", "-c", code, *args], data=data).stdout


def snapshot():
    return json.loads(helper("""import json,pathlib
out={}
for p in pathlib.Path('/data/network').glob('*.json'):
 try: out[p.stem]=json.loads(p.read_text())
 except (OSError,ValueError): pass
print(json.dumps(out))"""))


def write_control(config, gcs=True):
    helper("""import json,os,sys
p='/data/network/experiment.json'
os.makedirs(os.path.dirname(p),exist_ok=True)
with open(p+'.tmp','w') as f: json.dump(json.load(sys.stdin),f)
os.replace(p+'.tmp',p)""", data=json.dumps(config), gcs=gcs)


def fresh(doc):
    # Host and Docker wall clocks may step slightly relative to each other.
    # Packet causality is checked separately using the Docker monotonic clock.
    return bool(doc) and abs(time.time() - doc.get("updated", 0)) < 5


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["run", "attacks"])
    p.add_argument("mission", nargs="?", default="square")
    p.add_argument("--drones", type=int, default=3)
    p.add_argument("--attack", choices=SUPPORTED, default="none")
    p.add_argument("--targets", help="required for ForceRTL: comma-separated participating drone IDs, e.g. 1,3")
    p.add_argument("--at", type=float, default=50, help="seconds after formation readiness")
    p.add_argument("--attacker-position", default="0,0,0", help="east,north,up metres from initial drone 1")
    p.add_argument("--timeout", type=float, default=600, help="flight limit in seconds from search launch or formation readiness")
    p.add_argument("--point", help="search point as east,north metres from the southwest corner")
    args = p.parse_args(argv)
    if args.command == "attacks":
        return args
    missions = json.loads((ROOT / "network/missions.json").read_text())
    if args.mission not in missions: p.error("unknown mission")
    if not 1 <= args.drones <= 20: p.error("--drones must be 1..20")
    if args.mission == "search":
        if args.attack != "none":
            p.error("search runs use --attack none")
        try:
            args.point = [float(value) for value in (args.point or "").split(",")]
            if len(args.point) != 2 or not all(0 <= value <= SIZE_M for value in args.point):
                raise ValueError()
        except ValueError:
            p.error(f"search requires --point EAST,NORTH with coordinates in 0..{SIZE_M} metres")
    elif args.point is not None:
        p.error("--point is only available for search")
    if args.attack == "ForceRTL":
        if args.targets is None: p.error("ForceRTL requires --targets, e.g. --targets 1,3")
        parts = [part.strip() for part in args.targets.split(",")]
        if not parts or any(not re.fullmatch(r"[0-9]+", part) for part in parts):
            p.error("--targets must be a nonempty comma-separated list of drone IDs")
        try: targets = [int(part) for part in parts]
        except ValueError: p.error("--targets must contain valid integer drone IDs")
        if len(targets) != len(set(targets)): p.error("--targets must not contain duplicates")
        if any(target < 1 or target > args.drones for target in targets):
            p.error("--targets must be within 1..--drones")
        args.targets = sorted(targets)
    elif args.targets is not None:
        p.error("--targets is supported only with ForceRTL")
    if not math.isfinite(args.at) or args.at < 0 or (SUPPORTED[args.attack] and args.at >= SUPPORTED[args.attack]):
        p.error("--at must precede the attack's formation-relative cutoff")
    if not math.isfinite(args.timeout) or args.timeout <= 0: p.error("invalid --timeout")
    try:
        args.position = [float(v) for v in args.attacker_position.split(",")]
        if len(args.position) != 3 or not all(math.isfinite(v) for v in args.position) or args.position[2] < 0: raise ValueError()
    except ValueError: p.error("position must be finite east,north,up, with up >= 0")
    return args


def run(args):
    lock = ROOT / ".swarm-managed.lock"
    with lock.open("x") as f:
        f.write(json.dumps({"pid": os.getpid(), "created": time.time()}))
    try:
        return run_owned(args)
    finally:
        lock.unlink(missing_ok=True)


def run_search(args, manifest, output, prepare, swarm, wait_for, drones_ready):
    participants = list(range(1, args.drones + 1))
    stopped = set()
    origin = None
    started = False
    errors = []
    manifest["search"] = dict(point_m=args.point, participants=participants, timeout_s=args.timeout)

    def finished(snap, landing=False):
        terminal = ("IDLE", "LANDED") if landing else ("LANDED",)
        pending = {i for i in participants
                   if not (fresh(d := snap.get(f"drone{i}")) and not d.get("armed")
                           and d.get("flight") in terminal)}
        if pending:
            live = call(["docker", "ps", "--filter", "label=boeing3.drone",
                         "--format", '{{.Label "boeing3.drone"}}'], check=False)
            if live.returncode == 0:
                stopped.update(pending - {int(i) for i in live.stdout.splitlines()})
        return pending <= stopped

    try:
        prepare()
        started = True
        swarm("up", str(args.drones))
        wait_for(drones_ready, 240, "Waiting for GPS and disarmed vehicles", health=False)
        deadline = time.monotonic() + args.timeout
        swarm("start", "search", str(args.drones))
        origin = snapshot()["mission"]["params"]["origin"]
        manifest["search"]["origin"] = origin
        (output / "manifest.json").write_text(json.dumps(manifest, indent=2))
        wait_for(finished, max(0, deadline - time.monotonic()), "Running search", health=False)
    except (Exception, KeyboardInterrupt) as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
        print(errors[-1], file=sys.stderr, flush=True)
    finally:
        if started:
            try:
                swarm("land")
                wait_for(lambda snap: finished(snap, landing=True), 300, "Landing surviving drones", health=False)
            except (Exception, KeyboardInterrupt) as exc:
                errors.append(f"Landing: {exc}")
            try:
                (output / "final-state.json").write_text(json.dumps(snapshot(), indent=2))
            except (Exception, KeyboardInterrupt) as exc:
                errors.append(f"Final state: {exc}")
            try:
                swarm("down")
            except (Exception, KeyboardInterrupt) as exc:
                errors.append(f"Container cleanup: {exc}")

    # Score after shutdown so SITL has finished writing the onboard logs.
    result = dict(status="INSUFFICIENT DATA", point_m=args.point, incomplete_drones=participants)
    if origin is not None:
        scoring_input = dict(origin=origin, point=args.point, participants=participants, stopped=sorted(stopped))
        try:
            result = json.loads(helper("""import contextlib,json,sys
sys.path.insert(0,'/opt/network')
from search_mission import score_run
with contextlib.redirect_stdout(sys.stderr):
    result = score_run('/data', **json.load(sys.stdin))
print(json.dumps(result))""", data=json.dumps(scoring_input), gcs=False))
        except (Exception, KeyboardInterrupt) as exc:
            errors.append(f"Flight log scoring: {exc}")

    summary = result["status"]
    if result.get("closest_drone") is not None:
        summary += f". Closest pass was drone {result['closest_drone']} at {result['closest_distance_m']:.2f} m"
    if result["incomplete_drones"]:
        summary += ". Incomplete evidence for drones " + ", ".join(map(str, result["incomplete_drones"]))
    report = dict(run=manifest["run"], search=result, stopped_drones=sorted(stopped), errors=errors)
    (output / "report.json").write_text(json.dumps(report, indent=2))
    (output / "report.md").write_text(f"# Search run {manifest['run']}\n\n{summary}\n\n"
                                      + "```json\n" + json.dumps(report, indent=2) + "\n```\n")
    for error in errors:
        print(error, file=sys.stderr, flush=True)
    print(f"{summary}\nReport: {output / 'report.md'}", flush=True)
    return 0 if not errors and result["status"] == "SEARCH SUCCESS" else 1


def run_owned(args):
    os.chdir(ROOT)
    call(["docker", "info"])
    search = args.mission == "search"
    image_ids = {name: call(["docker", "image", "inspect", name, "--format", "{{.Id}}"]).stdout.strip() for name in (BASE, AIR)}
    if not search:
        version = call(["docker", "run", "--rm", AIR, "bash", "-c", '"$UAVLNQ_SWARM_AIR_BIN" --protocolVersion=1']).stdout.strip()
        require_radio_capabilities(version)
    existing = call(["docker", "ps", "--format", "{{.Names}}"]).stdout.splitlines()
    # Read-only inspection before claiming ownership or stopping anything.
    if any(n.startswith("boeing3-drone") for n in existing):
        if "boeing3-gcs-1" not in existing: raise RuntimeError("Cannot establish existing swarm state without ground control")
        snap = snapshot()
        if snap.get("mission", {}).get("active"): raise RuntimeError("An active mission already owns the swarm")
        for name in existing:
            if name.startswith("boeing3-drone"):
                doc = snap.get(name.removeprefix("boeing3-"))
                if not fresh(doc) or doc.get("armed") or doc.get("flight") not in ("IDLE", "LANDED"):
                    raise RuntimeError("Existing drone is airborne or its state is unknown")
    run_id = uuid.uuid4().hex
    output = ROOT / "experiment-results" / run_id
    output.mkdir(parents=True)
    config = dict(run=run_id, attack=args.attack, at=args.at, position=args.position, phase="waiting")
    if args.attack == "ForceRTL": config["targets"] = args.targets
    env = dict(os.environ, RADIO="ns3", SWARM_MANAGED="1", RADIO_RUN_ID=run_id,
               RADIO_EXPERIMENT="" if search else CONTROL, RADIO_CAPACITY=str(args.drones))
    # The loss hook is deliberately absent from the public CLI. Test harness only.
    def swarm(*parts, check=True):
        r = subprocess.run(["bash", "network/swarm.sh", *parts], cwd=ROOT, env=env, text=True, capture_output=True, timeout=60)
        if check and r.returncode: raise RuntimeError(r.stderr or r.stdout)
        return r
    manifest = dict(run=run_id, config=config.copy(), mission=args.mission, drones=args.drones,
                    git_commit=call(["git", "rev-parse", "HEAD"]).stdout.strip(),
                    dirty=bool(call(["git", "status", "--porcelain"]).stdout), images=image_ids,
                    started=time.time(), radio=dict(standard="802.11a", tx_power_dbm=16, loss_exponent=3),
                    observation_channel="GCS/QGC direct; not modeled radio", test_drop=os.environ.get("RADIO_TEST_DROP", ""))
    manifest["source_sha256"] = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in sorted((ROOT / "network").iterdir())
                               if p.suffix in (".py", ".sh", ".json")}
    error = None
    started = False
    epoch = None
    report = {}
    timeline = (output / "timeline.jsonl").open("w", buffering=1)
    def wait_for(predicate, timeout, label, health=True):
        nonlocal epoch
        print(label, flush=True)
        end = time.monotonic()+timeout
        while time.monotonic() < end:
            snap = snapshot()
            timeline.write(json.dumps(dict(at=time.time(), phase=label, state=snap)) + "\n")
            air = snap.get("air", {})
            if health:
                if not fresh(air) or air.get("invalid") or air.get("run") != run_id or air.get("closed"):
                    raise RuntimeError("Radio unavailable, invalid, or from another run")
                if epoch and air.get("epoch") != epoch: raise RuntimeError("Radio restarted during experiment")
                epoch = air.get("epoch")
                for i in range(1, args.drones+1):
                    doc = snap.get(f"drone{i}", {})
                    if not fresh(doc): raise RuntimeError(f"drone{i} stopped reporting")
            if predicate(snap): return snap
            time.sleep(1)
        raise TimeoutError(label)
    def drones_ready(s):
        return all(fresh(d := s.get(f"drone{i}")) and not d.get("armed") and d.get("autopilot") == "OK"
                   and d.get("gps_fix", 0) >= 3
                   and (search or d.get("radio_session") == [run_id, s.get("air", {}).get("epoch")])
                   for i in range(1, args.drones+1))
    def landed(s):
        return all(fresh(d := s.get(f"drone{i}")) and not d.get("armed") and d.get("flight") in ("IDLE", "LANDED")
                   for i in range(1, args.drones+1))
    def formation(s):
        return all(fresh(d := s.get(f"drone{i}")) and d.get("armed") and d.get("autopilot") == "OK"
                   and d.get("flight") == ("MISSION" if i == 1 else "FOLLOWING") for i in range(1, args.drones+1))
    def bridge_drained(s):
        air = s.get("air", {})
        return air.get("quiesced") and all(
            s.get(f"drone{i}", {}).get("radio_session") == [run_id, epoch]
            and s[f"drone{i}"].get("radio_received") == air.get("drones", {}).get(str(i), {}).get("received", 0)
            for i in range(1, args.drones+1))
    def prepare():
        swarm("down", check=False)
        helper("import sys;sys.path.insert(0,'/opt/network');from swarm_test import cmd_clean;sys.exit(cmd_clean(sys.argv[1]))",
               f"/data/network/{'search' if search else 'radio'}/{run_id}", gcs=False)
        if not search:
            write_control(config, gcs=False)
        manifest["ardupilot"] = helper("from pathlib import Path;print(Path('/opt/ardupilot/.boeing3-ardupilot-tag').read_text().strip());print(Path('/opt/ardupilot/.boeing3-ardupilot-commit').read_text().strip())", gcs=False).strip()
        (output / "manifest.json").write_text(json.dumps(manifest, indent=2))

    if search:
        with timeline:
            return run_search(args, manifest, output, prepare, swarm, wait_for, drones_ready)

    try:
        prepare()
        started = True
        swarm("up", str(args.drones))
        wait_for(lambda s: fresh(s.get("air")) and all(fresh(s.get(f"drone{i}")) for i in range(1,args.drones+1)), 20, "Waiting for processes", health=False)
        wait_for(drones_ready, 240, "Waiting for GPS and disarmed vehicles")
        swarm("start", args.mission)
        wait_for(formation, 240, "Waiting for formation")
        mission_deadline = time.monotonic() + args.timeout
        config["phase"] = "formation"; write_control(config)
        wait_for(lambda s: s["air"].get("formation_ack"), 10, "Waiting for radio clock acknowledgement")
        wait_for(lambda s: not s.get("mission", {}).get("active", True),
                 max(0, mission_deadline-time.monotonic()), "Running mission and attack")
    except (Exception, KeyboardInterrupt) as exc:
        error = f"{type(exc).__name__}: {exc}"
        print(error, file=sys.stderr, flush=True)
    finally:
        if started:
            try:
                config["phase"] = "cancel"; write_control(config)
                swarm("land")
                wait_for(landed, 300, "Landing surviving drones", health=False)
            except (Exception, KeyboardInterrupt) as exc:
                error = (error + "; " if error else "") + f"cleanup/landing failed: {exc}"
            try:
                config["phase"] = "quiesce"; write_control(config)
                wait_for(bridge_drained, 10, "Confirming final bridge deliveries")
            except (Exception, KeyboardInterrupt) as exc:
                error = (error + "; " if error else "") + f"bridge shutdown failed: {exc}"
            try:
                config["phase"] = "closed"; write_control(config)
                time.sleep(2)
                final = snapshot()
                (output / "final-state.json").write_text(json.dumps(final, indent=2))
                call(["docker", "cp", f"boeing3-gcs-1:/data/network/radio/{run_id}/.", str(output)])
                report = check_evidence(output)
                if final.get("air", {}).get("invalid"): report["errors"].append("Radio reported invalid experiment")
                if final.get("air", {}).get("bridge_drops") or report["counts"].get("unconfirmed_bridge_deliveries"):
                    report["errors"].append("Extra bridge loss: experiment invalid for radio-loss measurement")
                report["attack_state"] = final.get("air", {}).get("attack_state")
                report["max_simulation_lag_s"] = final.get("air", {}).get("max_lag_s")
                report["bridge_send_drops"] = final.get("air", {}).get("bridge_drops")
            except (Exception, KeyboardInterrupt) as exc:
                error = (error + "; " if error else "") + f"evidence failed: {exc}"
            finally:
                try:
                    result = swarm("down", check=False)
                    if result.returncode:
                        raise RuntimeError(result.stderr or result.stdout)
                except (Exception, KeyboardInterrupt) as exc:
                    error = (error + "; " if error else "") + f"container cleanup failed: {exc}"
        timeline.close()
    report.setdefault("errors", [])
    if error: report["errors"].append(error)
    report["valid"] = not report["errors"]
    report["run"] = run_id
    if args.attack == "ForceRTL": report["attack_targets"] = args.targets
    report["finished"] = time.time()
    (output / "report.json").write_text(json.dumps(report, indent=2))
    (output / "report.md").write_text(f"# Experiment {run_id}\n\nResult: {'VALID' if report['valid'] else 'INVALID'}\n\n"
        + f"Mission: {args.mission}; attack: {args.attack}; at {args.at}s after formation.\n\n"
        + (f"ForceRTL targets: {', '.join(map(str, args.targets))}.\n\n" if args.attack == "ForceRTL" else "")
        + "GCS/QGC observation is outside the radio model. A valid run does not imply an attack succeeded.\n\n"
        + "```json\n" + json.dumps(report, indent=2) + "\n```\n")
    print(f"{'VALID' if report['valid'] else 'INVALID'}: {output / 'report.md'}", flush=True)
    return 0 if report["valid"] else 1


def main():
    args = parse_args(sys.argv[1:])
    if args.command == "attacks":
        print("Supported: none; ForceRTL (requires --targets IDs, 1s interval, cutoff 100s); HeartbeatFlood (IDs 4–20, 0.05s interval, cutoff 180s).")
        print("All times are relative to formation readiness. Not integrated: " + LEGACY)
        return 0
    def interrupted(*_): raise KeyboardInterrupt("experiment interrupted")
    signal.signal(signal.SIGTERM, interrupted)
    try: return run(args)
    except (Exception, KeyboardInterrupt) as exc:
        print(str(exc), file=sys.stderr); return 1


if __name__ == "__main__":
    sys.exit(main())
