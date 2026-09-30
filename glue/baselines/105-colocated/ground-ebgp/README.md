# GW↔5G 地面 eBGP（105）

PE 双归属，GW 不接入 `oai-cn5g`。GS LAN（`sine_lan_gsCQ`）与 media **常驻**：`GW>>> add` 不删网、不重建 media。

```text
sine-gw-gsCQ  AS 65101  10.51.1.1
        eBGP（关口 LAN，常驻）
sine-5g-pe    AS 65200  10.51.1.2 / 192.168.70.140
        直连
oai-cn5g      192.168.70.128/26

sine-media-gsCQ  10.51.1.10   （留在 sine_lan_gsCQ 上）
```

`192.168.70.191` 是 CN 网广播地址，PE 用 `.140`。对 FDL 挂 `PL_TO_FDL`（deny `70.128/26`）。

105 上没有 sine-ran 仓库。在 101 把目录放到 jet5g 家目录后再装：

```bash
# 101
scp -r glue/baselines/105-colocated/ground-ebgp 105:/home/jet5g/glue/baselines/105-colocated/
# 105，家目录 /home/jet5g
bash glue/baselines/105-colocated/ground-ebgp/sine-5g-ebgp.sh
sudo bash glue/baselines/105-colocated/ground-ebgp/install.sh
```

`install.sh` 会启用：

- `sine-5g-ebgp.service`（开机保证 PE 双归属 + eBGP）
- `sine-5g-pe-lan-watch.timer`（每分钟：PE 若丢失 `10.51.1.2` 则 `network connect` 并重跑 eBGP）

SINE `GW>>> add gsCQ` 在挂好 LAN/media 后也会调用 `sine-5g-ebgp.sh`（若本机已安装）。

若仍看到 `From 192.168.70.140 … Redirect Host`，手动：

```bash
bash /home/jet5g/glue/baselines/105-colocated/ground-ebgp/sine-5g-ebgp.sh
# 或
bash /usr/local/sbin/sine-5g-pe-lan-watch.sh
```

OAI 软 UE 看 media 走 UPF N6，不改 SINE UT 的默认回程（仍 `via 10.51.1.1`）：

```text
oai-upf          10.51.1.0/24 via 192.168.70.140
sine-media-gsCQ  10.0.0.0/16 via 10.51.1.2
sine-5g-pe       10.0.0.0/16 via 192.168.70.134
```

去往 `10.51.1.0/24` 的 UE 源地址不做 SNAT（ext-dn / 公网仍 SNAT 成 `.134`）。UPF、media 或 PE 重建后：

```bash
bash glue/baselines/105-colocated/ground-ebgp/upf-media-routes.sh
```

拆掉常驻 LAN / media（实验室全清）：

```bash
python3 gw/clean_gw.py --lan
# 或
python3 gw/clean_gw.py --networks
```
