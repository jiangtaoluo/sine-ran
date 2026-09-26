#!/bin/bash
# Run ON 103 as ut. Requires 105 oai-gnb Connected (TCP 4043).
# nr-uesoftmodem was built on 105; ELF RUNPATH is
# /home/jet5g/openairinterface5g/build, which does not exist here.
# sudo env_reset also drops a user LD_LIBRARY_PATH, so pass it via env.
set -euo pipefail
BUILD=/home/ut/oai-ran/build
cd "$BUILD"
mkdir -p /home/ut/ran-logs
sudo env LD_LIBRARY_PATH="$BUILD${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
  "$BUILD/nr-uesoftmodem" \
  -O /home/ut/oai-ran/conf/nrue.uicc.yaml \
  -E --rfsim \
  --rfsimulator.[0].serveraddr 192.168.0.105 \
  -r 106 --numerology 1 --band 78 -C 3319680000 \
  --uicc0.imsi 001010000000001 \
  2>&1 | tee -a /home/ut/ran-logs/ue.log
