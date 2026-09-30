# 三张网（冻结）

物理上 **GW 和 5G 都可以放在 105**（关口站和核心网机柜并柜）。必须保持三张 **L3 岛**，不要并到同一网桥。

```text
① 星座（含 USL / FDL）     ② 关口 LAN（常驻）        ③ 5G（gNB + CN）
172.16 / 172.20 / 172.23   10.51.1.0/24              192.168.70.128/26
10.64                      GW .1  PE .2  media .10   AMF .132  UPF .134
FDL eBGP 星座↔GW           宿主机 .254 不用作业务      gNB NG/N3 .190
                                                    ext-dn .135

101 仿真星座；103 UT 经 ① 进关口。
105 同时跑 sine-gw-gsCQ（②）和 oai-cn5g + oai-gnb（③）。
管理网 192.168.0.0/24 只做 SSH/O&M，不算这三张数据面。
```

② 的 Docker 桥 `sine_lan_gsCQ` 是 **常驻业务/Media LAN**：`GW>>> add` 只重建 GW 容器并 `network connect`，**不删网、不重建 media**。PE 与 media 留在同一桥上。普通 `clean_gw` 也不拆这张网；要拆时显式 `--lan`。

透明载荷：Uu 在 ①（弯管到关口），**N2/N3 只在 ③ 内**（及 ②↔③ 的地面互联），不进 FDL。

业务 IP 和 USL 链路地址（`172.16`）分开。谁分配由终端类型和载荷决定：

| 终端 | 载荷 | 业务地址 |
|---|---|---|
| VSAT | 再生 | 卫星，`10.80.0.0/16` 里每星一个 `/24` |
| VSAT | 透明 | 关口，`10.81.0.0/16`（bent-pipe 是 gsCQ） |
| 5G | 透明或再生 | 5GC 的 PDU 地址。再生且 UPF 在星上时，仍是星上那份 UPF，不进 VSAT 地址池 |

## 105 同机规则

- ② 和 ③ 各用各自的 Docker 网：`sine_lan_gsCQ`（`10.51.1.0/24`）与 `oai-cn5g`（`70.128/26`）。
- GW↔5G 走 **地面 eBGP**（GW AS 65101 `10.51.1.1` ↔ PE AS 65200 `10.51.1.2` / `192.168.70.140`）。PE 双归属；**GW 不接入 oai-cn5g**。脚本：[`baselines/105-colocated/ground-ebgp/`](baselines/105-colocated/ground-ebgp/)。
- `GW>>> add` 后 SINE 会调用 `sine-5g-ebgp.sh` 把 PE 挂回 ②；105 上 `sine-5g-pe-lan-watch.timer` 每分钟兜底检查。
- 不要把 `192.168.0.0/16`、`192.168.70.0/26` 从 GW 指向卫星。GW 对 FDL 邻居挂 `PL_TO_FDL`（deny `70.128/26`）。
- `10.51.1.254` 是 Docker 网关，不当 gNB/AMF 地址。gNB 业务地址仍是 `192.168.70.190`。
- rfsim（4043）走管理网或 ③，不走 USL。

地面互联未做之前，103 软 UE 连 `192.168.0.105:4043` 仍是实验室直达，不算过卫星。
