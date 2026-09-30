#!/bin/bash
# 105: 5G PE (AS 65200) eBGP with sine-gw-gsCQ (AS 65101).
# PE is dual-homed. GW is not.
set -euo pipefail
PE="${PE_CONTAINER:-sine-5g-pe}"
GW="${GW_CONTAINER:-sine-gw-gsCQ}"
PE_LAN_IP="${PE_LAN_IP:-10.51.1.2}"
PE_CN_IP="${PE_CN_IP:-192.168.70.140}"
GW_LAN_IP="${GW_LAN_IP:-10.51.1.1}"
LAN_NET="${LAN_NET:-sine_lan_gsCQ}"
CN_NET="${CN_NET:-oai-cn5g-public-net}"
GW_ASN="${GW_ASN:-65101}"
PE_ASN="${PE_ASN:-65200}"
CN_PREFIX="${CN_PREFIX:-192.168.70.128/26}"
LAN_PREFIX="${LAN_PREFIX:-10.51.1.0/24}"
IMAGE="${PE_IMAGE:-sine-gw}"
FRR_SRC="${FRR_SRC:-/home/jet5g/sine-5g-pe/frr}"

host_cmd() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
    return
  fi
  docker run --rm --privileged --pid=host --net=host \
    --entrypoint nsenter sine-gw -t 1 -m -n -- "$@"
}

pe_has_ip() {
  docker exec "$PE" ip -4 addr show 2>/dev/null | grep -q "inet $1/"
}

connect_pe_net() {
  local net="$1" ip="$2"
  if pe_has_ip "$ip"; then
    return 0
  fi
  # Bridge recreate can leave a stale membership without the address.
  docker network disconnect "$net" "$PE" 2>/dev/null || true
  docker network connect --ip "$ip" "$net" "$PE"
}

ensure_pe() {
  mkdir -p "$FRR_SRC"
  local here
  here="$(cd "$(dirname "$0")" && pwd)"
  if [ -f "$here/pe/frr.conf" ]; then
    cp -f "$here/pe/daemons" "$here/pe/frr.conf" "$here/pe/vtysh.conf" "$FRR_SRC/"
  fi
  if [ ! -f "$FRR_SRC/frr.conf" ]; then
    echo "missing $FRR_SRC/frr.conf (copy pe/ or run install.sh)" >&2
    exit 1
  fi
  chmod 644 "$FRR_SRC"/* || true

  if docker inspect "$PE" >/dev/null 2>&1; then
    # GW>>> add often recreates sine_lan_gsCQ and drops PE's LAN NIC.
    # Reconnect in place; only recreate when the container itself is gone.
    connect_pe_net "$LAN_NET" "$PE_LAN_IP" || true
    connect_pe_net "$CN_NET" "$PE_CN_IP" || true
    if pe_has_ip "$PE_LAN_IP" && pe_has_ip "$PE_CN_IP"; then
      echo "PE $PE already dual-homed ($PE_LAN_IP + $PE_CN_IP)"
      return 0
    fi
    echo "PE $PE incomplete after reconnect; recreating" >&2
    docker rm -f "$PE" >/dev/null
  fi
  docker run -d \
    --name "$PE" \
    --hostname "$PE" \
    --restart unless-stopped \
    --cap-add NET_ADMIN \
    --cap-add NET_RAW \
    --cap-add SYS_ADMIN \
    --sysctl net.ipv4.ip_forward=1 \
    --sysctl net.ipv4.conf.all.rp_filter=0 \
    --sysctl net.ipv4.conf.default.rp_filter=0 \
    --network "$LAN_NET" \
    --ip "$PE_LAN_IP" \
    -v "$FRR_SRC:/etc/frr" \
    --entrypoint /usr/lib/frr/docker-start \
    "$IMAGE" >/dev/null
  docker network connect --ip "$PE_CN_IP" "$CN_NET" "$PE"
}

ensure_return_fwd() {
  if host_cmd iptables-save 2>/dev/null | grep -q "sine-5g-ebgp"; then
    return 0
  fi
  # Return path: CN default via 70.129 (host) to 10.51.1.0/24.
  host_cmd iptables -I DOCKER-USER -s "$CN_PREFIX" -d "$LAN_PREFIX" \
    -m comment --comment sine-5g-ebgp -j ACCEPT
  host_cmd iptables -I DOCKER-USER -s "$LAN_PREFIX" -d "$CN_PREFIX" \
    -m comment --comment sine-5g-ebgp -j ACCEPT
}

apply_gw() {
  docker inspect "$GW" >/dev/null
  docker exec "$GW" sh -c "ip route del $CN_PREFIX via 10.51.1.254 2>/dev/null || true"
  docker exec "$GW" vtysh -c "configure terminal" -c "no ip route $CN_PREFIX 10.51.1.254" -c "end" >/dev/null || true
  # Keep this peer in sine_bgp.peers so FDL flap does not `no router bgp`.
  docker exec "$GW" sh -c "
    f=/etc/frr/sine_bgp.peers
    touch \$f
    tmp=\$(mktemp)
    awk -v p='$PE_LAN_IP' 'NF && \$1 !~ /^#/ && \$1 != p {print}' \$f > \$tmp
    echo '$PE_LAN_IP $GW_ASN $PE_ASN $LAN_PREFIX' >> \$tmp
    mv \$tmp \$f
    chown frr:frr \$f 2>/dev/null || true
  "
  docker exec -i "$GW" vtysh <<EOF
terminal length 0
configure terminal
no ip prefix-list PL_TO_5G
no ip prefix-list PL_FROM_5G
no ip prefix-list PL_TO_FDL
ip prefix-list PL_TO_5G seq 5 permit $LAN_PREFIX
ip prefix-list PL_FROM_5G seq 5 permit $CN_PREFIX
ip prefix-list PL_TO_FDL seq 5 deny $CN_PREFIX
ip prefix-list PL_TO_FDL seq 10 permit any
router bgp $GW_ASN
 neighbor $PE_LAN_IP remote-as $PE_ASN
 neighbor $PE_LAN_IP description 5G-PE
 neighbor $PE_LAN_IP timers 3 9
 neighbor $PE_LAN_IP advertisement-interval 1
 address-family ipv4 unicast
  neighbor $PE_LAN_IP activate
  neighbor $PE_LAN_IP next-hop-self
  neighbor $PE_LAN_IP prefix-list PL_TO_5G out
  neighbor $PE_LAN_IP prefix-list PL_FROM_5G in
 exit-address-family
end
EOF
  local fdl
  fdl=$(docker exec "$GW" sh -c "awk 'NF && \$1 !~ /^#/ {print \$1}' /etc/frr/sine_bgp.peers" || true)
  for peer in $fdl; do
    [ "$peer" = "$PE_LAN_IP" ] && continue
    docker exec "$GW" vtysh \
      -c "configure terminal" \
      -c "router bgp $GW_ASN" \
      -c "address-family ipv4 unicast" \
      -c "neighbor $peer prefix-list PL_TO_FDL out" \
      -c "end" >/dev/null || true
  done
}

echo "PE $PE $PE_LAN_IP (LAN) $PE_CN_IP (CN) AS $PE_ASN"
ensure_pe
ensure_return_fwd
sleep 8
apply_gw
echo "----- PE bgp -----"
docker exec "$PE" vtysh -c "show bgp summary" || true
echo "----- GW bgp -----"
docker exec "$GW" vtysh -c "show bgp summary" || true
echo "----- GW route to AMF -----"
docker exec "$GW" ip route get 192.168.70.132 || true
echo "----- UPF / media -----"
route_sh="$(cd "$(dirname "$0")" && pwd)/upf-media-routes.sh"
if [ -x "$route_sh" ]; then
  bash "$route_sh" || echo "upf-media routes not applied" >&2
elif [ -x /usr/local/sbin/upf-media-routes.sh ]; then
  bash /usr/local/sbin/upf-media-routes.sh || echo "upf-media routes not applied" >&2
else
  echo "upf-media-routes.sh not installed; skip" >&2
fi
