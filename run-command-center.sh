CONFIG_FILE="$1"
CONFIG_CONTAINER="/boeing3/${CONFIG_FILE#./}"

docker run --rm \
  --name command-center-app \
  --user 0:0 \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v boeing3_runs:/data \
  -v "./network:/boeing3/network:ro" \
  -v "./app/command-center.py:/boeing3/app/command-center.py:ro" \
  -v "$CONFIG_FILE:$CONFIG_CONTAINER:ro" \
  boeing3-base:local \
  python3 /boeing3/app/command-center.py "$CONFIG_CONTAINER" \