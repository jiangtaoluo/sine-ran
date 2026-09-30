#!/bin/bash
# Run ON 105: sudo bash install.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
install -d /home/jet5g/sine-5g-pe/frr
install -m 0644 "$HERE/pe/daemons" "$HERE/pe/frr.conf" "$HERE/pe/vtysh.conf" /home/jet5g/sine-5g-pe/frr/
install -m 0755 "$HERE/sine-5g-ebgp.sh" "$HERE/upf-media-routes.sh" \
  "$HERE/sine-5g-pe-lan-watch.sh" /usr/local/sbin/
install -m 0644 "$HERE/sine-5g-ebgp.service" /etc/systemd/system/sine-5g-ebgp.service
install -m 0644 "$HERE/sine-5g-pe-lan-watch.service" \
  /etc/systemd/system/sine-5g-pe-lan-watch.service
install -m 0644 "$HERE/sine-5g-pe-lan-watch.timer" \
  /etc/systemd/system/sine-5g-pe-lan-watch.timer
systemctl daemon-reload
systemctl enable --now sine-5g-ebgp.service
systemctl enable --now sine-5g-pe-lan-watch.timer
systemctl --no-pager --full status sine-5g-ebgp.service | head -25
systemctl --no-pager --full status sine-5g-pe-lan-watch.timer | head -15
