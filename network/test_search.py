import contextlib
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import experiment
from search_mission import DETECTION_RADIUS_M, score_log, score_run, segment_distance, sweep_waypoints


def sample(kind, time, **fields):
    return SimpleNamespace(get_type=lambda: kind, TimeUS=time, **fields)


class SearchTests(unittest.TestCase):
    def test_leader_sweep_alternates_north_south_passes_12_metres_apart(self):
        route = list(sweep_waypoints())
        self.assertEqual(len(route), 18)
        self.assertEqual(route[0], (0, 0))
        self.assertEqual(route[-1], (100, 96))
        for column, east in enumerate(range(0, 100, 12)):
            with self.subTest(column=column):
                edges = (0, 100) if column % 2 == 0 else (100, 0)
                self.assertEqual(route[2 * column:2 * column + 2], [(edge, east) for edge in edges])

    def test_distance_between_samples_includes_exact_boundary(self):
        self.assertEqual(segment_distance((5, DETECTION_RADIUS_M), (0, 0, 20), (10, 0, 20)),
                         DETECTION_RADIUS_M)

    def test_ground_section_of_takeoff_does_not_count(self):
        self.assertEqual(segment_distance((0, 0), (0, 0, 0), (10, 0, 1)), 5)

    def test_return_leg_counts_but_log_gap_does_not(self):
        arm = sample("ARM", 0, ArmState=1)
        outbound = sample("POS", 100_000, Lat=0, Lng=0, RelHomeAlt=20)
        home = sample("POS", 600_000, Lat=0, Lng=10 / 111_320, RelHomeAlt=15)
        disarm = sample("ARM", 700_000, ArmState=0)
        self.assertEqual(score_log([arm, outbound, home, disarm], (0, 0), (5, 0), False), (0, True))
        home.TimeUS = 2_000_000
        self.assertEqual(score_log([arm, outbound, home], (0, 0), (5, 0), True), (5, False))

    def test_stopped_aircraft_can_be_scored_without_disarm(self):
        arm = sample("ARM", 0, ArmState=1)
        pos = sample("POS", 100_000, Lat=0, Lng=0, RelHomeAlt=20)
        self.assertEqual(score_log([arm, pos], (0, 0), (10, 0), False), (10, False))
        self.assertEqual(score_log([arm, pos], (0, 0), (10, 0), True), (10, True))

    def test_point_validation(self):
        self.assertEqual(experiment.parse_args(["run", "search", "--point", "0,100"]).point, [0, 100])
        for point in ("101,20", "nan,0", "30", "3,2,1"):
            with self.subTest(point=point), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    experiment.parse_args(["run", "search", "--point", point])

    def test_any_participant_can_find_the_point(self):
        def logs(folder, _):
            return [folder / "00000001.BIN"]

        def open_log(path):
            drone = Path(path).parent.parent.name
            north = {"drone1": 20, "drone2": 50, "drone4": 85}[drone]
            reader = Mock()
            reader.recv_match.side_effect = [
                sample("ARM", 0, ArmState=1),
                sample("POS", 100_000, Lat=north / 111_320, Lng=0, RelHomeAlt=20),
                sample("ARM", 200_000, ArmState=0),
                None,
            ]
            return reader

        pymavlink = SimpleNamespace(mavutil=SimpleNamespace(mavlink_connection=open_log))
        with patch.dict(sys.modules, pymavlink=pymavlink), patch.object(Path, "glob", logs):
            self.assertEqual(score_run("/data", (0, 0), (0, 85), [1, 2], [])["status"], "SEARCH FAIL")
            self.assertEqual(score_run("/data", (0, 0), (0, 85), [1, 2, 3], [])["status"], "INSUFFICIENT DATA")
            result = score_run("/data", (0, 0), (0, 85), [1, 2, 3, 4], [])
            self.assertEqual(result["status"], "SEARCH SUCCESS")
            self.assertEqual(result["closest_drone"], 4)

    def test_runner_waits_for_survivors_and_bounds_unknown_state(self):
        for stopped_id in (1, 2, None):
            with self.subTest(stopped=stopped_id):
                args = SimpleNamespace(drones=3, point=[5, 5], timeout=600)
                swarm = Mock()
                origin = [37.2296, -80.4139]
                missing = stopped_id or 1
                survivor = 2 if missing == 1 else 1
                live = "".join(f"{i}\n" for i in (1, 2, 3) if i != stopped_id)
                state = {"mission": {"params": {"origin": origin}}}

                def wait_for(predicate, timeout, label, health):
                    self.assertFalse(health)
                    if label == "Running search":
                        self.assertGreater(timeout, 0)
                        self.assertLessEqual(timeout, 600)
                        for i in (1, 2, 3):
                            if i != missing:
                                flying = "MISSION" if i == 1 else "FOLLOWING"
                                state[f"drone{i}"] = {"updated": experiment.time.time(), "armed": i == survivor,
                                                       "flight": flying if i == survivor else "LANDED"}
                        self.assertFalse(predicate(state))
                        self.assertNotIn(call("land"), swarm.call_args_list)
                        state[f"drone{survivor}"].update(armed=False, flight="LANDED")
                        self.assertEqual(predicate(state), stopped_id is not None)
                        if stopped_id is None:
                            raise TimeoutError(label)
                    elif label == "Landing surviving drones":
                        self.assertEqual(timeout, 300)

                result = dict(status="SEARCH SUCCESS", incomplete_drones=[])
                with contextlib.ExitStack() as stack:
                    stack.enter_context(patch.object(experiment, "call", return_value=SimpleNamespace(returncode=0, stdout=live)))
                    stack.enter_context(patch.object(experiment, "snapshot", return_value=state))
                    helper = stack.enter_context(patch.object(experiment, "helper", return_value=json.dumps(result)))
                    stack.enter_context(patch.object(Path, "write_text"))
                    stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                    stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                    code = experiment.run_search(args, {"run": "test"}, Path("test-output"), Mock(), swarm, wait_for, Mock())
                self.assertEqual(code, 0 if stopped_id else 1)
                swarm.assert_any_call("start", "search", "3")
                self.assertEqual(json.loads(helper.call_args.kwargs["data"])["stopped"],
                                 [stopped_id] if stopped_id else [])


if __name__ == "__main__":
    unittest.main()
