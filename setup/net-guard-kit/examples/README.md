# 脱敏故障样板（Windows + Clash for Windows 0.20.39 + 国服实时 UDP 网游）

本目录收录一份从真实排查中**100% 脱敏提取**的“千疮百孔”配置与环境快照样板，用于：

- 理解典型复合故障是如何从 **CFW 前端覆写 Bug、Windows SMHNR 并发泄露、游戏 Fake-IP 劫持、第三方加速器僵尸 WFP 驱动、网卡降速/节能与短端口耗尽** 多层叠加出来的；
- 为 `net_check.py`、`startup_dns_guard.py`、`apply_direct_app.py`、`tune_udp_gaming.py` 提供可复现、可回归的参考基准。

> **隐私与安全边界**：本目录所有文件均为脱敏占位样板，**不含**任何真实 `secret`、订阅 URL、代理节点域名/IP、密码、用户路径、游戏账号或公网 IP；以后新增样板时也必须保持同等脱敏标准。

## 文件清单

| 文件 | 对应什么样板 |
| --- | --- |
| `pitfall_clash_profile_sanitized.yml` | 脱敏版 Clash Profile 样板：展示“基础防送中 `dns` / `tun` 本来没坏，但缺少国服 LOL 三层闭环（`fake-ip-filter` / `nameserver-policy` / `PROCESS-NAME`）”及与国际服共进程（`RiotClientServices.exe`）的隔离要点 |
| `pitfall_cfw_tun_override_and_host_pitfalls.example.json` | 脱敏版综合故障现场快照：还原 ① CFW 0.20.39 `isTunEnabled=true` + 缺失 `tunSettings` 导致运行态 `dns-hijack: []` / 抹除 `dns.listen` / `nameserver` 回退 `114/223/8.8.8.8`；② SMHNR 16ms 泄露污染；③ 关掉 Clash 后仍触发的物理网卡 `100Mbps` 降速、URO/USO、多层节能、`XunYouFilter` 僵尸驱动、`nfwfp` 开机常驻与 30 天 35 次 `Tcpip 4266/4231` 短端口耗尽 |

## 一键对照复核命令

```powershell
# 1. 只读体检（含 CFW 覆写风险、UDP 卸载、SMHNR、短端口耗尽、僵尸 WFP 驱动、降速网卡）
python ..\scripts\net_check.py --json-out "$env:TEMP\net_check.json"

# 2. 查看常驻 DNS 守护与 CFW 覆写风险
python ..\scripts\startup_dns_guard.py --status

# 3. 预览并应用国服 LOL 三层直连模板（隔离国际服）
python ..\scripts\apply_direct_app.py --apply lol-cn --dry-run
python ..\scripts\apply_direct_app.py --apply lol-cn

# 4. 预览并应用 Windows UDP 游戏环境与防污染可逆加固
python ..\scripts\tune_udp_gaming.py --status
python ..\scripts\tune_udp_gaming.py --dry-run
```

## 源头避坑一句话

- 在 Clash for Windows 0.20.39 上，如果 Profile 自身已经包含完整的 `dns:` 与 `tun:` 区块，请**关闭 CFW UI 中的 `TUN Mode` 开关**让 Profile 自己托管 TUN，**不要**点开齿轮 `TUN Mode Settings` 直接点 `Save`（否则默认模板会把 `127.0.0.1:1054` 中继、`nameserver-policy` 和 `fake-ip-filter` 在每次重启时覆盖回默认值）。
- 同时保留 `startup_dns_guard.py --watch` 常驻守护作为双保险。
