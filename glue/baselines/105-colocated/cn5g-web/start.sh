#!/usr/bin/env bash
# Foreground/background launcher when systemd unit is not installed yet.
set -euo pipefail
DEST="$(cd "$(dirname "$0")" && pwd)"
cd "$DEST"
PIDFILE="$DEST/oai-cn5g-web.pid"
LOG="$DEST/oai-cn5g-web.log"

if [[ -f "$PIDFILE" ]] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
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

nohup "$DEST/.venv/bin/python" "$DEST/app.py" >>"$LOG" 2>&1 &
echo $! >"$PIDFILE"
echo "started pid=$(cat "$PIDFILE") log=$LOG"
