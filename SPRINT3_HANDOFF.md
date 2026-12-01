# Sprint 3 handoff

Snapshot taken November 21, 2026. Read this file from the existing checkout when
resuming in a new chat. The runtime target-selection changes are already in the
working tree. The Docker build finished, and validation against the rebuilt
image is the remaining work.

## Repository and scope

- Workspace: `C:\Users\vrouz\source\repos\2027\IPD\swarm\boeing3`.
- Environment: Windows, WSL distribution `Ubuntu-22.04`, and Docker Desktop.
  The WSL checkout path is `/mnt/c/Users/vrouz/source/repos/2027/IPD/swarm/boeing3`.
- Current branch: `sprint3/bugfix`. HEAD is `f7492ec0`, the original Sprint 3
  implementation, previously pushed to `origin/sprint3/bugfix`.
- The follow-up touches 12 tracked files and is uncommitted. The previous push
  request covered the original commit. Get a new request before committing or
  pushing this follow-up. Keep other branches untouched.
- The user specified that all testing stays within their own software testbed
  under academic approval. Keep validation local to Docker, ns-3, and SITL.
- Use [the experiment usage guide](docs/sprint3/experiment-usage.md) and
  [Sprint 3 updates](docs/sprint3/sprint3-updates.md) as the current docs.
  Keep the usage instructions brief and group each scenario's options together.

## Baseline already on the branch

- Task #104 put normal swarm traffic and test traffic on one ns-3 Wi-Fi channel.
  Successful simulated reception at a specific drone gates forwarding to that
  drone's container. This addressed the original ZeroMQ path, which could
  deliver a command independently of simulated packet loss.
- Task #102 integrated ForceRTL and HeartbeatFlood. The managed runner starts
  fresh containers, waits for formation, schedules the scenario, attempts
  landing, saves evidence, and stops the containers.
- QGroundControl remains a direct observation connection. The standalone
  legacy workflow retains its original behavior.
- Each managed run saves its manifest, packet events, vehicle observations,
  controller timeline, and reports under `experiment-results/<run-id>/`.
  The audit correlates simulated reception, container receipt, and SITL
  forwarding. Observed autopilot mode is reported separately.
- Baseline validation had 21 transport tests and eight network checks pass.
  The flight suite passed 10/10 on an unchanged repeat after an earlier
  formation-accuracy failure. The cause of the earlier failure remains open.

## Follow-up already implemented in the working tree

- Managed ForceRTL requires the comma-separated `--targets` option. The user
  explicitly chose required selection. The example is drones 1 and 3 out of a
  swarm of three. A single drone or an explicit list of all drones is valid.
  Empty, duplicate, malformed, and unavailable IDs are rejected, as is the
  option on other scenarios. Target selection is fixed at launch.
- The coordinator and simulator both validate the list. The manifest and report
  record it. The acceptance checker reads it and checks the exact recipients
  per burst. Historical runs without target metadata still use drones 2 and 3.
- The standalone legacy wrapper keeps drones 2 and 3. Existing flight-controller
  behavior still applies if the leader lands early. The coordinator checks
  that the image advertises target-selection support before starting a run.
- Main files to review: `network/experiment.py`, `network/verify_attack_run.py`,
  `network/test_radio.py`, `uavlnq/scratch/swarm-air/main.cc`, and the shared
  recipe and legacy wrapper under
  `uavlnq/scratch/3-Leader-Follower-Drone-Mesh-with-attacker/Attacks/`.

## Confirmed for this follow-up

- The resumed Compose build linked both the legacy attacker executable and
  `swarm-air`. It exported `boeing3-uavlnq:local` with image ID
  `sha256:1f82f20050547a66a71a3485a9f71610c5eadd5b20fa367928832b3b15b89f01`.
  See `network-evidence/targets-build-resume.log`.
- Seventeen Python tests passed before the final legacy regression test was
  added. The prebuild run skipped 12 simulator tests. See
  `network-evidence/targets-unit-resume.log`. Python and shell syntax checks
  also passed at that point.
- The updated acceptance checker passed against the retained original
  healthy RTL, blocked RTL, and flood reports. See the three
  `network-evidence/targets-historical-*.log` files. These are historical
  results, separate from the new target-selection runs.

## First steps in the next chat

1. Confirm the local branch and diff. Check that Docker Desktop is running and
   WSL sees the rebuilt image. Docker processes were absent at the handoff
   check, and no managed-run lock was present. Verify the image before
   rebuilding again.
2. Review the current test suite and validate the rebuilt binaries, including
   target-list handling, delivery isolation, loss behavior, the legacy wrapper,
   and HeartbeatFlood regression. The prebuild logs do not cover these tests.
3. Review the local managed SITL validation for selected drones 1 and 3.
   The requested acceptance evidence includes per-recipient delivery, observed
   autopilot modes, and zero attack forwarding in the fully blocked case.
   No results for these new SITL runs were present at handoff.
4. Preserve logs and reports in the ignored evidence directories. Check for an
   active experiment before starting another. Report what passed and what
   remains unverified.

The ignored `network-evidence/targets_validation.py` is the prior local
validation driver. Its output directory, `network-evidence/target-selection/`,
was absent at handoff. The original build log ends partway through compilation;
the resumed log is the one that records a successful build.
