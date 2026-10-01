#!/usr/bin/env bash
# Install oai-cn5g-web on 105 (run as jet5g; docker group required).
# System-wide systemd unit needs sudo once; without sudo the app still starts via start.sh.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="${DEST:-/home/jet5g/oai-cn5g-web}"
UNIT_SRC="$SRC/oai-cn5g-web.service"
UNIT_DST=/etc/systemd/system/oai-cn5g-web.service

echo "Install $SRC -> $DEST"
mkdir -p "$DEST/static"
cp -f "$SRC/app.py" "$SRC/requirements.txt" "$SRC/README.md" "$SRC/start.sh" "$DEST/"
cp -f "$SRC/lab.json" "$DEST/" 2>/dev/null || true
cp -f "$SRC/oai-cn5g-web.service" "$DEST/"
cp -f "$SRC/static/index.html" "$DEST/static/"
chmod +x "$DEST/start.sh"
# keep a copy of install.sh for on-box re-runs
cp -f "$SRC/install.sh" "$DEST/" 2>/dev/null || true
chmod +x "$DEST/install.sh" 2>/dev/null || true

if [[ ! -d "$DEST/.venv" ]]; then
  python3 -m venv "$DEST/.venv"
fi
"$DEST/.venv/bin/pip" install -q --upgrade pip
"$DEST/.venv/bin/pip" install -q -r "$DEST/requirements.txt"

if sudo -n true 2>/dev/null; then
  sudo cp -f "$UNIT_SRC" "$UNIT_DST"
  sudo systemctl daemon-reload
  sudo systemctl enable oai-cn5g-web.service
  sudo systemctl restart oai-cn5g-web.service
  sudo systemctl --no-pager --full status oai-cn5g-web.service || true
else
  echo "No passwordless sudo: skip system unit; restart via start.sh"
  "$DEST/start.sh" restart
fi

echo
echo "Open http://192.168.0.105:9999/"
sleep 1
curl -sS -m 5 "http://127.0.0.1:9999/api/health" || true
echo
