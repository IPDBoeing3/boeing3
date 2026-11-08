# Guide
Start the database by running:
```bash
docker compose -f docker-compose.database.yaml up -d
```

Remove the container and start fresh by running:
```bash
docker compose -f docker-compose.database.yaml down
```
> [!TIP]
> If you are having issues with the password and need a full refresh of the database, add the `-v` flag after `down` to completely remove the docker volume and container. This should reset the entire container.
