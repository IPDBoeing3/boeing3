#!/usr/bin/env python

# Ardupilot & Simulation
from pymavlink import mavutil

# File IO
import yaml
from pathlib import Path

import click

from cerberus import Validator

schema_text = """ 
n_drones:
  type: integer
  min: 1
  max: 20
  required: true
radio:
  type: string
  required: true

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
  required: true
  schema:
    name:
        type: string
        required: true
    exec_at:
        type: integer
        min: 0
        required: true
    file:
        type: string
        required: true

runtime_seconds:
  type: integer
  min: 0
  required: true
"""

def load_config(config_file: str):
    # read file
    try:
        with open(config_file, 'r') as cf:
            config = yaml.safe_load(cf)
    except yaml.YAMLError:
        raise click.ClickException(f"Invalid YAML: {exc}") from exc
    except OSError as exc:
        raise click.ClickException(f"Cannot read config: {exc}") from exc
    
    schema = yaml.safe_load(schema_text)
    v = Validator(schema)
    if not v.validate(config):
        print(type(v.errors))

    # parse file
    # n_drones = require_mapping(config["drones"], "drones")
    # attack = config["attack"]
    # print(attack)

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
)
def app_main(config_file: Path):
    load_config(config_file)

if __name__ == "__main__":
    app_main()