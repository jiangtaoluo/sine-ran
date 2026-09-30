# sine-ran

SINE 卫星网仿真与 OpenAirInterface 5G RAN（gNB / 软件 UE）的联调工程。本仓库只跟踪对接材料（`glue/`），不把 `sine` 或 `openairinterface5g` 收成子模块。

```text
101  /home/jet/sine-ran     glue + 本工作区
     /home/jet/sine         SINE 仿真
105  /home/jet5g/openairinterface5g   OAI 唯一源码与编译（分支 jet_dev）
     systemd oai-gnb + oai-cn5g       5G 岛 192.168.70.128/26
     sine-gw-gsCQ                     关口 LAN 10.51.1.0/24（与 5G 同机不同网）
103  /home/ut/oai-ran       仅 UE 产物（无 git）
```

三张网见 [glue/NETWORK.md](glue/NETWORK.md)。

5G 核心网在 105 的 `oai-cn5g`，不在本工程里改。Cursor 在 101 打开 `sine-ran.code-workspace`（sine-ran + sine）。改 OAI 请 `ssh 105`。

## 本仓库有什么

| 路径 | 作用 |
|---|---|
| `glue/` | IP、CLI、采集脚本、已验证场景 |
| `sine-ran.code-workspace` | 101 上 SINE 联调窗口 |

详见 [glue/README.md](glue/README.md)。

## 已验证

| 场景 | 文档 |
|---|---|
| 105 同机 rfsim：软件 UE → gNB → oai-cn5g | [glue/baselines/105-colocated/BASELINE.md](glue/baselines/105-colocated/BASELINE.md) |
| 105 地面常驻 gNB | [glue/baselines/105-colocated/TERRESTRIAL-GNB.md](glue/baselines/105-colocated/TERRESTRIAL-GNB.md) |
| 103 宿主机软件 UE → 105 地面 gNB → CN | [glue/baselines/103-host-ue/BASELINE.md](glue/baselines/103-host-ue/BASELINE.md) |

下一步：同一套 UE 放进 103 上的 `sine-user` 容器。103 产物在 `/home/ut/oai-ran`（无 `/opt`，`ut` 无免密 sudo）。

## 版本

| 仓库 | 位置 | 提交 |
|---|---|---|
| sine-ran | 101，Gitee `jiangtaoluo/sine-ran` | glue |
| sine | 101，Gitee `jiangtaoluo/sine` | 星座 / UT / GW |
| openairinterface5g | **仅 105**，分支 `jet_dev` | gNB / UE；不要推上游 `develop` |
