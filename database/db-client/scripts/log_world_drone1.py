import os
import json
from time import sleep
from pathlib import Path

import psycopg

# path to the ardupilot world
world_path = Path("/data/world/drone1.json")

# connect to posgres database
with psycopg.connect(
    host=os.environ["PGHOST"],
    port=os.environ["PGPORT"],
    dbname=os.environ["PGDATABASE"],
    user=os.environ["PGUSER"],
    password=os.environ["POSTGRES_PASSWORD"],
) as conn:
    # read drone1.json and log the data
    while True:
        try:
            with world_path.open() as file:
                data = json.load(file)

            # add drone data to the database
            with conn.cursor() as cur:
                cur.execute("INSERT INTO TELEMETRY (drone_id, data) VALUES (%s, %s::jsonb)",
                            ("drone1", json.dumps(data)))
            conn.commit()

            print(json.dumps(data, indent=2))
        except (FileNotFoundError, json.JSONDecodeError) as err:
            print("error occured!") 

        # poll json file every .5 seconds
        sleep(1)

#            cur.execute("SELECT * FROM TELEMETRY")
#            print(" | ".join(column.name for column in cur.description))
#            for row in cur:
#                print(" | ".join(map(str, row)))
