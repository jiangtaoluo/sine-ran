# oai-cn5g Web UI（9999）

105 上的轻量 sidecar：展示核心网 / gNB / UE 状态（5GMM 来自 `oai-amf` 日志），并可复位网元、清除残留会话、强制关闭已附着的 5G UE。订阅增删走 API 或 MySQL。**不改** `oai-cn5g` compose/镜像。

## 地址

| 项 | 值 |
|---|---|
| URL | `http://192.168.0.105:9999/` |
| MySQL | `192.168.70.131` / `test`/`test` / `oai_db` |
| AMF 容器 | `oai-amf` |

## 安装（在 105）

```bash
# 从 101
scp -r glue/baselines/105-colocated/cn5g-web jet5g@192.168.0.105:/tmp/
ssh jet5g@192.168.0.105 'bash /tmp/cn5g-web/install.sh'
```

装到 `/home/jet5g/oai-cn5g-web`。若本机有免密 sudo，会启用 `oai-cn5g-web.service`；否则用 `start.sh` 后台启动，之后可手动：

```bash
sudo cp ~/oai-cn5g-web/oai-cn5g-web.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now oai-cn5g-web
```

## 行为

- **状态页**：自上而下为核心网 → gNB / UE（同一区域，tab 切换，一次只显示一张表）→ NAS 消息（无添加/删除表单）。gNB 与 UE 之间拖动分割线可改 NAS 区域高度，高度记在浏览器里；双击分割线恢复默认比例。
- **Core**：上排静态配置（PLMN / DNN / SST / AMF·SMF·UPF·DN IP）；下排容器健康指示灯（AMF、SMF、UPF、DNN、PE 等，绿=健康运行）。右侧可 **清除残留会话**（先重启 UPF，再重启 SMF，AMF 不动）或单独复位 UPF / SMF / AMF。复位会拆掉在线会话，页面会等到容器健康（没有健康检查则等到 running）。
- **UE 强制关机**：已附着的行可以强制关机。网管按 UtRegistry 里的容器名，在 UT 宿主机上先写入 `/tmp/sine-ue-watch.stop`，再 `docker update --restart=no`、`docker kill`、`docker rm -f`。不等待 NAS 注销，核心网里的会话可能还在，需要再清除残留会话。远端宿主机走 `ssh`（`UT_SSH_USER`，默认 `ut`，BatchMode）。
- **gNB**：实时状态 + AMF NG；**Host** 列在表末（`lab.json` `host` / `host_ip`）。
- **5GMM**：解析 `docker logs oai-amf` 里周期性的 UE context 表（`5GMM-REGISTERED` / `DEREGISTERED` 等）。只采纳完整 dump；UE 短暂从表中消失时（dereg→re-reg）保留最近已知状态约 60s（`MM_STICKY_SEC`），避免闪 `UNKNOWN`。
- **CM**：这版 AMF 表没有 CM 列，表里的 RAN UE NGAP ID 在注销后仍会留着，不能当成在线。`CM-CONNECTED` 来自 `Associating SUPI … with NAS context`（Initial UE Message）；`CM-IDLE` 来自 `UE Context Release Complete`（与表中的 NGAP ID 对上）。USL 断开后常见的是 **5GMM 仍为 REGISTERED、CM 变为 IDLE**。进程启动时回放约 6h（`AMF_HISTORY_SINCE`），之后靠短窗口增量，状态记在进程里。
- **NAS**：UE 表下方单独一张表，按时间从早到晚，最新一条在最下面，刷新后滚动停在最新消息。右侧 **导出** 下载当前列表的 CSV，**清除** 清空列表；清除时刻之前的日志不会再填回来，之后新出现的消息仍会显示。每条有 UTC 时间、UE、源、目的、层（N1，UE Context Release 为 N2）、消息名、内容（GUTI、NGAP ID、PDU Session ID、UE IPv4 等）。悬停显示路径和 AMF/SMF 日志原文。来自日志标记，不是抓包。每个 UE 最多保留 200 条。关机时先记 UE 的 `Deregistration Request`，AMF 发出接受后再记 `Deregistration Accept`。同一 IPv4 上再次建立 PDU 会话时，仍记一条新的 `PDU Session Establishment Accept`。`UE Context Release` 用来区分「空口放掉、NAS 没有退注册接受」，并按当时的 NGAP ID 归属，避免后一次注册把前一次释放盖掉。
- **PDU**：解析 `docker logs oai-smf`。`ACTIVE #n` 是会话仍锚定（含 PAA IPv4）；N4 `method modify`（含 AN release）不拆会话。`method release` 且 UPF 接受后为 `RELEASED`。UE IP 只在 `ACTIVE` 时显示。`SMF_HISTORY_SINCE` 默认 `6h`。
- 订阅增删仍可用 API（`POST` / `DELETE /api/ues`），或直接改 MySQL。

## API

- `GET /api/health` — 含 `containers[]` 健康摘要
- `GET /api/lab` — Identity / RAN / CN / **gnbs[]** / **containers[]**
- `GET /api/ues` — 订阅 + AMF/SMF 状态；每行附带 `name`/`ue_gw`/`ue_gnb`/RAN/AMF
- `POST /api/ues` — body 可选 `{"imsi":"001010000000005"}`（API 保留，UI 不提供）
- `DELETE /api/ues/<imsi>`
- `POST /api/cn/reset` — body `{"target":"sessions"|"upf"|"smf"|"amf"}`。`sessions` 依次 `docker restart` UPF、SMF。忙时 409，失败 502。
- `POST /api/ues/<imsi>/poweroff` — 强制关闭该 IMSI 在 UtRegistry 中的 UT 容器。不接受客户端传入的容器名。
- `POST /api/nas/clear` — 清空 NAS 列表，并记下清除时刻。
- `GET /api/nas/export` — 下载当前 NAS 列表 CSV。

## 页面布局

1. **Core (CN)**：静态配置一行 + 容器健康指示灯一行
2. **gNB / UE**：同一块区域，tab 切换。gNB 是表格式列表（`lab.json` → `gnbs[]`；可多条；缺省时由 identity+ran+cn 合成一条）。UE 是订阅与 5GMM 状态表。
3. **NAS**：全部已解析的空口消息，列是时间、UE、源、目的、层、消息、内容。与上方列表之间的分割线可上下拖动，调整 NAS 区域高度。

`ran.prb` / `gnbs[].prb` 镜像 `ut/catalog.json` `common.ran`。

容器列表默认：AMF / SMF / UPF / DNN(`oai-ext-dn`) / PE(`sine-5g-pe`) / NRF / UDR / UDM / AUSF / MySQL；可用 `lab.json` → `cn.containers` 覆盖（`{label, container}`）。

## gNB 表格列

| 列 | 来源 |
|---|---|
| Name / Type | `gnbs[].name`（如 `gnbCQ001`）· `kind`（TN） |
| Status | `systemctl` 单元 + `nr-softmodem` + rfsim 端口监听 → `running` / `starting` / `stopped` / `failed` |
| AMF NG | `docker logs oai-amf` 周期性 gNB 表（`Connected` 等） |
| RAN / Channel | band · DL · PRB · μ / AWGN · ploss |
| Lon / Lat | `gnbs[].lon` / `lat`（TN 固定站与 `gsCQ` 同址：106.48, 29.591） |
| Host（末列） | `gnbs[].host` + `host_ip` |

## UE 表格列

| 列 | 来源 |
|---|---|
| 5GMM | AMF UE context 表。注册成功，不等于空口还在 |
| CM | N2：`CM-CONNECTED` / `CM-IDLE`。未注册或尚未看到事件时为 `—` |
| PDU | SMF：`ACTIVE #会话号` / `RELEASED`。会话可以在 CM-IDLE 时仍然锚定 |
| UE IP | SMF 分配的 PAA IPv4，仅 PDU `ACTIVE` 时显示 |
| RAN ID / AMF ID | AMF 表中的 RAN UE NGAP ID、AMF UE NGAP ID（十六进制） |
| Name / GW / gNB | `lab.json` inventory（缺省仅 GW/gNB 用实验室默认） |
| RAN | band · DL MHz · PRB · μ（同源 catalog `common.ran`） |
| Channel | AWGN · ploss |
| DNN / SST | MySQL 订阅；缺省回落 lab |
| AMF | lab 默认 `192.168.70.132` |
| Host | SINE master Mongo `sine.UtRegistry` 中已 attach 的 UT：远端取 `host_ip`，本地 attach 显示 master IP；未运行显示 `—`。可用 inventory `host_ip` 静态兜底 |
| 操作（末列） | 已附着时可强制关机；未附着按钮不可用 |

Host 列需要 `pymongo`，并能连到 master Mongo：环境变量 `SINE_MASTER_IP`（默认 `192.168.0.101`）、`SINE_MONGO_URI`（默认 `mongodb://$SINE_MASTER_IP:27017`），结果缓存 `UT_HOST_TTL_SEC`（默认 5s）。

改 `lab.json` 后重启 `oai-cn5g-web`（或至少确保文件在安装目录）。`install.sh` 会拷贝 `lab.json`。
