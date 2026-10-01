# 105 同机基线（rfsim UE → gNB → oai-5g CN）

**状态：2026-09-24 验证通过**（`oaitun_ue1` = `10.0.0.2`，`ping -I oaitun_ue1 192.168.70.135`）。  
主机 `5gcore` / `192.168.0.105` / 用户 `jet5g`。  
CN 组网说了算：`oai-cn5g-public-net` = `192.168.70.128/26`。不要用 yaml 默认的 `192.168.71.x`。  
103 宿主机异机 UE 已通（PDU `10.0.0.4`）：[103-host-ue](../103-host-ue/BASELINE.md)。下一步：软 UE 进 `sine-user` 容器。

## 地址（冻结）

```text
enp4s0            192.168.0.105/24     管理网
oai-cn5g  gw      192.168.70.129/26    宿主机网桥，勿给 gNB
AMF               192.168.70.132
SMF               192.168.70.133
UPF               192.168.70.134
ext-dn            192.168.70.135
gNB NG/N3         192.168.70.190/26    加在 oai-cn5g 上
UE PDU            10.0.0.2  oaitun_ue1
rfsim             gNB listen *:4043 ；同机 UE 连 127.0.0.1，异机连 192.168.0.105
PLMN / IMSI       001/01 ，001010000000001
```

yaml（`gnb.sa.band78.24prb.rfsim.yaml` / `nrue.uicc.yaml`）里的 208/99、`71.132`、`71.140` **不改文件**，全部用 CLI 盖掉。实验室默认 24 PRB（多 UE）；SSB 仍 3319.68 MHz。

常驻地面 gNB（不进卫星）：[TERRESTRIAL-GNB.md](TERRESTRIAL-GNB.md) / `systemd/`。SSH 断开后应 `systemctl status oai-gnb`，不要依赖前台终端。

CN UE Web UI（添加订阅 / 看 5GMM）：[cn5g-web/](cn5g-web/) → `http://192.168.0.105:9999/`。  
SMF 假死自动重启：[smf-watchdog/](smf-watchdog/)。

## 每次启动前（宿主机，未装 systemd 时）

```bash
sudo ip addr add 192.168.70.190/26 dev oai-cn5g 2>/dev/null || true
sudo ip link set oai-cn5g promisc on
ip -4 addr show oai-cn5g    # 必须有 192.168.70.190
ping -c 2 192.168.70.132
mkdir -p ~/ran-logs
cd ~/openairinterface5g/build
```

已有 `.190` 时 `ip addr add` 会报 `File exists`，可忽略。不要用 `.129`。

## gNB（先开）

```bash
sudo ./nr-softmodem \
  -O ../ci-scripts/conf_files/gnb.sa.band78.24prb.rfsim.yaml \
  --rfsim \
  --rfsimulator.[0].serveraddr server \
  --gNBs.[0].plmn_list.[0].mcc 001 \
  --gNBs.[0].plmn_list.[0].mnc 01 \
  --gNBs.[0].plmn_list.[0].mnc_length 2 \
  --gNBs.[0].amf_ip_address.[0].ipv4 192.168.70.132 \
  --gNBs.[0].NETWORK_INTERFACES.GNB_IPV4_ADDRESS_FOR_NG_AMF 192.168.70.190 \
  --gNBs.[0].NETWORK_INTERFACES.GNB_IPV4_ADDRESS_FOR_NGU 192.168.70.190 \
  2>&1 | tee ~/ran-logs/gnb.log
```

出门：`grep -E 'NGSetup|SCTP|GTPU' ~/ran-logs/gnb.log` 有 Request/Response，没有 `Cannot assign requested address`；`docker logs oai-amf 2>&1 | grep -A4 "gNBs' Information" | tail` 里 `gnb-rfsim` 为 **Connected**。

## UE（gNB NG 通了再开）

```bash
sudo ./nr-uesoftmodem \
  -O ../ci-scripts/conf_files/nrue.uicc.yaml \
  --rfsim \
  --rfsimulator.[0].serveraddr 127.0.0.1 \
  -r 24 --numerology 1 --band 78 -C 3319680000 \
  --uicc0.imsi 001010000000001 \
  2>&1 | tee ~/ran-logs/ue.log
```

出门：日志有 Registration Accept 和 PDU SESSION ESTABLISHMENT ACCEPT；`ip -4 addr show oaitun_ue1` 为 `10.0.0.2`；`ping -I oaitun_ue1 192.168.70.135` 通。有 RNTI/SINR 但没有 TUN，只算 Uu，不算用户面。

停进程：`sudo pkill -9 nr-softmodem` 与 `sudo pkill -9 nr-uesoftmodem` 分成两条。

## 不要用

- `192.168.71.190` / yaml 的 `71.132`（105 上没有 71 网）
- 只写 `GNB_IPV4_ADDRESS_FOR_NG_AMF`、不写 `amf_ip_address`（前者是 gNB 自己，AMF 是 `.132`）
- 先 UE 后 gNB，或两个都 `serveraddr server`
- `gnb.sa.band78.fr1.106PRB.usrpb210.conf`
- **24 PRB 时不要加 `-E`（threequarter）**：会落到 11.52 Msps，OAI PRACH `AssertFatal`

## 历史采集

`live/sine-ran-105-colocated.tgz`（2026-09-24）仍是 `71.190` 且未盖 AMF，仅作当时现场快照，**启动以本文 CLI 为准**。
