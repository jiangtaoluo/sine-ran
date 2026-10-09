#!/bin/bash
# Next start for the bent-pipe-leo-delay rfsim channel.
# oai-gnb.service still runs oai-gnb-start.sh, so a gNB that is already up is left alone.
set -euo pipefail
cd /home/jet5g/openairinterface5g/build
exec ./nr-softmodem \
  -O /home/jet5g/openairinterface5g/ci-scripts/conf_files/gnb.sa.band78.24prb.rfsim.chanmod.yaml \
  --rfsim \
  --telnetsrv \
  --rfsimulator.[0].serveraddr server \
  --gNBs.[0].plmn_list.[0].mcc 001 \
  --gNBs.[0].plmn_list.[0].mnc 01 \
  --gNBs.[0].plmn_list.[0].mnc_length 2 \
  --gNBs.[0].amf_ip_address.[0].ipv4 192.168.70.132 \
  --gNBs.[0].NETWORK_INTERFACES.GNB_IPV4_ADDRESS_FOR_NG_AMF 192.168.70.190 \
  --gNBs.[0].NETWORK_INTERFACES.GNB_IPV4_ADDRESS_FOR_NGU 192.168.70.190
