#!/usr/bin/env python

# system libs
import os, sys
import subprocess
from pathlib import Path

# Ardupilot & Simulation
from pymavlink import mavutil

# CLI options config
import click

# config libs
import yaml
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
    file:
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
    file:
        type: string
        required: true

runtime_limit:
  type: integer
  min: 0
  required: true
"""

# PROJECT_ROOT = Path(__file__).resolve().parent
RUN_FILE = Path("network/swarm.sh") 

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
    except yaml.YAMLError:
        raise click.ClickException(f"Invalid YAML: {exc}") from exc
    except OSError as exc:
        raise click.ClickException(f"Cannot read config: {exc}") from exc
    
    # validate YAML config file against schema
    schema = yaml.safe_load(schema_text)
    validator = Validator(schema)
    if not validator.validate(config, normalize=True): raise ValueError(validator.errors) 
    return config

def run_config(config: dict) -> int:
    if not RUN_FILE.is_file():
        raise click.ClickException(f"swarm.sh not found: {RUN_FILE}")

    attack = config.get("attack", {})
    position = attack.get("pos", {})
    attacker_position = ",".join(
        str(position.get(axis, 0))
        for axis in ("relative_x", "relative_y", "relative_z")
    )

    command = [
        "bash", RUN_FILE.as_posix(),
        "run", config["mission"]["name"],
        "--drones", str(config["n_drones"]),
        "--attack", attack.get("name", "none"),
        "--at", str(attack.get("exec_at", 0)),
        "--attacker-position", attacker_position,
        "--timeout", str(config["runtime_limit"]),
    ]

    click.echo(f"Running: {' '.join(command)}")
    subprocess.Popen(command).returncode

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
        run_config(config)
    except ValueError as e:
        print(f"app_main(): YAML file incorrectly configured!\n{e}")

if __name__ == "__main__":
    app_main()