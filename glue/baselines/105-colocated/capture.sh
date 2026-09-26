#!/usr/bin/env bash
# Run ON 192.168.0.105 as jet5g while nr-softmodem / nr-uesoftmodem are up.
# Dumps cmdline, conf copies, IMSI/AMF, oaitun, CN containers, git revs.
set -euo pipefail

OUT="${1:-/tmp/sine-ran-105-colocated}"
rm -rf "$OUT"
mkdir -p "$OUT/conf" "$OUT/proc"

{
  echo "captured_at: $(date -Iseconds)"
  echo "host: $(hostname)"
  echo "user: $(id -un)"
  echo "pwd: $(pwd)"
  ip -4 addr show | sed -n '1,120p'
} >"$OUT/host.txt"

dump_proc() {
  local name="$1"
  local pids
  pids="$(pgrep -af "$name" | awk '!/pgrep|capture.sh/' || true)"
  echo "$pids" >"$OUT/proc/${name}.pgrep.txt"
  local pid
  pid="$(pgrep -n -f "$name" || true)"
  if [[ -z "$pid" ]]; then
    echo "MISSING $name" | tee "$OUT/proc/${name}.MISSING"
    return
  fi
  tr '\0' ' ' <"/proc/$pid/cmdline" >"$OUT/proc/${name}.cmdline"
  echo >>"$OUT/proc/${name}.cmdline"
  ls -l "/proc/$pid/cwd" >"$OUT/proc/${name}.cwd" 2>/dev/null || true
  # copy -O conf if present
  local conf
  conf="$(tr '\0' '\n' <"/proc/$pid/cmdline" | awk 'f{print;exit} $0=="-O"{f=1}')"
  if [[ -n "${conf:-}" && -f "$conf" ]]; then
    cp -a "$conf" "$OUT/conf/$(basename "$conf")"
    echo "$conf" >"$OUT/conf/${name}.conf.path"
  elif [[ -n "${conf:-}" ]]; then
    # relative to process cwd
    local cwd
    cwd="$(readlink -f "/proc/$pid/cwd" || true)"
    if [[ -n "$cwd" && -f "$cwd/$conf" ]]; then
      cp -a "$cwd/$conf" "$OUT/conf/$(basename "$conf")"
      echo "$cwd/$conf" >"$OUT/conf/${name}.conf.path"
    else
      echo "conf not found: $conf" >"$OUT/conf/${name}.conf.missing"
    fi
  fi
}

dump_proc nr-softmodem
dump_proc nr-uesoftmodem

{
  echo "===== oaitun ====="
  ip -4 addr show oaitun_ue1 2>/dev/null || echo "no oaitun_ue1"
  echo "===== routes ====="
  ip -4 route
  echo "===== listen ====="
  ss -lntp 2>/dev/null | grep -E '38412|38472|2152|4043|80' || true
} >"$OUT/net.txt"

{
  echo "===== ping AMF 192.168.70.132 ====="
  ping -c 2 -W 1 192.168.70.132 2>&1 || true
  echo "===== ping gNB NG 192.168.71.190 ====="
  ping -c 2 -W 1 192.168.71.190 2>&1 || true
  echo "===== ping UE PDU 12.1.1.1 (OAI DN, may fail) ====="
  ping -c 3 -W 1 12.1.1.1 2>&1 || true
  echo "===== ping from oaitun if present ====="
  if ip link show oaitun_ue1 >/dev/null 2>&1; then
    ping -c 3 -W 1 -I oaitun_ue1 12.1.1.1 2>&1 || true
    ping -c 3 -W 1 -I oaitun_ue1 192.168.70.135 2>&1 || true
  fi
} >"$OUT/pdu.txt"

{
  docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}' 2>/dev/null || echo "no docker"
  echo "===== docker nets ====="
  docker network ls 2>/dev/null || true
} >"$OUT/cn-docker.txt"

for d in "$HOME/openairinterface5g" "$HOME/oai-cn5g" /home/jet5g/openairinterface5g /home/jet5g/oai-cn5g; do
  if [[ -d "$d/.git" ]]; then
    {
      echo "repo: $d"
      git -C "$d" rev-parse --abbrev-ref HEAD
      git -C "$d" log -1 --oneline
      git -C "$d" status -sb
    } >"$OUT/git-$(basename "$d").txt"
  fi
done

# pull IMSI / AMF from live cmdline + copied conf
{
  echo "===== cmdline extracts ====="
  grep -E 'imsi|amf_ip|GNB_IPV4|rfsim|uicc' "$OUT"/proc/*.cmdline 2>/dev/null || true
  echo "===== conf amf / plmn / imsi ====="
  grep -nE 'amf_ip|ipv4|mcc|mnc|imsi|GNB_IPV4' "$OUT"/conf/* 2>/dev/null | head -80 || true
} >"$OUT/ids.txt"

tar -C "$(dirname "$OUT")" -czf "${OUT}.tgz" "$(basename "$OUT")"
echo "wrote $OUT"
echo "tarball ${OUT}.tgz"
echo "copy to 101: scp ${OUT}.tgz jet@192.168.0.101:/home/jet/sine-ran/glue/baselines/105-colocated/live/"
