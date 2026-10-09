#!/usr/bin/env bash
# Host-network reaper next to nr-softmodem. jet5g has no CAP_NET_ADMIN;
# sine-user with --cap-add NET_ADMIN can ss -K the wedged client.
# Usage: ./start.sh [start|restart|stop]
set -euo pipefail
DEST="$(cd "$(dirname "$0")" && pwd)"
NAME="sine-rfsim-reaper"
IMAGE="${SINE_USER_IMAGE:-sine-user:latest}"
MODE="${1:-start}"

stop_reaper() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
}

if [[ "$MODE" == "stop" ]]; then
  stop_reaper
  echo "stopped"
  exit 0
fi
if [[ "$MODE" == "restart" ]] || docker ps -a --format '{{.Names}}' | grep -qx "$NAME"; then
  if [[ "$MODE" != "restart" ]] && docker ps --format '{{.Names}}' | grep -qx "$NAME"; then
    echo "already running"
    exit 0
  fi
  stop_reaper
fi

docker run -d --name "$NAME" \
  --network host \
  --cap-add NET_ADMIN \
  --restart unless-stopped \
  -v "$DEST/reap.py:/reap.py:ro" \
  --entrypoint python3 \
  "$IMAGE" -u /reap.py
echo "started $NAME"
