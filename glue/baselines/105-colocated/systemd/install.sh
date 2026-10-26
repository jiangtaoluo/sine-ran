#!/bin/bash
# Run ON 105 as jet5g: sudo bash install.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /home/jet5g/ran-logs
chown jet5g:jet5g /home/jet5g/ran-logs
install -m 0755 "$HERE/oai-gnb-net.sh" /usr/local/sbin/oai-gnb-net.sh
install -m 0755 "$HERE/oai-gnb-start.sh" /usr/local/sbin/oai-gnb-start.sh
install -m 0755 "$HERE/oai-gnb-start-chanmod.sh" /usr/local/sbin/oai-gnb-start-chanmod.sh
install -m 0644 "$HERE/oai-gnb.service" /etc/systemd/system/oai-gnb.service
systemctl daemon-reload
systemctl enable oai-gnb.service
systemctl restart oai-gnb.service
systemctl --no-pager --full status oai-gnb.service | head -25
echo
ss -lntp | grep 4043 || true
echo "AMF:"
docker logs oai-amf 2>&1 | grep -A4 "gNBs' Information" | tail -8
