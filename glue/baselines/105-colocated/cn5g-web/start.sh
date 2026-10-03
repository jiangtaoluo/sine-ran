#!/usr/bin/env bash
# Foreground/background launcher when systemd unit is not installed yet.
# Usage:
#   ./start.sh           # start if not running
#   ./start.sh restart   # kill then start (used by install.sh)
set -euo pipefail
DEST="$(cd "$(dirname "$0")" && pwd)"
cd "$DEST"
PIDFILE="$DEST/oai-cn5g-web.pid"
LOG="$DEST/oai-cn5g-web.log"
MODE="${1:-start}"

stop_web() {
  if [[ -f "$PIDFILE" ]]; then
    local old
    old="$(cat "$PIDFILE" 2>/dev/null || true)"
    if [[ -n "${old:-}" ]]; then
      kill "$old" 2>/dev/null || true
      # wait briefly for clean exit
      for _ in 1 2 3 4 5; do
        kill -0 "$old" 2>/dev/null || break
        sleep 0.2
      done
      kill -9 "$old" 2>/dev/null || true
    fi
    rm -f "$PIDFILE"
  fi
  # Also clear any stray copy bound to this app.py
  pkill -f "$DEST/.venv/bin/python $DEST/app.py" 2>/dev/null || true
  sleep 0.3
}

if [[ "$MODE" == "restart" || "$MODE" == "stop" ]]; then
  stop_web
  if [[ "$MODE" == "stop" ]]; then
    echo "stopped"
    exit 0
  fi
elif [[ -f "$PIDFILE" ]] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "already running pid=$(cat "$PIDFILE")"
  exit 0
fi

export MYSQL_HOST="${MYSQL_HOST:-192.168.70.131}"
export MYSQL_PORT="${MYSQL_PORT:-3306}"
export MYSQL_USER="${MYSQL_USER:-test}"
export MYSQL_PASSWORD="${MYSQL_PASSWORD:-test}"
export MYSQL_DB="${MYSQL_DB:-oai_db}"
export AMF_CONTAINER="${AMF_CONTAINER:-oai-amf}"
export LISTEN_HOST="${LISTEN_HOST:-0.0.0.0}"
export PORT="${PORT:-9999}"
export SINE_MASTER_IP="${SINE_MASTER_IP:-192.168.0.101}"

nohup "$DEST/.venv/bin/python" "$DEST/app.py" >>"$LOG" 2>&1 &
echo $! >"$PIDFILE"
echo "started pid=$(cat "$PIDFILE") log=$LOG"
