# Guide
Start the database by running:
```bash
docker compose -f docker-compose.postgres.yaml up -d
```

Remove the container and start fresh by running:
```bash
docker compose -f docker-compose.postgres.yaml down
```
> [!TIP]
> If you are having issues with the password and need a full refresh of the database, add the `-v` flag after `down` to completely remove the docker volume and container. This should reset the entire container.

Additionally, after changing `postgres.env`, be sure not to track the changes by running:
```bash
git update-index --assume-unchanged postgres.env
```

# Database Client
| Script | Description |
|---|---|
|`test.sh`|Runs a simple test to log `drone1` world data.|
