#!/usr/bin/env bash
# Sprint 2 network: records the testbed network with tshark for a few seconds and reports which devices were heard.
set -euo pipefail

SECS="${CAPTURE_SECONDS:-20}"
EXPECT="${EXPECT_IPS:-172.28.0.10 172.28.0.11 172.28.0.12 172.28.0.13}"

# The bridge for boeing3_net is the host interface that owns the gateway address 172.28.0.1.
IFACE="$(ip -o -4 addr show | awk '$4 ~ /^172\.28\.0\.1\// {print $2; exit}')"
if [[ -z "$IFACE" ]]; then
    echo "ERROR: boeing3_net is not up. Start the network first: bash network/swarm.sh up" >&2
    exit 1
fi

if [[ ! -d /data/network ]]; then
    mkdir -p /data/network
    chown 1000:1000 /data/network
fi
OUT="/data/network/capture-$(date +%Y%m%d_%H%M%S).pcapng"
echo "Recording $IFACE for ${SECS}s -> $OUT"
tshark -q -i "$IFACE" -f udp -a "duration:$SECS" -w "$OUT" 2>/dev/null
chmod 644 "$OUT"

echo
echo "UDP packets by source -> destination:port"
tshark -r "$OUT" -T fields -e ip.src -e ip.dst -e udp.dstport 2>/dev/null \
    | awk '{printf "  %-13s -> %s:%s\n", $1, $2, $3}' | sort | uniq -c | sort -rn | head -40

echo
MISSING=0
for ip in $EXPECT; do
    n="$(tshark -r "$OUT" -Y "ip.src==$ip" 2>/dev/null | wc -l)"
    if (( n > 0 )); then
        echo "SEEN    $ip  ($n packets)"
    else
        echo "MISSING $ip"
        MISSING=1
    fi
done
echo "Saved: $OUT  (open it in Wireshark to see each packet)"
exit "$MISSING"
