# oai-smf watchdog（105）

OAI SMF v2.2.1 会假死：进程仍在、healthcheck 仍过，但 ITTI 定时器停、NRF 心跳停，随后被 NRF 清除 → AMF `no SMF candidate` → 无 `oaitun`。

本 watchdog **不改** oai-cn5g 镜像：每 30s 检查一次，确认假死后 `docker restart oai-smf`。

## 判定

1. `oai-smf` 在跑且 uptime ≥ 90s  
2. 最近 `SILENCE_SEC`（默认 45s）日志里没有 `NF Instance Update … HTTP Code: 204`  
3. NRF discovery `target-nf-type=SMF` 为空（或 curl 失败时仍以日志静默为准）  
4. 距上次重启 ≥ `COOLDOWN_SEC`（默认 120s）

## 安装（105）

```bash
# 从 101
scp -r glue/baselines/105-colocated/smf-watchdog jet5g@192.168.0.105:/tmp/
ssh jet5g@192.168.0.105 'bash /tmp/smf-watchdog/install.sh'
```

装到 `/home/jet5g/oai-smf-watchdog`。有免密 sudo 则启用 `oai-smf-watchdog.timer`；否则用 `start.sh` 后台循环。手动装 systemd：

```bash
sudo bash /tmp/install-smf-watchdog-units.sh
# 或:
sudo cp ~/oai-smf-watchdog/oai-smf-watchdog.service \
       ~/oai-smf-watchdog/oai-smf-watchdog.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now oai-smf-watchdog.timer
```

## 日志

`/home/jet5g/oai-smf-watchdog/watchdog.log`

手动跑一次：`~/oai-smf-watchdog/smf-watchdog.sh`
