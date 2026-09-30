#!/bin/bash
# Ground static: GS LAN (10.51.1.0/24) <-> 5G (192.168.70.128/26) on host 105.
# Does not install a FDL/USL route. More-specific /26 beats a later
# 192.168.0.0/16 via satellite.
set -euo pipefail
GW="${GW_CONTAINER:-sine-gw-gsCQ}"
VIA="${GROUND_VIA:-10.51.1.254}"
CN="${CN_NET:-192.168.70.128/26}"
LAN="${LAN_NET:-10.51.1.0/24}"

host_iptables() {
  if [ "$(id -u)" -eq 0 ] && command -v iptables >/dev/null; then
    "$@"
    return
  fi
  docker run --rm --privileged --pid=host --net=host \
    --entrypoint nsenter "${NSENTER_IMAGE:-sine-gw}" -t 1 -m -n -- "$@"
}

ensure_fwd_rule() {
  local src=$1 dst=$2
  if host_iptables iptables -C DOCKER-USER -s "$src" -d "$dst" -j ACCEPT 2>/dev/null; then
    return 0
  fi
  host_iptables iptables -I DOCKER-USER -s "$src" -d "$dst" -j ACCEPT
}

if ! docker inspect "$GW" >/dev/null 2>&1; then
  echo "container $GW not running" >&2
  exit 1
fi

docker exec "$GW" ip route replace "$CN" via "$VIA"
# Zebra static (not BGP network). Do not redistribute into FDL.
docker exec "$GW" vtysh \
  -c "configure terminal" \
  -c "ip route $CN $VIA" \
  -c "end" >/dev/null

ensure_fwd_rule "$LAN" "$CN"
ensure_fwd_rule "$CN" "$LAN"

echo "GW $GW: $CN via $VIA"
docker exec "$GW" ip route get 192.168.70.132
echo "host DOCKER-USER $LAN <-> $CN ACCEPT"
