#!/bin/bash
# 105: if sine-5g-pe lost sine_lan_gsCQ (no 10.51.1.2), reconnect without
# recreating the PE. Invoked by systemd timer as a safety net after GW>>> add.
set -euo pipefail
PE="${PE_CONTAINER:-sine-5g-pe}"
LAN_NET="${LAN_NET:-sine_lan_gsCQ}"
PE_LAN_IP="${PE_LAN_IP:-10.51.1.2}"
CN_NET="${CN_NET:-oai-cn5g-public-net}"
PE_CN_IP="${PE_CN_IP:-192.168.70.140}"
SCRIPT="${SINE_5G_EBGP:-/usr/local/sbin/sine-5g-ebgp.sh}"

if ! docker inspect "$PE" >/dev/null 2>&1; then
  exit 0
fi
if docker exec "$PE" ip -4 addr show 2>/dev/null | grep -q "inet ${PE_LAN_IP}/"; then
  exit 0
fi
echo "PE $PE missing $PE_LAN_IP on $LAN_NET; rejoining"
if docker network inspect "$LAN_NET" >/dev/null 2>&1; then
  docker network connect --ip "$PE_LAN_IP" "$LAN_NET" "$PE" 2>/dev/null \
    || docker network connect --ip "$PE_LAN_IP" "$LAN_NET" "$PE"
fi
if ! docker exec "$PE" ip -4 addr show 2>/dev/null | grep -q "inet ${PE_CN_IP}/"; then
  docker network connect --ip "$PE_CN_IP" "$CN_NET" "$PE" 2>/dev/null || true
fi
if [ -x "$SCRIPT" ]; then
  # Refresh eBGP + upf-media routes after NIC is back.
  bash "$SCRIPT" || true
elif [ -x /home/jet5g/glue/baselines/105-colocated/ground-ebgp/sine-5g-ebgp.sh ]; then
  bash /home/jet5g/glue/baselines/105-colocated/ground-ebgp/sine-5g-ebgp.sh || true
fi
if docker exec "$PE" ip -4 addr show 2>/dev/null | grep -q "inet ${PE_LAN_IP}/"; then
  echo "PE $PE LAN OK ($PE_LAN_IP)"
  exit 0
fi
echo "PE $PE still missing $PE_LAN_IP" >&2
exit 1
