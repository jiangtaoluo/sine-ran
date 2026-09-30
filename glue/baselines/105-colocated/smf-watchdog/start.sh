#!/usr/bin/env bash
# Background loop when systemd timer cannot be installed (no passwordless sudo).
set -euo pipefail
DEST="$(cd "$(dirname "$0")" && pwd)"
PIDFILE="$DEST/watchdog-loop.pid"
LOG="$DEST/watchdog-loop.log"
INTERVAL="${INTERVAL:-30}"

if [[ -f "$PIDFILE" ]] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "already running pid=$(cat "$PIDFILE")"
  exit 0
fi

nohup bash -c "
  while true; do
    \"$DEST/smf-watchdog.sh\" >>\"$DEST/watchdog.log\" 2>&1 || true
    sleep $INTERVAL
  done
" >>"$LOG" 2>&1 &
echo $! >"$PIDFILE"
echo "started loop pid=$(cat "$PIDFILE") interval=${INTERVAL}s"
