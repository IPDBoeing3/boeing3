"""Unit and real ns-3 transport tests. Run inside the UAVLnQ image:
python3 -m unittest discover -s /opt/network -p test_radio.py -v
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

os.environ.setdefault("SYSID", "2")
from pymavlink.dialects.v20 import ardupilotmega as mav
import swarm_link
from radio_bridge import RadioBridge, check_evidence
from experiment import RADIO_CAPABILITIES, parse_args, require_radio_capabilities
from verify_attack_run import verify


def atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value))
    tmp.replace(path)


class EnvelopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.doc = dict(protocol=2, run="test", epoch="epoch1", updated=time.time(),
                        monotonic_updated=time.monotonic(), invalid=False, closed=False)
        atomic(self.root / "air.json", self.doc)
        self.bridge = RadioBridge(2, "127.0.0.100", status_dir=str(self.root))
        self.row = dict(v=2, event="delivery", run="test", epoch="epoch1", tx=1, delivery=1,
                        receiver=2, sender=0, sim_time=1., wall_time=time.time(),
                        monotonic_time=time.monotonic(), payload="0102")

    def tearDown(self):
        if self.bridge.evidence: self.bridge.evidence.close()
        self.tmp.cleanup()

    def decode(self, row=None, source=("127.0.0.100", 15000)):
        return self.bridge.decode(json.dumps(row or self.row).encode(), source)

    def test_exact_bytes_and_duplicate(self):
        self.assertEqual(self.decode()[0], b"\x01\x02")
        self.assertIsNone(self.decode())
        self.row.update(tx=2, delivery=2)
        self.assertIsNotNone(self.decode())  # intentional retransmission is distinct

    def test_bad_envelopes(self):
        for field, value in (("receiver",3),("epoch","old"),("run","old"),("v",1),
                             ("v",2.0),("payload","zz"),("sender",255),("delivery",-1),
                             ("tx",2**64),("sim_time",True),("sim_time",float("nan"))):
            with self.subTest(field=field): self.assertIsNone(self.decode(dict(self.row, **{field:value})))
        self.assertIsNone(self.decode(source=("127.0.0.11",15000)))
        self.assertIsNone(self.bridge.decode(b"x"*4097,self.bridge.endpoint))
        self.assertIsNone(self.bridge.decode(b"\xfd\x01",self.bridge.endpoint))

    def test_out_of_order_window_does_not_forget_newest(self):
        with patch("radio_bridge.DELIVERY_WINDOW",4):
            for ident in (10,7,8,9):
                self.assertIsNotNone(self.decode(dict(self.row,delivery=ident)))
            self.assertIsNone(self.decode(dict(self.row,delivery=10)))
            self.assertIsNone(self.decode(dict(self.row,delivery=6)))
            self.assertIsNotNone(self.decode(dict(self.row,delivery=11)))
            self.assertIsNone(self.decode(dict(self.row,delivery=7)))

    def test_restart_and_closed_fail_closed(self):
        self.assertIsNotNone(self.decode())
        self.doc.update(epoch="epoch2",updated=time.time())
        atomic(self.root/"air.json",self.doc);self.bridge.last_refresh=0
        self.assertIsNone(self.decode())
        self.row["epoch"]="epoch2"
        self.assertIsNotNone(self.decode())
        self.doc["closed"]=True
        atomic(self.root/"air.json",self.doc);self.bridge.last_refresh=0
        self.assertIsNone(self.bridge.encode(b"abc"))
        self.assertIsNone(self.decode())

    def test_quiesce_drains_received_envelopes_before_close(self):
        self.doc["quiesced"] = True
        atomic(self.root/"air.json", self.doc); self.bridge.last_refresh = 0
        self.assertIsNone(self.bridge.encode(b"abc"))
        self.assertIsNotNone(self.decode())
        self.assertEqual(self.bridge.received, 1)
        self.assertIsNone(self.decode())
        self.assertEqual(self.bridge.received, 1)
        self.doc["closed"]=True
        atomic(self.root/"air.json",self.doc);self.bridge.last_refresh=0
        self.assertIsNone(self.bridge.encode(b"abc"))
        self.assertIsNone(self.decode())

    def test_evidence_rejects_fabricated_forward(self):
        self.bridge.record("sitl_forward",self.row)
        report=check_evidence(self.root/"radio/test")
        self.assertFalse(report["valid"])
        self.assertTrue(any("without matching" in e for e in report["errors"]))

    def test_evidence_separates_timeline_and_requires_receive_chain(self):
        folder = self.root / "audit"
        folder.mkdir()
        rows = [dict(self.row, event=e) for e in
                ("started", "submitted", "transmitted", "ns3_receive", "bridge_sent", "stopped")]
        (folder / "air-test.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
        drone = [dict(self.row, event=e, observed_at=self.row["wall_time"]-1,
                      observed_monotonic=self.row["monotonic_time"]+1)
                 for e in ("container_receive", "sitl_forward")]
        (folder / "drone2-test.jsonl").write_text("".join(json.dumps(r)+"\n" for r in drone))
        (folder / "timeline.jsonl").write_text(json.dumps(dict(at=time.time(),state={}))+"\n")
        self.assertTrue(check_evidence(folder)["valid"])
        rows = [r for r in rows if r["event"] != "ns3_receive"]
        (folder / "air-test.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
        self.assertFalse(check_evidence(folder)["valid"])

    def test_air_failure_and_stale_descriptor(self):
        for changes in ({"invalid":True},{"monotonic_updated":time.monotonic()-10}):
            atomic(self.root/"air.json",dict(self.doc,**changes));self.bridge.last_refresh=0
            self.assertIsNone(self.bridge.encode(b"abc"))
            self.assertIsNone(self.decode())
        (self.root/"air.json").unlink();self.bridge.last_refresh=0
        self.assertIsNone(self.decode())

    def test_wall_clock_steps_do_not_reorder_radio_delivery(self):
        with patch("radio_bridge.time.time", return_value=self.row["wall_time"]-10):
            self.assertIsNotNone(self.decode())
        self.assertIsNone(self.decode(dict(self.row,delivery=2,monotonic_time=time.monotonic()+10)))

    def test_fragments_cannot_create_a_command(self):
        encoder=mav.MAVLink(None,srcSystem=255,srcComponent=0)
        payload=encoder.set_mode_encode(2,1,6).pack(encoder)
        parts=[payload[:5],payload[5:]]
        packets=[(json.dumps(dict(self.row,payload=p.hex(),tx=i,delivery=i)).encode(),self.bridge.endpoint)
                 for i,p in enumerate(parts,1)]
        class Queue:
            def recvfrom(self,_):
                if packets:return packets.pop(0)
                raise BlockingIOError()
        receiver=swarm_link.SwarmLink.__new__(swarm_link.SwarmLink)
        receiver.sock=Queue();receiver.radio=self.bridge;receiver.peers={};receiver.follow_by="radio";receiver.sitl=Capture()
        with patch.object(swarm_link,"SYSID",2):receiver.receive_from_peers(time.time())
        self.assertEqual(receiver.sitl.frames,[])

    def test_command_keeps_target_and_forged_local_identity(self):
        encoder = mav.MAVLink(None, srcSystem=2, srcComponent=0)
        payload = encoder.command_long_encode(3, 1, 20, 0, 0, 0, 0, 0, 0, 0, 0).pack(encoder)
        packets = [(json.dumps(dict(self.row, payload=payload.hex())).encode(), self.bridge.endpoint)]
        class Queue:
            def recvfrom(self, _):
                if packets: return packets.pop(0)
                raise BlockingIOError()
        receiver = swarm_link.SwarmLink.__new__(swarm_link.SwarmLink)
        receiver.sock = Queue(); receiver.radio = self.bridge; receiver.peers = {}
        receiver.follow_by = "radio"; receiver.sitl = Capture()
        with patch.object(swarm_link, "SYSID", 2):
            receiver.receive_from_peers(time.time())
        # Deliver to the actual local autopilot, which decides whether target 3 applies.
        # The attacker's claimed sender 2 must not trigger physical-echo suppression.
        self.assertEqual(receiver.sitl.frames, [payload])

    def test_cli_validation(self):
        for args in (["run","square","--attack","ForceRTL","--drones","2"],
                     ["run","square","--attack","ForceRTL","--targets","1","--at","100"],
                     ["run","square","--attack","ForceDisarm"],
                     ["run","square","--at","nan"]):
            with self.subTest(args=args), patch("sys.stderr"), self.assertRaises(SystemExit): parse_args(args)

    def test_cli_runtime_targets(self):
        for count, selection, expected in ((3,"3,1",[1,3]), (1,"1",[1]), (2,"1,2",[1,2]),
                                           (20,"1,20",[1,20])):
            args = parse_args(["run", "square", "--drones", str(count), "--attack", "ForceRTL", "--targets", selection])
            self.assertEqual(args.targets, expected)

    def test_cli_rejects_invalid_targets(self):
        base = ["run", "square", "--attack", "ForceRTL"]
        for selection in (None, "", " ", "1,", ",1", "1,,3", "1,1", "1,01", "0", "-1", "4", "1.0", "a", "+1"):
            args = base + ([] if selection is None else ["--targets", selection])
            with self.subTest(selection=selection), patch("sys.stderr"), self.assertRaises(SystemExit): parse_args(args)
        for attack in ("none", "HeartbeatFlood"):
            with self.subTest(attack=attack), patch("sys.stderr"), self.assertRaises(SystemExit):
                parse_args(["run", "--attack", attack, "--targets", "1"])

    def test_old_radio_images_are_rejected(self):
        require_radio_capabilities(RADIO_CAPABILITIES)
        for version in ("swarm-air protocol 2 quiesce 1", "swarm-air protocol 1"):
            with self.subTest(version=version), self.assertRaisesRegex(RuntimeError, "Rebuild"):
                require_radio_capabilities(version)


class AcceptanceTargetTests(unittest.TestCase):
    def fixture(self, folder, targets, *, historical=False, blocked=False):
        manifest = dict(run="test", drones=3, test_drop=",".join(map(str, targets)) if blocked else "",
                        config=dict(attack="ForceRTL", at=1))
        if not historical: manifest["config"]["targets"] = targets
        final = dict(air=dict(closed=True, invalid=False, epoch="epoch", formation_sim_time=0))
        if not historical: final["air"]["attack_targets"] = targets
        final.update({f"drone{i}":dict(armed=False) for i in range(1,4)})
        for name, doc in (("manifest",manifest), ("final-state",final), ("report",dict(valid=True))):
            atomic(folder / f"{name}.json", doc)
        rows = [dict(event="transmitted", sender=1, run="test", epoch="epoch", sim_time=1)]
        for target in targets:
            rows.append(dict(event="submitted",sender=0,receiver=target,run="test",epoch="epoch",sim_time=1))
            if not blocked:
                rows.append(dict(event="sitl_forward",sender=0,receiver=target,run="test",epoch="epoch",
                                 sim_time=1,observed_monotonic=10))
        (folder / "air-test.jsonl").write_text("".join(json.dumps(row)+"\n" for row in rows))
        counts = {str(t):dict(transmitted=1, **(dict(simulated_drop=1) if blocked else dict(container_receive=1))) for t in targets}
        return dict(errors=[],counts=dict(unconfirmed_bridge_deliveries=0),attack_counts_by_receiver=counts,
                    autopilot_observations={str(t):[dict(mode=6,armed=True,observed_monotonic=11)] for t in targets})

    def test_selected_and_historical_targets(self):
        for targets, historical, blocked in (([1,3],False,False), ([1],False,False),
                                              ([1,3],False,True), ([2,3],True,False), ([2,3],True,True)):
            with self.subTest(targets=targets,historical=historical,blocked=blocked), tempfile.TemporaryDirectory() as temp:
                folder = Path(temp)
                audit = self.fixture(folder, targets, historical=historical, blocked=blocked)
                with patch("verify_attack_run.check_evidence", return_value=audit):
                    result = verify(folder, "blocked-rtl" if blocked else "healthy-rtl")
                self.assertTrue(result["valid"], result)
                self.assertEqual(result["attack_targets"], targets)

    def test_unselected_or_incomplete_burst_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            audit = self.fixture(folder, [1,3])
            path = folder / "air-test.jsonl"
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            # Keep the correct burst size but duplicate target 1 instead of targeting 3.
            for row in rows:
                if row["event"] == "submitted" and row["receiver"] == 3: row["receiver"] = 1
            path.write_text("".join(json.dumps(row)+"\n" for row in rows))
            with patch("verify_attack_run.check_evidence", return_value=audit):
                self.assertIn("Attack burst recipients do not match selected targets", verify(folder,"healthy-rtl")["errors"])
            audit["attack_counts_by_receiver"]["2"] = dict(container_receive=1)
            with patch("verify_attack_run.check_evidence", return_value=audit):
                self.assertIn("Attack traffic recorded for an unselected receiver", verify(folder,"healthy-rtl")["errors"])


class Capture:
    def __init__(self): self.frames=[]
    def write(self,data): self.frames.append(bytes(data))


@unittest.skipUnless(os.environ.get("UAVLNQ_SWARM_AIR_BIN"), "requires compiled ns-3 image")
class SimulatorTests(unittest.TestCase):
    def test_new_binary_has_no_legacy_command_dependency(self):
        version = subprocess.check_output([os.environ["UAVLNQ_SWARM_AIR_BIN"], "--protocolVersion=1"], text=True).strip()
        require_radio_capabilities(version)
        linked = subprocess.check_output(["ldd", os.environ["UAVLNQ_SWARM_AIR_BIN"]], text=True)
        self.assertNotIn("libzmq", linked)
        legacy = Path("/opt/ns-3/build/scratch/3-Leader-Follower-Drone-Mesh-with-attacker/ns3.44-three_drone_mesh_normal_with_attacker-optimized")
        self.assertTrue(legacy.is_file(), "Legacy attack executable must also build")

    def test_legacy_wrapper_keeps_original_targets(self):
        # Observe the actual legacy publisher after extraction, using its own Python environment.
        script = """
import json, subprocess, tempfile, time
from pathlib import Path
import zmq
from pymavlink.dialects.v20 import ardupilotmega as mav
binary = '/opt/ns-3/build/scratch/3-Leader-Follower-Drone-Mesh-with-attacker/ns3.44-three_drone_mesh_normal_with_attacker-optimized'
context = zmq.Context()
subscriber = context.socket(zmq.SUB)
subscriber.setsockopt(zmq.SUBSCRIBE, b'')
subscriber.connect('tcp://127.0.0.1:5555')
packets = []
try:
    with tempfile.TemporaryDirectory() as temp:
        with (Path(temp)/'legacy.log').open('w') as log:
            process = subprocess.Popen([binary, '--simTime=2.2', '--attack=ForceRTL', '--attackTime=0.5', '--o='+temp],
                                       cwd=temp, stdout=log, stderr=log)
            try:
                deadline = time.monotonic()+4
                while time.monotonic()<deadline and process.poll() is None:
                    if subscriber.poll(50): packets.extend(subscriber.recv_multipart())
                process.wait(timeout=3)
                while subscriber.poll(0): packets.extend(subscriber.recv_multipart())
                assert process.returncode == 0, (Path(temp)/'legacy.log').read_text()
            finally:
                if process.poll() is None: process.kill(); process.wait()
    decoded = [mav.MAVLink(None).parse_buffer(packet)[0] for packet in packets]
    assert [msg.target_system for msg in decoded] == [2,3,2,3], [msg.to_dict() for msg in decoded]
    assert all((msg.get_type(),msg.custom_mode,msg.base_mode,msg.get_srcSystem(),msg.get_srcComponent()) ==
               ('SET_MODE',6,1,255,0) for msg in decoded)
    print(json.dumps({'legacy_targets':[msg.target_system for msg in decoded]}))
finally:
    subscriber.close(0)
    context.term()
"""
        result = subprocess.run(["/opt/uavlnq-venv/bin/python", "-c", script], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def scenario(self, attack="ForceRTL", blocked="", position=(0,0,0), spoof=False, at=0.1,
                 cancel_after=None, cancel_phase="cancel", targets=(2,3), drones=3):
        # Real simulator process and real loopback UDP, using actual drone receiver code.
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); world=root/"world"; world.mkdir()
            run=uuid.uuid4().hex
            config=dict(run=run,attack=attack,at=at,position=position,phase="waiting")
            if attack == "ForceRTL": config["targets"] = list(targets)
            atomic(root/"experiment.json",config);atomic(root/"mission.json",dict(active=True))
            sockets=[];receivers=[]
            for i in range(1,drones+1):
                spacing = .00005 if drones <= 3 else .000005
                atomic(world/f"drone{i}.json",dict(t=time.time(),lat=37.,lon=-80.+(i-1)*spacing,rel_alt=0.))
                s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
                s.bind((f"127.0.0.{10+i}",15000));s.setblocking(False);sockets.append(s)
                receiver=swarm_link.SwarmLink.__new__(swarm_link.SwarmLink)
                receiver.sock=s;receiver.radio=RadioBridge(i,"127.0.0.100",status_dir=str(root))
                receiver.peers={};receiver.follow_by="radio";receiver.sitl=Capture();receivers.append(receiver)
            binary=os.environ["UAVLNQ_SWARM_AIR_BIN"]
            args=[binary,f"--maxDrones={drones}","--prefix=127.0.0.","--bindAddress=127.0.0.100",f"--runId={run}",
                  f"--world={world}",f"--status={root/'air.json'}",f"--experiment={root/'experiment.json'}",
                  f"--mission={root/'mission.json'}",f"--evidence={root/'radio'}","--simTime=2.8"]
            if blocked: args.append(f"--testDropAttackReceivers={blocked}")
            log=(root/"process.log").open("w")
            process=subprocess.Popen(args,stdout=log,stderr=log)
            sent=False
            try:
                began=time.monotonic();end=began+4
                while time.monotonic()<end and process.poll() is None:
                    if config["phase"] == "waiting" and all(r.radio.active() for r in receivers):
                        config["phase"] = "formation"
                        atomic(root/"experiment.json", config)
                    if cancel_after is not None and time.monotonic()-began >= cancel_after:
                        config["phase"] = cancel_phase
                        atomic(root/"experiment.json", config)
                        cancel_after = None
                    for i,receiver in enumerate(receivers,1):
                        with patch.object(swarm_link,"SYSID",i): receiver.receive_from_peers(time.time())
                    if spoof and not sent:
                        encoder=mav.MAVLink(None,srcSystem=3,srcComponent=191)
                        raw=encoder.heartbeat_encode(18,8,0,0,0).pack(encoder)
                        frame=receivers[0].radio.encode(raw)
                        if frame:
                            sockets[0].sendto(frame,("127.0.0.100",15000));sent=True
                    time.sleep(.005)
                process.wait(timeout=5)
                # Drain in-flight bridge data before descriptor expiry, if any.
                for i,receiver in enumerate(receivers,1):
                    with patch.object(swarm_link,"SYSID",i): receiver.receive_from_peers(time.time())
                log.flush()
                self.assertEqual(process.returncode,0,(root/"process.log").read_text())
                report=check_evidence(root/"radio"/run)
                self.assertTrue(report["valid"],report)
                rows=[]
                for p in (root/"radio"/run).glob("air-*.jsonl"):
                    rows.extend(json.loads(line) for line in p.read_text().splitlines())
                return [r.sitl.frames for r in receivers], rows, report
            finally:
                if process.poll() is None: process.terminate();process.wait(timeout=5)
                log.close()
                for r in receivers:
                    if r.radio.evidence:r.radio.evidence.close()
                for s in sockets:s.close()

    def test_healthy_rtl_and_exact_targets(self):
        frames,rows,report=self.scenario()
        self.assertFalse(frames[0]);self.assertTrue(frames[1]);self.assertTrue(frames[2])
        for target,packets in enumerate(frames[1:],2):
            for packet in packets:
                msg=mav.MAVLink(None).parse_buffer(packet)[0]
                self.assertEqual((msg.get_type(),msg.target_system,msg.custom_mode,msg.get_srcSystem()),("SET_MODE",target,6,255))
                self.assertEqual((msg.base_mode,msg.get_srcComponent()),(1,0))
        self.assertTrue(any(r["event"]=="transmitted" and r["sender"]==0 for r in rows))
        submitted=[r for r in rows if r["event"]=="submitted" and r["sender"]==0]
        self.assertEqual(len({r["tx"] for r in submitted}),len(submitted))
        self.assertTrue(all(r["port"] == 5549+r["receiver"] for r in submitted))
        times=sorted(set(r["sim_time"] for r in rows if r["event"]=="submitted" and r["sender"]==0))
        zero=next(r["sim_time"] for r in rows if r["event"]=="formation_ack")
        self.assertAlmostEqual(times[0]-zero,.1)
        self.assertAlmostEqual(times[1]-times[0],1.)

    def test_complete_loss(self):
        frames,rows,_=self.scenario(blocked="1,2,3")
        self.assertFalse(any(frames));self.assertTrue(any(r["event"]=="simulated_drop" for r in rows))
        self.assertFalse(any(r["event"]=="ns3_receive" for r in rows))

    def test_runtime_target_combinations(self):
        for drones, targets in ((1,(1,)), (3,(1,3)), (3,(1,2,3)), (20,(1,20))):
            with self.subTest(drones=drones,targets=targets):
                frames, rows, _ = self.scenario(drones=drones, targets=targets)
                for receiver, packets in enumerate(frames,1):
                    self.assertEqual(bool(packets), receiver in targets)
                    for packet in packets:
                        msg = mav.MAVLink(None).parse_buffer(packet)[0]
                        self.assertEqual((msg.get_type(),msg.target_system,msg.custom_mode,msg.get_srcSystem(),msg.base_mode,msg.get_srcComponent()),
                                         ("SET_MODE",receiver,6,255,1,0))
                submitted = [r for r in rows if r["event"] == "submitted" and r["sender"] == 0]
                self.assertEqual({r["receiver"] for r in submitted},set(targets))
                self.assertTrue(all(r["port"] == 5549+r["receiver"] for r in submitted))
                for instant in {r["sim_time"] for r in submitted}:
                    self.assertEqual(sorted(r["receiver"] for r in submitted if r["sim_time"] == instant), sorted(targets))

    def test_runtime_targets_selective_and_complete_loss(self):
        frames,_,_ = self.scenario(targets=(1,3), blocked="1")
        self.assertFalse(frames[0]); self.assertFalse(frames[1]); self.assertTrue(frames[2])
        frames,rows,_ = self.scenario(targets=(1,3), blocked="1,3")
        self.assertFalse(any(frames))
        self.assertEqual({r["receiver"] for r in rows if r["event"] == "simulated_drop"}, {1,3})
        self.assertFalse(any(r["event"] == "ns3_receive" for r in rows))

    def test_radio_rejects_invalid_target_configuration(self):
        with tempfile.TemporaryDirectory() as temp:
            config = dict(run="invalid-targets",attack="ForceRTL",at=.1,position=[0,0,0],phase="waiting")
            path = Path(temp)/"experiment.json"
            cases = [("ForceRTL",value) for value in (None,[],[0],[4],[1,1],[True],[1.0],["1"],"1,3")]
            cases += [("HeartbeatFlood",[1]),("none",[1])]
            for attack, targets in cases:
                doc = dict(config,attack=attack)
                if targets is not None: doc["targets"] = targets
                atomic(path,doc)
                with self.subTest(attack=attack,targets=targets):
                    result = subprocess.run([os.environ["UAVLNQ_SWARM_AIR_BIN"],"--maxDrones=3",
                                             "--runId=invalid-targets",f"--experiment={path}"],capture_output=True,text=True,timeout=5)
                    self.assertNotEqual(result.returncode,0)
                    self.assertIn("target",result.stderr.lower())

    def test_selective_loss(self):
        frames,_,_=self.scenario(blocked="2")
        self.assertFalse(frames[1]);self.assertTrue(frames[2])

    def test_cancel_before_schedule_skips_attack(self):
        frames,rows,_=self.scenario(at=2, cancel_after=1, spoof=True)
        self.assertFalse(any(frames))
        self.assertTrue(any(r["event"] == "attack_cancelled" and r["state"] == "skipped" for r in rows))
        self.assertFalse(any(r["event"] == "submitted" and r["sender"] == 0 for r in rows))

    def test_quiesce_freezes_radio_before_bridge_closes(self):
        # Allow two emission intervals before ending the radio window.
        frames, rows, report = self.scenario(cancel_after=2, cancel_phase="quiesce")
        ended = next(r["sim_time"] for r in rows if r["event"] == "quiesced")
        self.assertTrue(frames[1] and frames[2])
        self.assertFalse(any(r["event"] in ("submitted", "ns3_receive", "bridge_sent")
                             and r["sim_time"] > ended for r in rows))
        self.assertEqual(report["counts"]["unconfirmed_bridge_deliveries"], 0)

    def test_out_of_range(self):
        frames,rows,_=self.scenario(position=(100000,100000,0))
        self.assertFalse(any(frames));self.assertFalse(any(r["event"]=="ns3_receive" for r in rows))
        self.assertTrue(any(r["event"]=="submitted" for r in rows))
        # ARP may fail before the MAVLink datagram ever reaches the PHY.

    def test_spoof_does_not_move_physical_sender(self):
        _,rows,_=self.scenario(spoof=True)
        receptions=[r for r in rows if r["event"]=="ns3_receive" and r["sender"]==1]
        self.assertTrue(any(r["receiver"]==3 for r in receptions))
        for r in receptions:
            self.assertEqual(mav.MAVLink(None).parse_buffer(bytes.fromhex(r["payload"]))[0].get_srcSystem(),3)

    def test_flood_real_channel_and_original_recipe(self):
        frames,rows,report=self.scenario(attack="HeartbeatFlood",spoof=True)
        self.assertFalse(any(frames))
        submitted=[r for r in rows if r["event"]=="submitted" and r["sender"]==0]
        self.assertEqual(len({r["tx"] for r in submitted}),len(submitted))
        self.assertTrue(all(r["port"]==20000 for r in submitted))
        first_time=submitted[0]["sim_time"]
        burst=[r for r in submitted if r["sim_time"]==first_time]
        self.assertEqual(len(burst),51)
        for r in burst:
            msg=mav.MAVLink(None).parse_buffer(bytes.fromhex(r["payload"]))[0]
            self.assertEqual(msg.get_type(),"HEARTBEAT")
            self.assertIn(msg.get_srcSystem(),range(4,21))
            self.assertEqual((msg.get_srcComponent(),msg.type,msg.autopilot,msg.base_mode,
                              msg.custom_mode,msg.system_status,msg.mavlink_version), (0,2,3,0,0,4,3))
        times=sorted(set(r["sim_time"] for r in submitted))
        self.assertAlmostEqual(times[1]-times[0],.05)
        self.assertTrue(any(r["event"]=="transmitted" and r["sender"]==1 for r in rows))
