#!/usr/bin/env bash
# Sprint 2 network: records the testbed network with tcpdump for a few seconds and reports which devices were heard.
set -uo pipefail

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
OUT="/data/network/capture-$(date +%Y%m%d_%H%M%S).pcap"
TMP="/tmp/capture.pcap"

# Record into /tmp first (always writable), with -Z root so tcpdump keeps permission to write the file.
echo "Recording $IFACE for ${SECS}s"
timeout "$SECS" tcpdump -i "$IFACE" -n -s 0 -Z root -w "$TMP" udp 2> /tmp/tcpdump.err
rc=$?
if [[ $rc -ne 0 && $rc -ne 124 ]]; then
    echo "ERROR: tcpdump stopped with code $rc:" >&2
    cat /tmp/tcpdump.err >&2
    exit 1
fi
cp "$TMP" "$OUT" && chown 1000:1000 "$OUT" && chmod 644 "$OUT"

echo
echo "UDP packets by source -> destination:port"
tcpdump -nr "$TMP" 2> /dev/null | awk '$2 == "IP" {
    src = $3; sub(/\.[0-9]+$/, "", src)
    dst = $5; sub(/:$/, "", dst); port = dst; sub(/.*\./, "", port); sub(/\.[0-9]+$/, "", dst)
    printf "  %-13s -> %s:%s\n", src, dst, port }' | sort | uniq -c | sort -rn | head -40

echo
MISSING=0
for ip in $EXPECT; do
    n="$(tcpdump -nr "$TMP" "host $ip" 2> /dev/null | wc -l)"
    if (( n > 0 )); then
        echo "SEEN    $ip  ($n packets)"
    else
        echo "MISSING $ip"
        MISSING=1
    fi
done
echo "Saved: $OUT  (open it in Wireshark to see each packet)"
exit "$MISSING"
