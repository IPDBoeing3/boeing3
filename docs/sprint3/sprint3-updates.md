# Sprint 3 Updates

Extended the simulator so normal swarm traffic and attack traffic share one ns-3
network (#104). Integrated ForceRTL and HeartbeatFlood into this path (#102).
Added managed experiments, delivery auditing, and saved run evidence.

Commands are in the [usage guide](experiment-usage.md).

## Shared radio network

`swarm-air` models the drones and an attacker on the same 802.11a Wi-Fi channel.
It retains 16 dBm transmit power and path-loss exponent 3. Ordinary swarm messages
and attack packets share propagation, contention, and loss calculations.

Drone transmitting identities come from registered container endpoints. Attack
packets transmit from physical node 0, regardless of their claimed MAVLink sender.
The attacker's position is relative to drone 1's initial origin. Drone positions
come from SITL position reports.

`ReceiveFromAir` is the only path that forwards modeled radio packets into drone
containers. It delivers to the node that actually received the packet. A MAVLink
target field cannot redirect a reception to another container.

### ForceRTL: before

```text
                       ForceRTL packet builder
                                 |
               +-----------------+------------------+
               |                                    |
               v                                    v
          Radio path                    Independent command path
               |                                    |
               v                                    v
     ns-3 UDP transmission                   ZeroMQ publisher
                                                    |
                                                    v
                                              Python parser
                                                    |
                                                    v
                                          Target SITL autopilot
```

1. The attack built a `SET_MODE` packet and submitted it to ns-3.
2. The same sending function independently published the command over ZeroMQ.
3. The Python parser recreated the command and sent it to the target autopilot.

**Delivery problem:** the autopilot could receive RTL even when ns-3 dropped
the radio packet.

The legacy executable also installed sinks on port 20000, while RTL packets
targeted ports 5551 and 5552.

### ForceRTL: after

```text
Shared ForceRTL packet builder
    |
    v
Attacker's simulated socket
    |
    v
Shared ns-3 Wi-Fi
    |
    v
Target drone's receiving socket
    |  Successful reception required
    v
Validated Docker bridge
    |
    v
swarm_link.py in that drone's container
    |
    v
Local SITL autopilot
```

1. The attacker submits the original packet through the shared radio.
2. The target's simulated socket must receive it before Docker delivery begins.
3. The bridge validates the delivery metadata.
4. The companion forwards the original command bytes to its local autopilot.

**Delivery rule:** a packet lost in ns-3 cannot reach SITL through this path.

Receivers include the original RTL ports. The command handler supports `SET_MODE`
and `COMMAND_LONG`; autopilot target checks remain intact. This path has no
ZeroMQ command-delivery dependency.

### HeartbeatFlood: before

```text
Heartbeat packet builder
    |
    v
Attacker's simulated socket
    |
    v
Legacy ns-3 Wi-Fi
    |
    v
Simulated packet sink on the receiving drone
    |
    v
End of delivery inside ns-3
```

1. The attacker generated heartbeats claiming multiple sender IDs.
2. It sent them through ns-3 to UDP port 20000 on each drone.
3. Successfully received packets were consumed by simulated packet sinks.

**Endpoint:** the swarm companion did not receive these heartbeats.
This attack had no parallel ZeroMQ command publication.

### HeartbeatFlood: after

```text
Shared heartbeat packet builder
    |
    v
Attacker's simulated socket
    |
    v
Shared ns-3 Wi-Fi
    |
    v
Drone's receiving socket
    |  Successful reception required
    v
Validated Docker bridge
    |
    v
Companion peer processing
```

1. The attacker sends heartbeats through the same radio as normal swarm traffic.
2. Each successful reception allows delivery to that drone's container.
3. The bridge validates the delivery metadata.
4. The companion updates the claimed sender's message count and last-seen time.

**Endpoint:** received heartbeats reach companion peer processing. They are not
forwarded to SITL.

All spoofed identities transmit from one physical attacker node. Flood traffic
competes with normal swarm traffic on the shared channel.

## Delivery metadata

An ns-3 packet tag carries correlation metadata without enlarging the modeled
MAVLink payload. After reception, a protocol-2 JSON envelope carries:

- Experiment ID and radio-process incarnation.
- Physical sender, receiving node, transmission ID, and delivery ID.
- Reception timestamps and original MAVLink bytes.

`radio_bridge.py` accepts envelopes only from the configured air endpoint. It
rejects stale sessions, wrong recipients, malformed data, duplicate deliveries,
and unwrapped packets. Repeated attack emissions receive new transmission IDs;
MAVLink sequence numbers are not used for deduplication.

Processing batches and buffers are bounded. Bridge drops and excessive simulator
lag invalidate the experiment rather than being counted as modeled radio loss.
Radio failure never enables direct delivery.

## Attack integration

Both runners reuse the extracted packet builders in `attack_packets.cc`.
The legacy runner retains its original transport behavior.

| Attack | Preserved recipe | Receiver behavior |
|---|---|---|
| ForceRTL | Runtime `--targets` list; one burst per second; cutoff at 100 seconds | Forward mode commands to local SITL |
| HeartbeatFlood | Spoofs IDs 4–20; sends to each drone every 0.05 seconds; cutoff at 180 seconds | Update companion peer records |

Managed runs measure these cutoffs from formation readiness. The original
scheduling boundary can produce a final emission on or just after the cutoff.
ForceRTL requires an explicit target list. It supports any subset of participating
drones, including the leader. The manifest and report record the selection.
Each target receives a packet addressed to its own system ID and UDP port
`5549 + ID`. The legacy wrapper continues to select drones 2 and 3.
One attack runs per experiment. Future command attacks can reuse the transport
and command receiver; mission injection and QGC attacks need further integration.

## Managed lifecycle

`swarm.sh run` delegates to `experiment.py`. It checks images and configuration,
archives an idle swarm's state, and starts fresh SITL instances. It refuses an
active or airborne experiment.

The runner waits for GPS readiness, starts the mission, then waits for an armed
leader in `MISSION` and armed followers in `FOLLOWING`. The air process
acknowledges formation readiness as attack time zero.

Completion, cancellation, or timeout cancels future emissions. The runner
attempts landing and saves evidence. During shutdown, the radio stops new traffic
and records pending simulated packets as discarded. Already-sent bridge envelopes
must be acknowledged before the session closes and containers stop.

## Saved results

Each run writes to `experiment-results/<run-id>/`:

| File | Contents |
|---|---|
| `manifest.json` | Configuration, source hashes, image IDs, and software versions |
| `air-*.jsonl` | Submissions, PHY transmissions, simulated receptions, and bridge events |
| `drone*.jsonl` | Container receipts, SITL forwarding, and autopilot observations |
| `timeline.jsonl` | Mission-controller state snapshots |
| `final-state.json` | Final collected drone state |
| `report.md` / `report.json` | Delivery audit, errors, counts, and experiment validity |

The audit matches each SITL forwarding event to a container receipt and an earlier
simulated reception. It checks identifiers, receiver, sender, payload, and
monotonic timestamps. Actual autopilot modes are recorded separately from
companion flight states. These records support repeatable baseline measurements.

The standalone legacy runner retains its ZeroMQ delivery bypass.
