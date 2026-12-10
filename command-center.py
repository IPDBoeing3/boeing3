#!/usr/bin/env python

# system libs
import sys
import subprocess
import time
from pathlib import Path
import re

# Ardupilot & Simulation
# from pymavlink import mavutil

# CLI options config
import click

# config libs
import yaml
import json
from cerberus import Validator

schema_text = \
""" 
n_drones:
  type: integer
  min: 1
  max: 20
  required: true
radio:
  type: string
  default: ns3

mission:
  type: dict
  required: true
  schema:
    name:
        type: string
        required: true
   
attack:
  type: dict
  schema:
    name:
        type: string
        required: true
        default: none
    pos:
        type: dict
        default: {}
        schema:
            relative_x:
                type: integer
                default: 0
            relative_y:
                type: integer
                default: 0
            relative_z:
                type: integer
                default: 0
    exec_at:
        type: integer
        min: 0
        default: 0
    targets:
        type: list
        schema:
            type: integer
            min: 1
            max: 20

runtime_limit:
  type: integer
  min: 0
  required: true
"""

PROJECT_ROOT = Path(__file__).resolve().parent
RUN_FILE = Path("network/swarm.sh") 
EXPERIMENT_RESULTS = PROJECT_ROOT / "experiment-results"

# parse config file and perform necessary validation checks
def load_config(config_file: Path) -> dict:
    """parses the provided configuration file

    Args:
        config_file (Path): path to config file

    Raises:
        click.ClickException: Error if YAML file is invalid
        click.ClickException: Error if YAML file does not exist

    Returns:
        dict: parsed YAML config file
    """
    # parse config file
    try:
        with open(config_file, 'r') as cf:
            config = yaml.safe_load(cf)
    except yaml.YAMLError as exc:
        raise click.ClickException(f"Invalid YAML: {exc}") from exc
    except OSError as exc:
        raise click.ClickException(f"Cannot read config: {exc}") from exc
    
    if not isinstance(config, dict):
        raise click.ClickException("Config file is empty or is not a YAML mapping (key: value pairs)")

    # validate YAML config file against schema
    schema = yaml.safe_load(schema_text)
    validator = Validator(schema)
    if not validator.validate(config, normalize=True): raise ValueError(validator.errors) 
    return config

def timestamped_echo(line: str, start_time: float) -> None:
    """Print one output line with a local wall-clock timestamp."""
    elapsed = time.monotonic() - start_time
    hours, remainder = divmod(elapsed, 3600)
    minutes, seconds = divmod(remainder, 60)
    runtime = f"{int(hours):02d}:{int(minutes):02d}:{seconds:06.3f}"
    click.echo(f"[{runtime}] {line}")

def stream_process_output(process: subprocess.Popen[str], start_time: float) -> list[str]:
    """Stream combined subprocess output while retaining it for parsing."""
    output_lines: list[str] = []

    assert process.stdout is not None
    for line in process.stdout:
        line = line.rstrip("\r\n")
        output_lines.append(line)
        timestamped_echo(line, start_time)

    return output_lines

def run_config(config: dict) -> int:
    """Runs the experiment with the given config

    Args:
        config (dict): The experiment config

    Raises:
        click.ClickException: Raise exception if swarm.sh is not found

    Returns:
        int: UUID of experiment
    """
    if not (PROJECT_ROOT / RUN_FILE).is_file():
        raise click.ClickException(f"swarm.sh not found: {RUN_FILE}")

    attack = config.get("attack", {})
    position = attack.get("pos", {})
    attacker_position = ",".join(
        str(position.get(axis, 0))
        for axis in ("relative_x", "relative_y", "relative_z")
    )

    # build the run command
    command = [
        "bash", RUN_FILE.as_posix(),
        "run", config["mission"]["name"],
        "--drones", str(config["n_drones"]),
        "--attack", attack.get("name", "none"),
        "--at", str(attack.get("exec_at", 0)),
        "--attacker-position", attacker_position,
        "--timeout", str(config["runtime_limit"]),
    ]
    # ForceRTL needs the drones to send home; default to every follower (drones 2..n), as UAVLnQ's run did
    if attack.get("name") == "ForceRTL":
        targets = attack.get("targets") or list(range(2, config["n_drones"] + 1)) or [1]
        command += ["--targets", ",".join(str(t) for t in targets)]

    # execute the experiment
    click.echo(f"Running: {' '.join(command)}")
    start_time = time.monotonic()
    process = subprocess.Popen(
        command,
        cwd=PROJECT_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    # Stream each line immediately with a timestamp while retaining output
    # for run-ID parsing after the experiment exits.
    output_lines = stream_process_output(process, start_time)
    returncode = process.wait()
    
    # get the UUID folder (swarm.sh prints the report path when a run finishes)
    match = re.search(r"experiment-results/([^/]+)/report\.md", output_lines[-1] if output_lines else "")
    if not match:
        raise click.ClickException(
            f"The experiment did not produce a result (swarm.sh exit code {returncode}); see the output above")

    return match.group(1)

def read_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)

def print_experiment_result(run_id: str, report_file: Path, manifest_file: Path, final_state_file: Path,
):
    """Read report.json, manifest.json, and final-state.json from the same run."""

    report = read_json(report_file)
    manifest = read_json(manifest_file)
    final_state = read_json(final_state_file)

    # run_id = report.get("run", report_file.parent.name)
    for name, value in (
        ("manifest.json", manifest["run"]),
        ("final-state.json", final_state["experiment"]["run"]),
    ):
        if value is not None and value != run_id:
            raise ValueError(f"{name} belongs to run {value}, not {run_id}")

    config = manifest.get("config", {})
    attack = config.get("attack", "none")
    attack_state = report.get("attack_state", "unknown")
    counts = report.get("counts", {})
    attack_receivers = report.get("attack_counts_by_receiver", {})
    valid = report.get("valid")
    status = "VALID" if valid is True else "INVALID" if valid is False else "UNKNOWN"

    def field(label: str, value: object):
        print(f"{label:<25} {value}")

    print("\n" + "=" * 64)
    print("UAV SITL EXPERIMENT RESULT")
    print("=" * 64)
    field("Run ID:", run_id)
    field("Mission:", manifest.get("mission", "unknown"))
    field("Drones configured:", manifest.get("drones", "unknown"))
    field("Run validity:", status)

    print("\nATTACK")
    field("Configured attack:", attack)
    if attack not in (None, "none"):
        field("Scheduled start:", f"{config.get('at', 'unknown')} s after formation")
        position = config.get("position")
        field("Attacker position:", ", ".join(map(str, position)) if isinstance(position, list) else position or "unknown")
    field("Reported state:", attack_state)
    if attack in (None, "none"):
        outcome = "Not applicable: no attack configured"
    elif valid is not True:
        outcome = "Inconclusive: experiment invalid"
    else:
        outcome = "Undetermined: verify attack delivery and UAV behavior in the artifacts"
    field("Attack outcome:", outcome)
    if attack_receivers:
        print("  Receiver evidence (report counts; not proof of success):")
        for receiver, evidence in sorted(attack_receivers.items()):
            print(f"    {receiver}: {json.dumps(evidence, sort_keys=True)}")
    else:
        print("  No per-receiver attack evidence reported.")

    print("\nRADIO / RUN INTEGRITY")
    for label, key in (
        ("Submitted:", "submitted"),
        ("Transmitted:", "transmitted"),
        ("Bridge deliveries:", "bridge_sent"),
        ("Unconfirmed deliveries:", "unconfirmed_bridge_deliveries"),
    ):
        field(label, counts.get(key, "not reported"))
    field("Bridge send drops:", report.get("bridge_send_drops", "not reported"))
    lag = report.get("max_simulation_lag_s")
    field("Maximum simulation lag:", f"{lag:.3f} s" if isinstance(lag, (int, float)) else "not reported")

    print("\nFINAL UAV OBSERVATIONS (snapshot, not proof of attack effect)")
    drones = sorted(
        ((name, state) for name, state in final_state.items() if name.startswith("drone") and isinstance(state, dict)),
        key=lambda item: item[0],
    )
    if not drones:
        print("  No drone snapshots available.")
    for name, state in drones:
        print(
            f"  {name}: flight={state.get('flight', 'unknown')}, "
            f"mode={state.get('mode', 'unknown')}, "
            f"armed={state.get('armed', 'unknown')}, "
            f"autopilot={state.get('autopilot', 'unknown')}"
        )

    errors = report.get("errors", [])
    if errors:
        print("\nVALIDITY ERRORS")
        for error in errors:
            print(f"  - {error}")

    print("\nREPRODUCIBILITY / ARTIFACTS")
    field("Report:", report_file)
    field("Manifest:", manifest_file)
    field("Final state:", final_state_file)
    print("GCS/QGC observations are outside the modeled radio channel.")
    print("A valid run alone does not establish attack success.")
    print("=" * 64)

@click.command()
@click.argument(
    "config_file",
    type=click.Path(
        path_type=Path,
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
    ),
    help="file path to the test configuration."
)
def app_main(config_file: Path):
    try:
        config = load_config(config_file)
        UUID = run_config(config)
    except ValueError as e:
        print(f"app_main(): YAML file incorrectly configured!\n{e}")
        sys.exit(1)  # stop here: no run was started, so there is no result to print

    experiment_result_folder = EXPERIMENT_RESULTS / UUID 
    print_experiment_result(UUID,
                            report_file=experiment_result_folder / "report.json",
                            manifest_file=experiment_result_folder / "manifest.json",
                            final_state_file=experiment_result_folder / "final-state.json"
                            )

if __name__ == "__main__":
    app_main()