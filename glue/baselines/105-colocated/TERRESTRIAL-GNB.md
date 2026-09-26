# 105 地面 gNB（常驻，不进 SINE）

给 oai-cn5g 提供一个 **地面 rfsim gNB**：只走实验室管理网 `192.168.0.0/24`，不接 USL / `10.51` / 卫星。异机 UE（如 103）连 `192.168.0.105:4043`。

和手工 `tmux` 启动同一套地址（见 [BASELINE.md](BASELINE.md)），只是改成 systemd，SSH 断开、重启 105 后仍在。

## 安装（在 105 上，要 sudo 密码）

```bash
# 在 101
scp -r glue/baselines/105-colocated/systemd 105:~/oai-gnb-systemd
ssh 105
sudo bash ~/oai-gnb-systemd/install.sh
```

## 日常

```bash
sudo systemctl status oai-gnb
sudo systemctl restart oai-gnb
journalctl -u oai-gnb -e
tail -f ~/ran-logs/gnb.log
```

出门：`pgrep nr-softmodem`、`ss -lntp | grep 4043`、AMF 里 `gnb-rfsim` = **Connected**、`ip -4 addr` 有 `192.168.70.190`。

异机 UE：`--rfsimulator.[0].serveraddr 192.168.0.105`（不要 127.0.0.1）。103 已验证脚本见 [103-host-ue](../103-host-ue/BASELINE.md)。

CN docker 需已在跑（目前已 `restart`/长期 Up）。若重启后网桥 `oai-cn5g` 晚于 gNB 出现，unit 会 `Restart=on-failure` 重试；`ExecStartPre` 最多等桥和 AMF 约 60s。
