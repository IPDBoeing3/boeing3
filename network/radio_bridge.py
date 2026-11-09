"""Versioned Docker-side envelope. No envelope bytes enter the ns-3 radio.

The local air status file is the trusted session descriptor; packet contents
cannot select a session or a physical transmitter. This is not host security.
"""
import json
import heapq
import math
import os
import time
import uuid
from pathlib import Path

PROTOCOL = 2
MAX_DATAGRAM = 4096
DELIVERY_WINDOW = 65536


class RadioBridge:
    def __init__(self, sysid, air_ip, port=15000, status_dir="/data/network"):
        self.sysid, self.endpoint = sysid, (air_ip, port)
        self.root = Path(status_dir)
        self.session = None
        self.descriptor = {}
        self.seen, self.order = set(), []
        self.last_refresh = 0
        self.evidence = None
        self.boot = uuid.uuid4().hex
        self.rejected = 0
        self.received = 0
        self.refresh()

    def refresh(self):
        now = time.monotonic()
        if now - self.last_refresh < 0.2:
            return
        self.last_refresh = now
        try:
            doc = json.loads((self.root / "air.json").read_text())
            if (doc.get("protocol") != PROTOCOL or doc.get("invalid") or doc.get("closed")
                    or not 0 <= time.monotonic() - doc["monotonic_updated"] < 3):
                raise ValueError("unavailable radio")
            session = (doc["run"], doc["epoch"])
            if any(not isinstance(x, str) or not x or len(x) > 64
                   or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for c in x)
                   for x in session):
                raise ValueError("bad session")
            if session != self.session:
                if self.evidence:
                    self.evidence.close()
                self.seen.clear()
                self.order.clear()
                self.highest = 0
                self.received = 0
                folder = self.root / "radio" / session[0]
                folder.mkdir(parents=True, exist_ok=True)
                self.evidence = (folder / f"drone{self.sysid}-{self.boot}-{session[1]}.jsonl").open("a", buffering=1)
                self.session = session
            self.descriptor = doc
        except (ValueError, KeyError, FileNotFoundError):
            self.descriptor = {}

    def active(self):
        self.refresh()
        return bool(self.descriptor) and 0 <= time.monotonic() - self.descriptor["monotonic_updated"] < 3

    def encode(self, payload):
        if not self.active() or self.descriptor.get("quiesced"):
            return None
        if not 1 <= len(payload) <= 280:
            raise ValueError("invalid MAVLink frame size")
        return json.dumps(dict(v=PROTOCOL, event="uplink", run=self.session[0], epoch=self.session[1],
                               sender=self.sysid, payload=payload.hex()), separators=(",", ":")).encode()

    def decode(self, data, source):
        try:
            if not self.active() or source != self.endpoint or len(data) > MAX_DATAGRAM:
                raise ValueError("endpoint or radio unavailable")
            j = json.loads(data)
            if (type(j["v"]) is not int or j["v"] != PROTOCOL or j["event"] != "delivery" or (j["run"], j["epoch"]) != self.session
                    or type(j["receiver"]) is not int or j["receiver"] != self.sysid):
                raise ValueError("wrong delivery")
            for name in ("tx", "delivery", "sender"):
                if type(j[name]) is not int or not (0 if name == "sender" else 1) <= j[name] <= 2**64-1:
                    raise ValueError("bad identifier")
            if j["sender"] > 20 or type(j["sim_time"]) not in (int, float) or not math.isfinite(j["sim_time"]) or j["sim_time"] < 0:
                raise ValueError("bad metadata")
            if (type(j["monotonic_time"]) not in (int, float) or not math.isfinite(j["monotonic_time"])
                    or j["monotonic_time"] < 0 or j["monotonic_time"] > time.monotonic()):
                raise ValueError("bad reception clock")
            if not isinstance(j["payload"], str) or not 2 <= len(j["payload"]) <= 560:
                raise ValueError("payload length")
            payload = bytes.fromhex(j["payload"])
            if j["payload"] != payload.hex() or not payload:
                raise ValueError("payload encoding")
            if j["delivery"] in self.seen:
                raise ValueError("duplicate")
            # A bounded sliding window also rejects old IDs after eviction.
            if self.order and j["delivery"] <= max(0, self.highest - DELIVERY_WINDOW):
                raise ValueError("expired delivery")
            self.highest = max(getattr(self, "highest", 0), j["delivery"])
            while self.order and self.order[0] <= self.highest - DELIVERY_WINDOW:
                self.seen.discard(heapq.heappop(self.order))
            self.seen.add(j["delivery"])
            heapq.heappush(self.order, j["delivery"])
            self.record("container_receive", j)
            self.received += 1
            return payload, j
        except (ValueError, KeyError, TypeError, UnicodeDecodeError) as exc:
            self.rejected += 1
            self.record("bridge_rejected", reason=str(exc), source=list(source))
            return None

    def record(self, event, meta=None, **extra):
        if not self.evidence:
            return
        row = dict(meta or {}, event=event, run=self.session[0], epoch=self.session[1],
                   receiver=self.sysid, observed_at=time.time(), observed_monotonic=time.monotonic(), **extra)
        self.evidence.write(json.dumps(row, separators=(",", ":")) + "\n")
        # Errors intentionally propagate: continuing without evidence invalidates the run.


def check_evidence(folder):
    """Streaming audit using SQLite on disk; supports flood-sized logs."""
    import sqlite3
    import tempfile
    errors = []
    counts = {}
    attack_counts = {}
    modes = {}
    with tempfile.TemporaryDirectory() as temp:
        db = sqlite3.connect(os.path.join(temp, "audit.sqlite"))
        db.execute("CREATE TABLE events (kind TEXT, run TEXT, epoch TEXT, tx INTEGER, delivery INTEGER, receiver INTEGER, sender INTEGER, payload TEXT, sim REAL, observed REAL)")
        for path in sorted(Path(folder).glob("*.jsonl")):
            if path.name == "timeline.jsonl":
                continue  # Coordinator snapshots have a separate schema.
            with path.open() as stream:
                for line in stream:
                    try:
                        j = json.loads(line)
                        kind = j["event"]
                        counts[kind] = counts.get(kind, 0) + 1
                        if j.get("sender") == 0 and "tx" in j:
                            receiver = str(j["receiver"])
                            bucket = attack_counts.setdefault(receiver, {})
                            bucket[kind] = bucket.get(kind, 0) + 1
                        if kind == "autopilot_state":
                            history = modes.setdefault(str(j["receiver"]), [])
                            state = {"mode": j["mode"], "armed": j["armed"]}
                            if not history or any(history[-1][k] != v for k, v in state.items()):
                                history.append(dict(state, observed_at=j["observed_at"],
                                                    observed_monotonic=j["observed_monotonic"]))
                        if kind in ("transmitted", "ns3_receive", "bridge_sent", "container_receive", "sitl_forward"):
                            db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?)",
                                       (kind, j["run"], j["epoch"], j["tx"], j["delivery"], j["receiver"], j["sender"], j["payload"], j["sim_time"],
                                        j["observed_monotonic"] if "observed_monotonic" in j else j["monotonic_time"]))
                    except (ValueError, KeyError, TypeError) as exc:
                        errors.append(f"Invalid evidence in {path.name}: {exc}")
        db.execute("CREATE INDEX identity ON events(kind,run,epoch,tx,delivery,receiver)")
        db.execute("CREATE INDEX delivery_identity ON events(kind,run,epoch,delivery,receiver)")
        for child, parent in (("container_receive", "ns3_receive"), ("sitl_forward", "container_receive"), ("bridge_sent", "ns3_receive")):
            n = db.execute("""SELECT COUNT(*) FROM events c WHERE c.kind=? AND NOT EXISTS
                (SELECT 1 FROM events p WHERE p.kind=? AND p.run=c.run AND p.epoch=c.epoch
                AND p.tx=c.tx AND p.delivery=c.delivery AND p.receiver=c.receiver
                AND p.sender=c.sender AND p.payload=c.payload AND p.sim<=c.sim AND p.observed<=c.observed)""", (child, parent)).fetchone()[0]
            if n: errors.append(f"{n} {child} events without matching earlier {parent}")
        n = db.execute("""SELECT COUNT(*) FROM events c WHERE c.kind='ns3_receive' AND NOT EXISTS
            (SELECT 1 FROM events p WHERE p.kind='transmitted' AND p.run=c.run AND p.epoch=c.epoch
            AND p.tx=c.tx AND p.sender=c.sender AND p.payload=c.payload AND p.sim<=c.sim
            AND (p.receiver=0 OR p.receiver=c.receiver))""").fetchone()[0]
        if n: errors.append(f"{n} simulated receptions without matching transmissions")
        n = db.execute("""SELECT COUNT(*) FROM (SELECT kind,run,epoch,delivery,receiver,COUNT(*) n FROM events
            WHERE kind IN ('container_receive','sitl_forward') GROUP BY kind,run,epoch,delivery,receiver HAVING n>1)""").fetchone()[0]
        if n: errors.append(f"{n} duplicate delivery/forwarding records")
        # Missing container receipts mean extra transport loss, not modeled RF loss.
        n = db.execute("""SELECT COUNT(*) FROM events s WHERE s.kind='bridge_sent' AND NOT EXISTS
            (SELECT 1 FROM events r WHERE r.kind='container_receive' AND r.run=s.run AND r.epoch=s.epoch
            AND r.delivery=s.delivery AND r.receiver=s.receiver)""").fetchone()[0]
        counts["unconfirmed_bridge_deliveries"] = n
        db.close()
    if not counts.get("started") or not counts.get("stopped") or not counts.get("submitted"):
        errors.append("Missing radio startup/submission/shutdown evidence")
    return dict(valid=not errors, errors=errors, counts=counts,
                attack_counts_by_receiver=attack_counts, autopilot_observations=modes)


if __name__ == "__main__":
    import sys
    result = check_evidence(sys.argv[1])
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["valid"] else 1)
