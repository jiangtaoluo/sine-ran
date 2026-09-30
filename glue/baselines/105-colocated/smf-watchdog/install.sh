#!/usr/bin/env bash
# Install SMF watchdog on 105 (run as jet5g, docker group required).
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="${DEST:-/home/jet5g/oai-smf-watchdog}"
UNIT_DST=/etc/systemd/system

echo "Install $SRC -> $DEST"
mkdir -p "$DEST"
cp -f "$SRC/smf-watchdog.sh" "$SRC/start.sh" "$SRC/README.md" "$DEST/"
cp -f "$SRC/oai-smf-watchdog.service" "$SRC/oai-smf-watchdog.timer" "$DEST/"
chmod +x "$DEST/smf-watchdog.sh" "$DEST/start.sh"

# Ensure HTTP/2 curl image exists for NRF confirmation (pulled once).
if ! docker image inspect curlimages/curl:8.5.0 >/dev/null 2>&1; then
  echo "Pulling curlimages/curl:8.5.0 ..."
  docker pull curlimages/curl:8.5.0 || true
fi

if sudo -n true 2>/dev/null; then
  sudo cp -f "$DEST/oai-smf-watchdog.service" "$DEST/oai-smf-watchdog.timer" "$UNIT_DST/"
  sudo systemctl daemon-reload
  sudo systemctl enable --now oai-smf-watchdog.timer
  sudo systemctl --no-pager --full status oai-smf-watchdog.timer || true
else
  echo "No passwordless sudo: skip systemd timer."
  echo "  Later: sudo cp $DEST/oai-smf-watchdog.* $UNIT_DST/ && sudo systemctl daemon-reload && sudo systemctl enable --now oai-smf-watchdog.timer"
  echo "Starting background loop via start.sh ..."
  "$DEST/start.sh"
fi

echo
echo "One-shot check:"
"$DEST/smf-watchdog.sh" || true
echo "Log: $DEST/watchdog.log"
