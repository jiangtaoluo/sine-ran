#!/bin/bash
# Start nr-uesoftmodem inside an already-running sine-user-* .
# start_ut.py calls this when the catalog row has ue_autostart.
# Carrier (PRB/band/μ/freq/ssb) comes from catalog common.ran via UE_* env.
# Host payload is ut/oai-ran next to this script (follows the install directory).
# Usage:
#   ./run-ue-in-container.sh sine-user-vCA981
#   UE_GNB=10.51.1.254 UE_BACKGROUND=1 ./run-ue-in-container.sh sine-user-5gG214
# UE_GNB defaults to the terrestrial lab gNB (192.168.0.105). Bent-pipe
# 5gG214 uses 10.51.1.254 so rfsim leaves via usl_from toward gsCQ.
set -euo pipefail
CNAME=${1:?usage: $0 sine-user-vCA981}
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Override with OAI= only for a tree outside this install.
OAI=${OAI:-"$HERE/oai-ran"}
# Inside the container the copy is always this path; LD_LIBRARY_PATH matches it.
BUILD=/oai-ran/build
UE_BACKGROUND=${UE_BACKGROUND:-0}

if ! docker inspect "$CNAME" >/dev/null 2>&1; then
  echo "container $CNAME not found. First: ./ut/start.sh --master-ip 192.168.0.101 then UT>>> add <id>" >&2
  docker ps --format '{{.Names}}' | grep sine-user || true
  exit 1
fi

# Core endpoints: caller env, then the container env written at docker run,
# then /usr/local/ut.json filled by REQ_CFG. rfsim stays UE_GNB, not the AMF.
eval "$(docker exec "$CNAME" python3 -c '
import json, os
cn = {}
try:
    cn = json.load(open("/usr/local/ut.json")).get("cn") or {}
except Exception:
    cn = {}
keys = (
    ("imsi", "SINE_CN_IMSI"),
    ("amf", "SINE_CN_AMF"),
    ("smf", "SINE_CN_SMF"),
    ("upf", "SINE_CN_UPF"),
    ("dn", "SINE_CN_DN"),
    ("gnb_ng", "SINE_CN_GNB_NG"),
    ("dnn", "SINE_CN_DNN"),
    ("mcc", "SINE_CN_MCC"),
    ("mnc", "SINE_CN_MNC"),
)
for key, env in keys:
    val = os.environ.get(env) or cn.get(key) or ""
    print("%s=%s" % (key, val))
' 2>/dev/null || true)"

UE_GNB=${UE_GNB:-192.168.0.105}
UE_IMSI=${UE_IMSI:-${imsi:-001010000000001}}
# Must match gNB carrier (catalog common.ran / lab default: 24 PRB @ μ=1, --ssb 24).
# 24 PRB + threequarter (-E) → 11.52 Msps, OAI PRACH AssertFatal.
# Only set UE_THREE_QUARTER=1 for legacy 106 PRB.
UE_PRB=${UE_PRB:-24}
UE_NUMEROLOGY=${UE_NUMEROLOGY:-1}
UE_BAND=${UE_BAND:-78}
UE_DL_FREQ=${UE_DL_FREQ:-3319680000}
UE_SSB=${UE_SSB:-24}
UE_THREE_QUARTER=${UE_THREE_QUARTER:-0}
UE_AMF=${SINE_CN_AMF:-${amf:-}}
UE_SMF=${SINE_CN_SMF:-${smf:-}}
UE_UPF=${SINE_CN_UPF:-${upf:-}}
UE_DN=${SINE_CN_DN:-${dn:-}}
UE_GNB_NG=${SINE_CN_GNB_NG:-${gnb_ng:-}}

docker exec -u root "$CNAME" sh -c \
  'mkdir -p /dev/net; [ -c /dev/net/tun ] || mknod /dev/net/tun c 10 200; chmod 666 /dev/net/tun'

if [[ ! -x "$OAI/build/nr-uesoftmodem" || ! -f "$OAI/conf/nrue.uicc.yaml" ]]; then
  echo "soft UE payload missing under $OAI" >&2
  echo "  need build/nr-uesoftmodem and conf/nrue.uicc.yaml (ut/oai-ran next to this script)" >&2
  echo "  on the master: ./ut/stage_oai_ran.sh <openairinterface5g> && ./ut/pack_for_remote.sh" >&2
  exit 1
fi

if ! docker exec "$CNAME" test -x "$BUILD/nr-uesoftmodem"; then
  docker exec "$CNAME" mkdir -p /oai-ran
  docker cp "$OAI/." "$CNAME:/oai-ran"
fi

# Containers use --pid=host: docker exec pgrep sees EVERY host softmodem.
# Scope the check to this container's cgroup via docker top.
# Skip zombies: user.py (PID 1) does not reap a powered-off softmodem.
if docker top "$CNAME" -eo pid,stat,cmd 2>/dev/null \
    | awk '$2 !~ /Z/ && /[n]r-uesoftmodem/ { found = 1 } END { exit !found }'; then
  echo "nr-uesoftmodem already running in $CNAME"
  exit 0
fi

TQ_FLAG=""
if [ "$UE_THREE_QUARTER" = "1" ]; then
  TQ_FLAG="-E"
fi

echo "rfsim -> ${UE_GNB}:4043  imsi ${UE_IMSI}  -r ${UE_PRB} μ=${UE_NUMEROLOGY} band ${UE_BAND} -C ${UE_DL_FREQ} --ssb ${UE_SSB}${TQ_FLAG:+ $TQ_FLAG}"
if [ -n "$UE_AMF" ]; then
  echo "cn  AMF ${UE_AMF}  SMF ${UE_SMF:-?}  UPF ${UE_UPF:-?}  DN ${UE_DN:-?}  gNB-NG ${UE_GNB_NG:-?}"
fi

# Build argv; optional -E after -O.
ue_cmd=(
  "$BUILD/nr-uesoftmodem"
  -O /oai-ran/conf/nrue.uicc.yaml
)
if [ -n "$TQ_FLAG" ]; then
  ue_cmd+=(-E)
fi
ue_cmd+=(
  --rfsim
  --rfsimulator.[0].serveraddr "$UE_GNB"
  -r "${UE_PRB}" --numerology "${UE_NUMEROLOGY}" --band "${UE_BAND}" -C "${UE_DL_FREQ}"
  --ssb "${UE_SSB}"
  --uicc0.imsi "$UE_IMSI"
)

if [ "$UE_BACKGROUND" = 1 ]; then
  if [ -n "$TQ_FLAG" ]; then
    docker exec -d -u root \
      -e LD_LIBRARY_PATH="$BUILD" \
      -e UE_GNB="$UE_GNB" \
      -e UE_IMSI="$UE_IMSI" \
      -e UE_PRB="$UE_PRB" \
      -e UE_NUMEROLOGY="$UE_NUMEROLOGY" \
      -e UE_BAND="$UE_BAND" \
      -e UE_DL_FREQ="$UE_DL_FREQ" \
      -e UE_SSB="$UE_SSB" \
      "$CNAME" \
      sh -c 'exec "$1" -O /oai-ran/conf/nrue.uicc.yaml -E --rfsim --rfsimulator.[0].serveraddr "$UE_GNB" -r "$UE_PRB" --numerology "$UE_NUMEROLOGY" --band "$UE_BAND" -C "$UE_DL_FREQ" --ssb "$UE_SSB" --uicc0.imsi "$UE_IMSI" > /tmp/nr-ue.log 2>&1' \
      sh "$BUILD/nr-uesoftmodem"
  else
    docker exec -d -u root \
      -e LD_LIBRARY_PATH="$BUILD" \
      -e UE_GNB="$UE_GNB" \
      -e UE_IMSI="$UE_IMSI" \
      -e UE_PRB="$UE_PRB" \
      -e UE_NUMEROLOGY="$UE_NUMEROLOGY" \
      -e UE_BAND="$UE_BAND" \
      -e UE_DL_FREQ="$UE_DL_FREQ" \
      -e UE_SSB="$UE_SSB" \
      "$CNAME" \
      sh -c 'exec "$1" -O /oai-ran/conf/nrue.uicc.yaml --rfsim --rfsimulator.[0].serveraddr "$UE_GNB" -r "$UE_PRB" --numerology "$UE_NUMEROLOGY" --band "$UE_BAND" -C "$UE_DL_FREQ" --ssb "$UE_SSB" --uicc0.imsi "$UE_IMSI" > /tmp/nr-ue.log 2>&1' \
      sh "$BUILD/nr-uesoftmodem"
  fi
  echo "nr-uesoftmodem background in $CNAME; docker exec $CNAME tail -f /tmp/nr-ue.log"
else
  exec_flags=(-i)
  [ -t 0 ] && exec_flags=(-it)
  docker exec "${exec_flags[@]}" -u root \
    -e LD_LIBRARY_PATH="$BUILD" \
    "$CNAME" \
    "${ue_cmd[@]}"
fi
