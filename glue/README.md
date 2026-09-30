# sine-ran glue

联调工程里 **只属于对接、不属于任何一边仓库** 的东西。

**主要用途：** 记下「哪一版 SINE + 哪一版 OAI RAN + 哪一套 IP/启动顺序」曾经跑通，以及把两边接起来时用的脚本和地址。`sine` 管星座仿真，`openairinterface5g` 管协议栈，`oai-cn5g` 不动。glue 不改这三边的业务代码。

| 放 glue | 不放 glue |
|---|---|
| 已验证场景、IP 表、CLI、出门条件 | `user.py` / FRR / Cesium |
| 采集脚本、以后 sidecar / compose | `nr-uesoftmodem` 源码 |
| 105 同机 → UT 容器 → 地面 gNB 的衔接步骤 | 5GC NF 配置 |

接口稳定后再把必须长期保留的改动分别合回 `sine` 或 `openairinterface5g`。

组网冻结（三张 L3 岛，GW 与 5G 可同机 105）：[`NETWORK.md`](NETWORK.md)。地面 eBGP：[`baselines/105-colocated/ground-ebgp/`](baselines/105-colocated/ground-ebgp/)。oai-cn5g UE Web UI（9999）：[`baselines/105-colocated/cn5g-web/`](baselines/105-colocated/cn5g-web/)。SMF 假死 watchdog：[`baselines/105-colocated/smf-watchdog/`](baselines/105-colocated/smf-watchdog/)。

## 已验证基线

| 场景 | 状态 | 文档 |
|---|---|---|
| 105 同机 rfsim：UE → gNB → oai-cn5g | **2026-09-24 验证** | [`baselines/105-colocated/BASELINE.md`](baselines/105-colocated/BASELINE.md) |
| 105 地面常驻 gNB（systemd，不进 SINE） | 安装说明 | [`baselines/105-colocated/TERRESTRIAL-GNB.md`](baselines/105-colocated/TERRESTRIAL-GNB.md) |
| 105 oai-cn5g UE Web UI（:9999） | 安装说明 | [`baselines/105-colocated/cn5g-web/`](baselines/105-colocated/cn5g-web/) |
| 105 oai-smf 假死 watchdog | 安装说明 | [`baselines/105-colocated/smf-watchdog/`](baselines/105-colocated/smf-watchdog/) |
| 103 宿主机软件 UE → 105 地面 gNB → CN | **2026-09-26 验证** | [`baselines/103-host-ue/BASELINE.md`](baselines/103-host-ue/BASELINE.md) |

采集（101 拉 105）：

```bash
scp glue/baselines/105-colocated/capture.sh 105:/tmp/
ssh 105 'bash /tmp/capture.sh'
scp 105:/tmp/sine-ran-105-colocated.tgz glue/baselines/105-colocated/live/
```
