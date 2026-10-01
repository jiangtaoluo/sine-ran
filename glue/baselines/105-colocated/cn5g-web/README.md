# oai-cn5g Web UI（9999）

105 上的轻量 sidecar：向 `oai_db` 添加/删除 UE 订阅，并从 `oai-amf` 日志读 5GMM 连接状态。**不改** `oai-cn5g` compose/镜像。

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

- **添加 UE**：写入 `AuthenticationSubscription` + `SessionManagementSubscriptionData`（Ki/OPc 与 OAI 默认种子相同；DNN `oai` 静态 IP 自动 `10.0.0.x`）。
- **连接状态**：解析 `docker logs oai-amf` 里周期性的 UE context 表（`5GMM-REGISTERED` / `DEREGISTERED` 等）。只采纳完整 dump；UE 短暂从表中消失时（dereg→re-reg）保留最近已知状态约 60s（`MM_STICKY_SEC`），避免闪 `UNKNOWN`。
- 软 UE 须 `--uicc0.imsi <IMSI>`，密钥与库内默认一致。

## API

- `GET /api/health`
- `GET /api/ues`
- `POST /api/ues` — body 可选 `{"imsi":"001010000000005"}`
- `DELETE /api/ues/<imsi>`
