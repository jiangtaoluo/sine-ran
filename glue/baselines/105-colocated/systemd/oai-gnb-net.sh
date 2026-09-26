#!/bin/bash
# Attach host gNB to the CN docker bridge. Not used for satellite / SINE.
set -euo pipefail
IFACE="${OAI_CN_BRIDGE:-oai-cn5g}"
ADDR="${GNB_NG_ADDR:-192.168.70.190/26}"
AMF="${AMF_ADDR:-192.168.70.132}"

for _ in $(seq 1 60); do
  if ip link show "$IFACE" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
ip link show "$IFACE" >/dev/null

ip addr add "$ADDR" dev "$IFACE" 2>/dev/null || true
ip link set "$IFACE" promisc on

for _ in $(seq 1 30); do
  if ping -c 1 -W 1 "$AMF" >/dev/null 2>&1; then
    exit 0
  fi
  sleep 1
done
echo "AMF $AMF not reachable yet; starting gNB anyway" >&2
exit 0
