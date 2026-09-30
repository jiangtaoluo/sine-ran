#!/bin/bash
# 105: OAI UE pool reaches gateway-LAN media via UPF N6 and the 5G PE.
# SINE UT still uses media's default via GW 10.51.1.1.
#
#   oai-upf          10.51.1.0/24 via 192.168.70.140
#   sine-media-gsCQ  10.0.0.0/16 via 10.51.1.2
#   sine-5g-pe       10.0.0.0/16 via 192.168.70.134
#
# UPF SNATs the UE pool to 192.168.70.134 on eth0. That rewrite is kept for
# ext-dn / internet. Traffic to the gateway LAN is returned early so media
# sees 10.0.0.0/16 and uses the route above.
set -euo pipefail
UPF="${UPF_CONTAINER:-oai-upf}"
MEDIA="${MEDIA_CONTAINER:-sine-media-gsCQ}"
PE="${PE_CONTAINER:-sine-5g-pe}"
UE_POOL="${UE_POOL:-10.0.0.0/16}"
LAN_PREFIX="${LAN_PREFIX:-10.51.1.0/24}"
PE_LAN_IP="${PE_LAN_IP:-10.51.1.2}"
PE_CN_IP="${PE_CN_IP:-192.168.70.140}"
UPF_CN_IP="${UPF_CN_IP:-192.168.70.134}"

need() {
  docker inspect "$1" >/dev/null
}

need "$UPF"
need "$MEDIA"
need "$PE"

docker exec "$UPF" ip route replace "$LAN_PREFIX" via "$PE_CN_IP"
docker exec "$MEDIA" ip route replace "$UE_POOL" via "$PE_LAN_IP"
docker exec "$PE" ip route replace "$UE_POOL" via "$UPF_CN_IP"

# Insert once, ahead of `-s 10.0.0.0/24 -o eth0 -j SNAT`.
if ! docker exec "$UPF" iptables -t nat -C POSTROUTING -s "$UE_POOL" -d "$LAN_PREFIX" -j RETURN 2>/dev/null; then
  docker exec "$UPF" iptables -t nat -I POSTROUTING 1 -s "$UE_POOL" -d "$LAN_PREFIX" -j RETURN
fi

echo "----- UPF -----"
docker exec "$UPF" ip route get 10.51.1.10
echo "----- media -----"
docker exec "$MEDIA" ip route get 10.0.0.4
echo "----- PE -----"
docker exec "$PE" ip route get 10.0.0.4
