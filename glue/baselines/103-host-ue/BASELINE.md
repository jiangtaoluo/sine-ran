# 103 宿主机软件 UE → 105 地面 gNB → oai-cn5g

**状态：2026-09-26 验证通过。**  
`oaitun_ue1` = `10.0.0.4/24`；`ping -I oaitun_ue1 192.168.70.135` 6/6，rtt ~55 ms；`ping -I oaitun_ue1 8.8.8.8` 5/5。  
AMF：IMSI `001010000000001` = **5GMM-REGISTERED**。gNB：105 `oai-gnb`（`jet_dev` @ `1143f7500e`）。

这是地面路径，不进 SINE / USL。下一步才是把同一套 UE 放进 103 上的 `sine-user` 容器。

## 布局

```text
105  /home/jet5g/openairinterface5g   唯一源码与编译（jet_dev）
     systemd oai-gnb                  *:4043 ，NG .190 → AMF .132
103  /home/ut/oai-ran                 仅产物，无 git
     build/nr-uesoftmodem + *.so
     conf/nrue.uicc.yaml
     run-ue.sh
```

103 上 `ut` 无免密 sudo，不要用 `/opt`。二进制 ELF `RUNPATH` 仍是 105 的 `/home/jet5g/openairinterface5g/build`，所以必须 `sudo env LD_LIBRARY_PATH=/home/ut/oai-ran/build`（`sudo` 会清掉用户环境里的 `LD_LIBRARY_PATH`）。

`libparams_yaml.so` 还依赖 `libyaml-cpp.so.0.7`。103 当时没装该包，已从 105 把 `libyaml-cpp.so.0.7*`、`libconfig.so.9*` 放进 `build/`。也可 `sudo apt install libyaml-cpp0.7 libconfig9`。

## 地址

与 [105 同机基线](../105-colocated/BASELINE.md) 同一张 CN 表。只改 rfsim 对端：

```text
rfsim     UE 连 192.168.0.105:4043（不要 127.0.0.1）
UE PDU    本次 10.0.0.4 ；不要写死 10.0.0.2（UPF 池）
PLMN/IMSI 001/01 ，001010000000001
```

## 启动（103）

先确认 105：`systemctl is-active oai-gnb`、AMF 里 `gnb-rfsim` Connected、`nc -vz 192.168.0.105 4043`。

```bash
bash ~/oai-ran/run-ue.sh
```

脚本副本：[run-ue.sh](run-ue.sh)。出门：日志有 `Registration Accept` 和 `PDU Session Establishment Accept`；`ip -4 addr show oaitun_ue1` 有 `10.0.0.x`；再 ping `.135`。只有 RNTI/SINR 没有 TUN 不算用户面。
