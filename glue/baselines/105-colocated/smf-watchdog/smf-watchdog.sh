#!/usr/bin/env bash
# Detect OAI SMF ITTI/timer stall (NRF heartbeats stop while container stays "healthy")
# and restart oai-smf. Intended for 105; run via systemd timer or start.sh.
set -euo pipefail

SMF_CONTAINER="${SMF_CONTAINER:-oai-smf}"
CN_NET="${CN_NET:-oai-cn5g-public-net}"
CURL_IMAGE="${CURL_IMAGE:-curlimages/curl:8.5.0}"
SILENCE_SEC="${SILENCE_SEC:-45}"
MIN_UPTIME_SEC="${MIN_UPTIME_SEC:-90}"
COOLDOWN_SEC="${COOLDOWN_SEC:-120}"
STATE_DIR="${STATE_DIR:-/home/jet5g/oai-smf-watchdog}"
LOG_FILE="${LOG_FILE:-$STATE_DIR/watchdog.log}"
LAST_RESTART_FILE="$STATE_DIR/last_restart"

mkdir -p "$STATE_DIR"

log() {
  local ts
  ts="$(date -u +'%Y-%m-%dT%H:%M:%SZ')"
  echo "[$ts] $*" | tee -a "$LOG_FILE" >/dev/null
  echo "[$ts] $*"
}

now_epoch() { date +%s; }

container_running() {
  docker inspect -f '{{.State.Running}}' "$SMF_CONTAINER" 2>/dev/null | grep -qx true
}

container_uptime_sec() {
  local started
  started="$(docker inspect -f '{{.State.StartedAt}}' "$SMF_CONTAINER" 2>/dev/null || true)"
  [[ -n "$started" ]] || { echo 0; return; }
  python3 - "$started" <<'PY'
import sys, datetime
s = sys.argv[1].replace("Z", "+00:00")
# docker may emit ns fractions
if "." in s:
    head, rest = s.split(".", 1)
    frac = ""
    tz = "+00:00"
    for i, ch in enumerate(rest):
        if ch.isdigit():
            frac += ch
        else:
            tz = rest[i:]
            break
    frac = (frac + "000000")[:6]
    s = f"{head}.{frac}{tz}"
dt = datetime.datetime.fromisoformat(s)
print(int((datetime.datetime.now(datetime.timezone.utc) - dt.astimezone(datetime.timezone.utc)).total_seconds()))
PY
}

in_cooldown() {
  [[ -f "$LAST_RESTART_FILE" ]] || return 1
  local last now
  last="$(cat "$LAST_RESTART_FILE" 2>/dev/null || echo 0)"
  now="$(now_epoch)"
  (( now - last < COOLDOWN_SEC ))
}

nrf_hb_recent() {
  # Do not use grep -q here: early exit SIGPIPEs docker logs under pipefail
  # and makes a healthy SMF look silent.
  docker logs "$SMF_CONTAINER" --since "${SILENCE_SEC}s" 2>&1 \
    | grep -F 'NF Instance Update, response from NRF, HTTP Code: 204' >/dev/null
}

nrf_disc_has_smf() {
  # Optional confirmation over CN docker network (HTTP/2).
  local body
  body="$(docker run --rm --network "$CN_NET" "$CURL_IMAGE" \
    --http2-prior-knowledge -sS --max-time 5 \
    'http://oai-nrf:8080/nnrf-disc/v1/nf-instances?target-nf-type=SMF&requester-nf-type=AMF' 2>/dev/null || true)"
  grep -F '"nfType":"SMF"' <<<"$body" >/dev/null
}

restart_smf() {
  log "restarting $SMF_CONTAINER (ITTI/NRF heartbeat stall)"
  now_epoch >"$LAST_RESTART_FILE"
  docker restart "$SMF_CONTAINER"
  # Wait briefly and verify heartbeats resume.
  sleep 15
  if nrf_hb_recent || nrf_disc_has_smf; then
    log "OK: SMF heartbeat/discovery recovered after restart"
  else
    log "WARN: SMF restarted but heartbeat/discovery not yet confirmed"
  fi
}

main() {
  if ! command -v docker >/dev/null; then
    log "ERROR: docker not found"
    exit 1
  fi

  if ! container_running; then
    log "SKIP: $SMF_CONTAINER not running"
    exit 0
  fi

  local up
  up="$(container_uptime_sec)"
  if (( up < MIN_UPTIME_SEC )); then
    log "SKIP: $SMF_CONTAINER uptime ${up}s < ${MIN_UPTIME_SEC}s"
    exit 0
  fi

  if in_cooldown; then
    log "SKIP: cooldown ${COOLDOWN_SEC}s after last restart"
    exit 0
  fi

  if nrf_hb_recent; then
    log "OK: NRF heartbeat seen in last ${SILENCE_SEC}s (uptime ${up}s)"
    exit 0
  fi

  log "DETECT: no NRF heartbeat in last ${SILENCE_SEC}s (uptime ${up}s)"

  # Confirm via NRF discovery when possible; if curl/net fails, still restart on log silence.
  if nrf_disc_has_smf; then
    log "INFO: NRF still lists SMF — wait for next cycle (possible log lag)"
    exit 0
  fi

  log "CONFIRM: NRF discovery has no SMF — restarting"
  restart_smf
}

main "$@"
