#!/usr/bin/env python3
"""Records what the swarm does during a mission, once a second, so a baseline run and an attack run can be
compared side by side. Pulls the same per-drone values the watch table shows (status.py), and notes which
attack is active. Started in the background by swarm.sh start; stops itself when the mission finishes."""
import csv
import os
import time

import status  # the same status helpers the watch table uses

STATUS_DIR = os.environ.get("STATUS_DIR", "/data/network")
LOG_DIR = os.environ.get("MISSION_LOG_DIR", "/data/logs/missions")
LOCK = os.path.join(STATUS_DIR, "mission_log.lock")       # one logger at a time
CURRENT = os.path.join(STATUS_DIR, "mission_log.current")  # points at the newest log, for swarm.sh mission-log
MAX_RUN_S = float(os.environ.get("MISSION_LOG_MAX_S", "1800"))  # a safety cap so a stuck logger can't run forever


def active_attack():
    """The name of the attack running right now, or 'none' - the same attack.json the attacks are driven by."""
    doc = status.load("attack")
    return doc.get("attack") if doc and doc.get("active") else "none"


def lock_is_fresh():
    try:
        return time.time() - os.path.getmtime(LOCK) < 3
    except OSError:
        return False


def main():
    # Only one logger at a time: if a fresh lock is already here, another run is logging, so leave it be.
    if lock_is_fresh():
        return
    os.makedirs(LOG_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = os.path.join(LOG_DIR, f"mission-{stamp}.csv")
    with open(CURRENT, "w") as f:
        f.write(path + "\n")

    start = time.time()
    seen_active = False       # have we seen the mission actually running yet?
    max_err = {}              # drone -> worst formation error seen, for the summary

    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["time", "elapsed_s", "drone", "flight_state", "mode", "alt_m", "formation_err_m", "attack"])
        while True:
            now = time.time()
            open(LOCK, "w").close()  # refresh our claim on the lock
            mission = status.load("mission") or {}
            drones = status.live_drones(now)
            attack = active_attack()
            if mission.get("active"):
                seen_active = True
            ts = time.strftime("%Y-%m-%d %H:%M:%S")
            elapsed = round(now - start, 1)
            for doc in drones:
                node = doc.get("node", f"drone{doc.get('sysid', '?')}")
                alt = (doc.get("position") or {}).get("alt_m")
                err = doc.get("formation_error_m")
                writer.writerow([ts, elapsed, node, doc.get("flight", "-"), doc.get("mode", "-"),
                                 "" if alt is None else round(alt, 1),
                                 "" if err is None else round(err, 1), attack])
                if err is not None:
                    max_err[node] = max(max_err.get(node, 0.0), err)
            f.flush()
            # Stop once the mission has finished: no mission running and every drone back on the ground
            # (the same check 'watch'/demo use). land and down end the same way; down also removes the drones.
            if seen_active and (status.mission_done() or not drones):
                break
            if now - start > MAX_RUN_S:
                break
            time.sleep(1)

        # Final summary: how long the run took and the worst formation error per drone.
        dur = round(time.time() - start, 1)
        errs = ", ".join(f"{d} {e:.1f} m" for d, e in sorted(max_err.items())) or "none recorded"
        writer.writerow([])
        f.write(f"# mission complete: {dur} s, max formation error -> {errs}\n")

    try:
        os.remove(LOCK)
    except OSError:
        pass


if __name__ == "__main__":
    main()
