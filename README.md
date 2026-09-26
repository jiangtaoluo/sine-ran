# sine-ran

SINE 卫星网仿真与 OpenAirInterface 5G RAN（gNB / 软件 UE）的联调工程。三个仓库并列开发，**各自保留 Git 历史**；本仓库只跟踪对接材料，不把 `sine` 或 `openairinterface5g` 收成子模块。

```text
/home/jet/sine-ran          本仓库（glue + 工作区）
/home/jet/sine              SINE 仿真（路径不动）
/home/jet/openairinterface5g  OAI RAN（gNB / nrUE）
```

5G 核心网在 `oai-cn5g`，不在本工程里改。Cursor 打开 `sine-ran.code-workspace`。

## 本仓库有什么

| 路径 | 作用 |
|---|---|
| `glue/` | 对接用的 IP、CLI、采集脚本、已验证场景。不放 SINE / OAI 业务代码 |
| `sine-ran.code-workspace` | 三根工作区（sine-ran / sine / OAI） |

`glue` 的职责见 [glue/README.md](glue/README.md)。

## 已验证

| 场景 | 文档 |
|---|---|
| 105 同机 rfsim：软件 UE → gNB → oai-cn5g | [glue/baselines/105-colocated/BASELINE.md](glue/baselines/105-colocated/BASELINE.md) |

下一步：把软件 UE 放进 `sine-user` 容器，经地面 gNB 连 SINE GW 和上述核心网。

## 版本

| 仓库 | 远程 | 提交改动时 |
|---|---|---|
| sine-ran | https://gitee.com/jiangtaoluo/sine-ran | 联调脚本、基线、工作区 |
| sine | https://gitee.com/jiangtaoluo/sine | 星座 / UT / GW |
| openairinterface5g | 上游 OAI；个人分支 `jet_dev` | gNB / UE 协议栈 |

克隆本仓库不会带上 SINE 或 OAI 源码，需要旁边再克隆那两个目录（或按工作区改成本机路径）。
