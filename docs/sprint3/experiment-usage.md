# Experiment Usage

Run commands from the repository root in WSL, Linux, or macOS. Docker must be
running. The host runner requires Python 3.9 or newer.

Run one experiment at a time. Managed runs handle startup; no separate `up` or
`start` command is needed. Ctrl+C requests cancellation and landing. Completed
runs save results and stop their containers.

See [Sprint 3 updates](sprint3-updates.md) for the packet paths and implementation.

## Build

```bash
docker compose -f docker-compose.yml -f docker-compose.uavlnq.yml build uavlnq
```

Builds the radio and attack executables. Expected: a compatible
`boeing3-uavlnq:local` image. Rebuild after radio source changes.

If the base image is missing, build it first:

```bash
docker compose build base
```

Expected: `boeing3-base:local` is available for the radio build and drones.

## List attacks

```bash
bash network/swarm.sh attacks
```

Lists integrated and unsupported attacks. Expected: ForceRTL and HeartbeatFlood
are available. Unsupported attack names fail explicitly.

## Baseline mission

```bash
bash network/swarm.sh run square --drones 3 --attack none --timeout 600
```

Runs the square mission through ns-3 without an attack. `--drones` selects the
swarm size. `--timeout` sets the run limit after formation readiness in seconds.
Expected: normal swarm traffic, saved results, and an attempted landing and cleanup.

## ForceRTL

```bash
bash network/swarm.sh run square \
  --drones 3 \
  --attack ForceRTL \
  --at 50 \
  --attacker-position 0,0,0 \
  --timeout 600
```

- `square`: mission to run.
- `--drones 3`: number of drones; ForceRTL requires 3–20.
- `--attack ForceRTL`: sends `SET_MODE` commands targeting systems 2 and 3.
- `--at 50`: starts 50 seconds after formation readiness; allowed range is
  `0 <= at < 100`. Default: 50.
- `--attacker-position 0,0,0`: east, north, and up in metres relative to drone 1's
  initial position. Default: `0,0,0`; up must be nonnegative.
- `--timeout 600`: run limit after formation readiness. Default: 600 seconds.

Commands repeat every second toward the cutoff at formation time 100 seconds.
The last emission may occur on or just after the cutoff. Mission completion
cancels future emissions. Targets and rates are fixed; there is no `--duration`.

Expected: commands travel through ns-3 to drones 2 and 3. RTL behavior depends on
radio delivery and autopilot handling. A send alone does not confirm receipt.

After completion, replace `RUN_ID` with this run's ID:

```bash
python3 network/verify_attack_run.py experiment-results/RUN_ID --expect healthy-rtl
```

Checks delivery evidence, attack timing, and observed effect. Expected for a
successful healthy-link test: both targets were observed armed in RTL after
attack forwarding.

To test blocked delivery:

```bash
RADIO_TEST_DROP=2,3 bash network/swarm.sh run square \
  --drones 3 --attack ForceRTL --at 50 --attacker-position 0,0,0
```

The test hook discards attack packets at the ns-3 reception boundary for drones
2 and 3. Expected: zero attack container receipts and zero attack SITL forwards.
This is a deterministic delivery test, not a physical jamming model.

```bash
python3 network/verify_attack_run.py experiment-results/RUN_ID --expect blocked-rtl
```

Use the blocked run's ID. Expected: the checker confirms simulated drops and no
attack delivery to either target.

## HeartbeatFlood

```bash
bash network/swarm.sh run square \
  --drones 3 \
  --attack HeartbeatFlood \
  --at 50 \
  --attacker-position 0,0,0 \
  --timeout 600
```

- `square`: mission to run.
- `--drones 3`: number of participating drones; allowed range is 1–20.
- `--attack HeartbeatFlood`: sends heartbeats claiming system IDs 4–20 to each drone.
- `--at 50`: starts 50 seconds after formation readiness; allowed range is
  `0 <= at < 180`. Default: 50.
- `--attacker-position 0,0,0`: east, north, and up in metres relative to drone 1's
  initial position. Default: `0,0,0`; up must be nonnegative.
- `--timeout 600`: run limit after formation readiness. Default: 600 seconds.

Bursts repeat every 0.05 seconds toward the cutoff at formation time 180 seconds.
The last emission may occur on or just after the cutoff. Mission completion
cancels future emissions. Spoofed IDs and rates are fixed; there is no `--duration`.

Expected: flood traffic shares the radio with normal swarm messages. Received
heartbeats update companion peer records. They are not forwarded to SITL, and
a visible flight disruption is not required.

After completion, replace `RUN_ID` with this run's ID:

```bash
python3 network/verify_attack_run.py experiment-results/RUN_ID --expect flood
```

Expected: confirmed attack reception, ordinary traffic overlapping the flood,
and no heartbeat attack forwarding to SITL.

## Read results

```bash
cat experiment-results/RUN_ID/report.md
```

Shows experiment validity, delivery counts, and errors. `VALID` means the run
passed its evidence checks. Attack effect is evaluated separately.
Detailed packet logs and configuration are saved beside the report.

## Transport tests

```bash
docker run --rm -v "$PWD/network:/opt/network:ro" boeing3-uavlnq:local \
  python3 -m unittest discover -s /opt/network -p test_radio.py -v
```

Tests reception, loss, spoofed identities, duplicates, and restart isolation.
Expected: 21 tests pass.

## Regression checks

Run these with no managed experiment active:

```bash
RADIO=ns3 bash network/swarm.sh check
```

Expected: eight network checks pass.

```bash
RADIO=ns3 bash network/swarm_test.sh
```

Expected: ten radio/sensor flight checks pass. Reports are saved under
`swarm-test-results/`. One earlier run failed formation accuracy; an unchanged
repeat passed. The cause remains unresolved.

After the checks, stop the grounded swarm:

```bash
bash network/swarm.sh down
```

Expected: swarm containers stop. Regression checks leave them running.
