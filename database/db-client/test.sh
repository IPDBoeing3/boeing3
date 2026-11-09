docker run --rm \
  --env-file ../postgres.env \
  --network database_default \
  -v "./scripts:/app/db-client:ro" \
  -v boeing3_runs:/data:ro \
  boeing3-base:local \
  python3 /app/db-client/log_world_drone1.py
