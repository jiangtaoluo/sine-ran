#!/bin/bash
# Run ON 105: sudo bash install.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
install -m 0755 "$HERE/gw-5g-static.sh" /usr/local/sbin/gw-5g-static.sh
install -m 0644 "$HERE/gw-5g-static.service" /etc/systemd/system/gw-5g-static.service
systemctl daemon-reload
systemctl enable --now gw-5g-static.service
systemctl --no-pager --full status gw-5g-static.service | head -20
