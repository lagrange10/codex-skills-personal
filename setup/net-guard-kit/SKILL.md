---
name: net-guard-kit
description: Windows 代理与 TUN 模式防“送中”网络环境体检、当前节点 IP 纯净度评估（住宅/机房/代理标记/原生或跨区广播/DNSBL 黑名单/Google 风控）、IPv6 直连泄露封堵、Clash TUN DNS / Fake-IP 自动修复与前后对比工具包（纯 Python 标准库，跨电脑即用）。当用户要求检查代理/TUN 网络环境、检测当前节点 IP 纯净度与原生属性、排查 Google/AI 服务账号送中或真实 IP 泄露、解决 DNS 11 秒卡顿与污染、关闭物理网卡 IPv6 或在新电脑快速核验代理环境时使用。
---

# Windows 代理 / TUN 防送中网络诊断与修复 (`net-guard-kit`)

本 Skill 封装了一套零外部依赖（仅使用 Python 3.10+ 标准库）的 Windows 网络体检与修复脚本，位于本目录的 `scripts/` 下，可直接在任意 Windows 电脑运行。详细独立说明见 [README.md](README.md)。

## 何时使用

- 排查 Google / Antigravity / Gemini / Claude / OpenAI 账号被“送中”或地区受限的网络原因。
- 评估当前代理节点（或任意指定公网 IPv4）的 **IP 纯净度**（住宅宽带 vs 机房/租用段、VPN/Proxy/Tor 标记、原生 IP vs 跨区广播、DNSBL 黑名单、Google 搜索实时验证码风控与 0~100 评分）。
- 验证 Clash / Mihomo / v2ray 的 TUN 模式是否真正接管公网 IPv4，以及是否存在 **IPv6 绕过 TUN 暴露国内运营商真实 IP** 的泄露。
- 诊断海外域名解析慢（如精准卡 11 秒）或返回运营商 DNS 污染 IP，以及 `198.18.0.2:53` TUN DNS 无响应的问题。
- 在新电脑完成代理环境配置后做一键体检、自动修复并导出前后对比报告。

## 核心脚本（均位于 `scripts/`）

1. `scripts/net_check.py`（纯只读全量体检，7 大模块）：
   - 模块 1：代理进程、Windows 系统代理、环境变量与本地代理端口连通性。
   - 模块 2：TUN 虚拟网卡状态与 Windows 内核真实路由决策（`Find-NetRoute`，兼容任意网段拆分）。
   - 模块 3：IPv4/IPv6 网卡 DNS 配置、TUN 虚拟网卡 DNS（如 `198.18.0.2:53`）UDP 探活、**上游真实递归解析器泄露探测**（`o-o.myaddr.l.google.com TXT`，识别国内电信解析器与 ECS）、Fake-IP 命中与经代理 DoH 权威记录交叉污染检测。
   - 模块 4：三路径出口对比（默认系统栈/TUN、显式本地代理、纯 IPv6 直连泄露实测）+ Cloudflare、**Claude 边缘 (`claude.ai/cdn-cgi/trace`)** 与 Google 自身 GeoIP 地区交叉验证。
   - 模块 5：并发测试 6 项核心服务（Google 204、Gemini Web、Google AI API、GitHub、OpenAI API、Claude Web）双路径连通性。
   - 模块 6：节点 IP 纯净度评估（含**伴随出口 IPv6 核查**、IANA RDAP 原生/租用/底层 `abuse` 与维护主体受限地区识别、7 大有效 DNSBL 含 `dnsbl.spfbl.net` 动态 IP 标记与 Google 搜索实时风控），支持 `--purity-only` 单测或 `--skip-purity` 跳过。
   - 模块 7：**风控护栏与规则只读审计**（脱敏检测 Clash `dns.nameserver` 是否直连国内、本地中继探活、域名节点 `nameserver-policy` 防死锁覆盖数、缺失 `no-resolve` 的 IP 规则与 `GEOIP,CN` 位置、是否缺少 Claude/Anthropic 专属分流规则，以及设备时区/语言与出口国家一致性温和提示）。
2. `scripts/ip_purity.py`（独立节点 IP 纯净度检测脚本，纯只读，支持 IPv4 与 IPv6）：
   - 自动探测当前代理出口（或通过 `--ip <IPv4|IPv6>` 指定任意公网 IP），并发查询 `ipinfo.io/widget/demo`（含 `abuse.country` 两位国家码，不记录 PII）、`proxycheck.io`、`ip-api.com`、`ip2location.io`、`rdap.org`（失败自动重试一次，识别 RIR 跨区广播、租用段名称与 `lir-xx` 注册维护主体）、7 大 DNSBL 黑名单（经 Cloudflare DoH，`dnsbl.spfbl.net` 的 `127.0.0.4` 区分计为动态 IP 标记）、PTR 反向解析与 Google 实时风控信号。
   - 输出 0~100 分制纯净度总评、等级（`A/B/C/D`）、伴随出口 IPv6 画像与逐条扣分明细，支持 `--direct`、`--proxy-port`、`--skip-google-risk`、`--json-out`。
3. `scripts/toggle_nic_ipv6.py`（物理网卡 IPv6 开关）：
   - 自动识别物理网卡（以太网 / WLAN），跳过 Clash / VMware / WSL 等虚拟网卡。
   - 支持 `--status`（查看）、`--disable`（关闭并刷新 DNS 缓存）、`--enable`（一键恢复）；非管理员时自动弹出标准 UAC 提权窗口。
4. `scripts/fix_clash_dns_tun.py`（Clash TUN DNS / Fake-IP / IPv6 / 代理中继修复）：
   - 自动发现 `%USERPROFILE%\.config\clash` 下当前激活的 Profile，仅替换 `ipv6` / `dns` / `tun` 区块，原封不动保留 `proxies` / `proxy-groups` / `rules`。
   - 支持可选 `--relay 127.0.0.1:1054`（写入前先做真实 UDP 查询探活，并自动在内存提取域名形式代理节点生成脱敏的单字符串 `nameserver-policy` 防死锁，可选 `--no-cn-policy`）。
   - 写盘前先用核心 `-t` 校验语法、自动生成 `.bak` 备份、通过本地 REST API 无感热重载并自动恢复所有策略组原有节点选择，随后探活 `198.18.0.2:53`。
   - 支持 `--dry-run` 预览与 `--restore <bak>` 一键回滚。
5. `scripts/proxy_dns_relay.py`（本地 DNS 转 DoH 代理中继）：
   - 仅监听 `127.0.0.1:1054`（UDP，`SO_EXCLUSIVEADDRUSE` 防多开），兼容 `pythonw.exe` 无控制台运行。
   - 线程安全复用 HTTPS Keep-Alive 隧道，建连前强制通过 Clash `/connections` 验证真实连接链非 `DIRECT`/`REJECT`；上游失败时返回标准 `SERVFAIL`，绝不回退国内或运营商 DNS。
6. `scripts/net_diff.py`（前后对比）：
   - 对比两次 `net_check.py --json-out` 导出的 JSON 报告，直观展示每项状态迁移（如 `WARN -> PASS`）与待整改项清零情况。
7. `scripts/scan_nodes.py`（按需手动横向扫描候选节点）：
   - 仅通过本地 REST API 临时切换指定 Selector 策略组（默认跳过国内/香港/占位行），对比纯净度、伴随 IPv6 归属与 `claude.ai/cdn-cgi/trace`，无论成功或异常均在 `finally` 中恢复原选节点；不写入配置文件。
8. `scripts/toggle_timezone.py`（时区切换与一键恢复，区分电脑版与手机版）：
   - **电脑版（Windows）**：`--status` 查看当前时区与备份；`--set <国家码|IANA|Windows时区ID>`（支持 `--dry-run` 预览，首次自动持久化备份至 `%LOCALAPPDATA%\net-guard-kit\timezone_backup.json`，连续切换保留最早原始备份）；`--restore` 一键恢复。优先直调 `tzutil /s`，权限不足走标准 UAC。
   - **手机版（Android ADB）**：`--adb` 自动检测唯一在线 ADB 设备（多台可配 `--serial`），支持 `--status`、`--set <国家码|IANA>`（首次备份 `auto_time_zone` 与 `persist.sys.timezone` 至 `%LOCALAPPDATA%\net-guard-kit\android_timezone_backup.json`，按脱敏设备键隔离，写后强制回读校验）、`--restore` 与 `--dry-run`。
   - **手机版（手动指南）**：`--mobile [ios|android|all]` 输出 iOS / Android 手动切换与恢复步骤。不静默改动系统时间，不影响 TOTP 动态验证码。
9. `scripts/android_adb_check.py`（Android 手机 ADB 零依赖只读网络体检）：
   - 无需在手机安装 Termux 或 Python，直接借由手机内置 `/system/bin/curl` 与只读系统命令检查 VPN/TUN 路由、IPv6 `unreachable` 防护与直连泄露实测、出口 IPv4 / Claude 边缘 / CF 边缘、4 项核心服务连通性、时区/语言/浏览器/私人 DNS 审计，并按需复用电脑端 `ip_purity.py` 评估手机出口 IPv4 与伴随 IPv6 纯净度（支持 `--serial`、`--skip-purity`、`--open-checkmyip`、`--json-out`，默认脱敏无线 ADB IP:端口与设备序列号）。
10. `scripts/toggle_browser_lang.py`（浏览器 `Accept-Languages` 切换与一键恢复，区分电脑版与手机版）：
   - **电脑版（Edge / Chrome）**：`--status`、`--set <国家码|自定义列表>`（首次持久化备份原始语言至 `%LOCALAPPDATA%\net-guard-kit\browser_lang_backup.json`）、`--restore`、`--dry-run`；浏览器运行中默认拒绝覆写 `Preferences`（绝不强杀浏览器丢标签页）。
   - **手机版（iOS / Android）**：`--mobile` 输出 Safari / Chrome / Edge 网页语言切换与恢复步骤。
11. `scripts/apply_direct_app.py` + `scripts/direct_apps.json`（数据驱动国内游戏/应用三层直连引擎）：
   - 将三层直连闭环（`rules` 进程/域名直连、`dns.nameserver-policy` 国内解析、`dns.fake-ip-filter` 排除 Fake-IP）与具体应用清单解耦；新增游戏/应用只需在 `direct_apps.json` 或外部 `--registry <json>` 追加配置。
   - 内置 `lol-cn`（国服英雄联盟 + WeGame + 腾讯 GVoice，严格隔离国际服 `RiotClientServices.exe` 与 `riotgames.com`）、`yuanshen-cn`（国服原神 + 米哈游启动器 HYP，严格隔离国际服 `GenshinImpact.exe` 与 `hoyoverse.com`）与 `wechat-cn` 模板；支持 `--list`、`--status`、`--apply`、`--remove`、`--dry-run`、`--restore`，与 `fix_clash_dns_tun.py` / `startup_dns_guard.py` 共存且幂等。
12. `scripts/tune_udp_gaming.py`（Windows UDP 游戏环境与防污染可逆加固）：
   - 数据驱动覆盖 5 组系统护栏：`udp_stack`（关闭 Win11 全局 UDP URO/USO）、`nic`（动态关闭活跃物理有线网卡的 UDP 校验和卸载/流控/中断调整/多层节能与电源休眠）、`smhnr`（写入 `DisableSmartNameResolution=1` 阻止 TUN DNS 超时瞬间回退物理网卡电信 DNS 污染）、`drivers`（识别并禁用主程序缺失的僵尸加速器 WFP 驱动与失效服务，或通过 `--manual-services` 改为手动按需启动，不删文件）、`autostart`（去重重复 Clash 自启项）。
   - 支持 `--status`、`--dry-run`、`--apply`（首次自动备份至 `%LOCALAPPDATA%\net-guard-kit\udp_gaming_backup.json`，管理员项走标准 UAC 提权）与 `--restore` 一键还原。
13. `scripts/route_bypass.py`（Windows IPv4 LPM 物理路由旁路引擎 — 第 4 层直连闭环）：
   - 彻底解决 Clash Premium (`2023.08.17`) 不支持 `route-exclude-address` 且 `gVisor` 用户态 UDP NAT 在高频网游长连接下出现“单向黑洞 + 60 秒续命死锁”的问题。
   - 复用 `scripts/direct_apps.json` 中的 `bypass_cidrs` 与 `probe_domains`，在 Windows 路由表注入非持久 `ActiveStore` 精准直连路由（前缀 `>= /16` 远长于 Clash TUN 的 `/1 ~ /8`），经最长前缀匹配直接从物理网卡 `MTU 1500` 硬直连，0 经过 WinTun、0 经过 Clash（对局中重启 Clash 也不掉线），同时内置 Fail-Closed 闸门严格拒绝海外敏感段/私网/Fake-IP/过宽段，海外防送中 100% 无损。
   - 支持 `--list`、`--status`（含 `Find-NetRoute` 实测选路验证）、`--apply`、`--sync`（切网/重启自动按最新物理默认网关重建）、`--clear`（一键清空）、`--install-task` / `--uninstall-task`（登录后延迟 30s 高权限无窗自动 `--sync`）及 `--probe-lol-logs`（只读扫描 LOL 历史对局日志核验机房 IP 覆盖率）。
14. `scripts/cli_proxy_guard.py`（所有 CLI 的全面防护 — 代理防直连保险丝）：
   - 专门治理“只开了 Clash TUN、没配 `HTTP_PROXY`/`HTTPS_PROXY` 环境变量”时的隐蔽直连风险：一旦关掉代理软件、TUN 虚拟网卡撤出，Go/Python/Node CLI 和后台托盘监控工具（如定时调用 `agy usage` 的监控）就会沿默认路由直连外网。
   - 支持 `--status`（查看用户级代理环境变量、本地端口探活、`PATH` 多份 `agy.exe` 撞车检测、备份与防火墙摘要，自动脱敏凭据）、`--apply`（合并去重 `NO_PROXY`、首次自动持久化备份至 `%LOCALAPPDATA%\net-guard-kit\cli_proxy_guard_backup.json`、支持可选 `--remove-path` 剔除旧目录与 `--include-all-proxy`、广播 `WM_SETTINGCHANGE` 并默认拦截非回环地址）、`--restore`（按“原存在则还原原值与类型、原不存在则删除”一键回滚）、`--verify`（动态申请空闲死端口模拟关代理，实锤 `urllib` 与 `agy usage` 是否 `fail-closed`（失败即阻断））及 `--print-firewall-cmd`（生成叠加 Windows 防火墙出站阻断规则的管理员命令）。
15. `tests/`（纯标准库离线单元测试套件）：
   - 包含 `test_net_guard_kit.py`、`test_dns_guard_watch.py`、`test_direct_app.py`、`test_udp_gaming.py`、`test_route_bypass.py`、`test_route_bypass_integration.py`、`test_cli_proxy_guard.py`，覆盖全部核心脚本解析、常驻守护状态机、四层直连跨模块协同、LPM 路由旁路安全闸门、CLI 代理保险丝备份回滚与脱敏回归验证。

## 标准执行流程

1. **先只读体检并保留改前快照**（日志与报告写入临时目录或用户工作区，不写入 Skill 目录）：
   ```powershell
   python "<skill-dir>\scripts\net_check.py" --json-out "$env:TEMP\net_before.json"
   ```
   若只想快速单独测当前节点（或指定 IP）的纯净度：
   ```powershell
   python "<skill-dir>\scripts\ip_purity.py"
   python "<skill-dir>\scripts\net_check.py" --purity-only
   python "<skill-dir>\scripts\ip_purity.py" --ip 8.8.8.8
   ```
2. **按实测告警对症修复**（修改系统或配置前向用户说明将执行的动作；不默认改无告警项）：
   - 若实锤 IPv6 直连泄露或公网 IPv6 路由直出物理网卡：
     ```powershell
     python "<skill-dir>\scripts\toggle_nic_ipv6.py" --status
     python "<skill-dir>\scripts\toggle_nic_ipv6.py" --disable
     ```
   - 若 TUN DNS（`198.18.0.2:53`）无响应、存在 DNS 污染或 11 秒慢查询：
     ```powershell
     python "<skill-dir>\scripts\fix_clash_dns_tun.py" --dry-run
     python "<skill-dir>\scripts\fix_clash_dns_tun.py"
     ```
3. **复测验收并输出改前/改后对比**：
   ```powershell
   python "<skill-dir>\scripts\net_check.py" --json-out "$env:TEMP\net_after.json"
   python "<skill-dir>\scripts\net_diff.py" "$env:TEMP\net_before.json" "$env:TEMP\net_after.json"
   ```

## 代理环境下 DNSBL 与双端 IPv6 补充核查

- 若公司/本机网络拦截直连 DoH，导致 `ip_purity.py` 出现 `DNSBL 黑名单: 通过 0/7，异常 7`（全超时），**不要误判为“全部干净”**；可显式经目标 HTTP 代理查 Cloudflare DoH，返回 `Status: 3`（NXDOMAIN）才算未命中：
  ```powershell
  curl.exe -s -m 8 -x 'http://<proxy-host>:<port>' -H 'accept: application/dns-json' 'https://cloudflare-dns.com/dns-query?name=<rev-ip>.<dnsbl>&type=A'
  ```
- 评估多端（电脑 + 手机）代理出口时，不能只看总分和 `loc=JP`；同为 `65/100` 的机房节点，仍须核对 `RDAP 维护标识`（例如含 `lir-hk-*` 香港 LIR 的节点在严风控 AI 服务上风险更高）并注意 IPv6 默认跳过 DNSBL；手机端经仅出站 IPv6 的 `tun0` 代理时，`curl -4` 也可能返回 IPv6 地址。

## 安全与边界

- **严格脱敏**：绝不读取或输出 Clash 的 `secret`、订阅链接、节点服务器地址或代理密码；代理环境变量含凭据时自动脱敏。
- **不污染 Skill 仓库**：`net_check.py` 默认将日志写入 `%TEMP%\net-guard-kit-logs`，不要将本机日志或 JSON 快照存入 Skill 仓库。
- **不绕过系统权限**：修改网卡 IPv6 必须走标准 Windows UAC 提权由用户确认；修改 Clash 配置前必须自动备份并通过语法校验。
- **不擅自变更无关配置**：`fix_clash_dns_tun.py` 仅修改 `ipv6` / `dns` / `tun` 块，并自动恢复原有策略组选中的代理节点。

## 重启后 DNS 反复失效

如果重启后 TUN DNS 再次超时，而手动热重载后恢复，可先运行体检，再预览并执行常规 DNS 修复。确认修复有效后，可安装登录后守护：

```powershell
python scripts\startup_dns_guard.py --install
python scripts\startup_dns_guard.py --status
```

计划任务登录后延迟一分钟启动，等待 Clash，连续两次探测 TUN DNS 超时才调用现有备份、校验与重载流程；健康时不修改。`--run` 可手动执行一次，`--uninstall` 移除计划任务。安装后移动 Python 或工具目录需重新安装。首次重启后应复测；这是一种自动恢复措施，不能证明启动配置的根因已解决。

- 若实锤上游 DNS 泄露至国内解析器（如 `o-o.myaddr.l.google.com TXT` 返回电信/国内 DNS），先启动本地代理 DoH 中继并接入 Clash：
  ```powershell
  python "<skill-dir>\scripts\startup_dns_guard.py" --run
  python "<skill-dir>\scripts\startup_dns_guard.py" --install-startup
  ```
  或手动预览并执行：
  ```powershell
  python "<skill-dir>\scripts\fix_clash_dns_tun.py" --dry-run --relay 127.0.0.1:1054
  python "<skill-dir>\scripts\fix_clash_dns_tun.py" --relay 127.0.0.1:1054
  ```
- 若需要让设备时区与出口地区一致，先区分**电脑版**与**手机版**，不要擅自改动用户系统时区：
  - **电脑版（Windows）**：
    ```powershell
    python "<skill-dir>\scripts\toggle_timezone.py" --status
    python "<skill-dir>\scripts\toggle_timezone.py" --set JP --dry-run
    python "<skill-dir>\scripts\toggle_timezone.py" --set JP
    python "<skill-dir>\scripts\toggle_timezone.py" --restore
    ```
  - **手机版（Android ADB 一键检测与时区切换/恢复，无需安装 Termux）**：
    ```powershell
    python "<skill-dir>\scripts\android_adb_check.py"
    python "<skill-dir>\scripts\android_adb_check.py" --skip-purity --open-checkmyip
    python "<skill-dir>\scripts\toggle_timezone.py" --adb --status
    python "<skill-dir>\scripts\toggle_timezone.py" --adb --set JP --dry-run
    python "<skill-dir>\scripts\toggle_timezone.py" --adb --set JP
    python "<skill-dir>\scripts\toggle_timezone.py" --adb --restore
    ```
  - **手机版（iOS / Android 手动指南）**：
    ```powershell
    python "<skill-dir>\scripts\toggle_timezone.py" --mobile
    ```
- 若需要让浏览器请求语言（`Accept-Languages`）与出口地区一致（不动 Windows 界面中文显示）：
  ```powershell
  python "<skill-dir>\scripts\toggle_browser_lang.py" --status
  python "<skill-dir>\scripts\toggle_browser_lang.py" --set JP --dry-run
  python "<skill-dir>\scripts\toggle_browser_lang.py" --set JP   # 退出浏览器后执行，支持 --restore 一键恢复
  python "<skill-dir>\scripts\toggle_browser_lang.py" --mobile   # 手机端步骤
  ```
- 若需要管理当前用户启动文件夹中的无窗口中继与常驻运行态契约守护快捷方式，可使用 `startup_dns_guard.py --install-startup`（启动项自动以 `--watch` 常驻运行，覆盖开机冷启动、中途重启 Clash、刷新 Profile 与休眠恢复；Clash 退出时保持安静，连续两次探活 `198.18.0.2:53` 超时自动热重载并 `ipconfig /flushdns`）、`--uninstall-startup` 与 `--status`（同时显示 CFW 前端覆写风险、常驻守护 PID、计划任务、启动项快捷方式、`127.0.0.1:1054` 与 `198.18.0.2:53` 实时探活与运行态漂移状态）。

登录守护会在规则开头添加 `1.1.1.1/32`、`1.0.0.1/32`、`cloudflare-dns.com`、Claude/Anthropic 专属域名（自动绑定 `🤖 Claude` -> `🤖 OpenAI` -> `🚀 节点选择`，支持 `--claude-policy` 覆盖）、`DOMAIN-KEYWORD,google` 及 `scripts/google_domains.txt` 域名规则，同时自动将 `GEOIP,CN` 后置到所有域名规则之后并为 `IP-CIDR`/`IP-CIDR6` 补齐 `no-resolve`；先校验并备份，随后验证新连接并清理匹配的直连旧连接。故障修复时自动附带 `--relay 127.0.0.1:1054`，防止把上游覆盖回国内 DNS。清单 `scripts/google_domains.txt` 是 MetaCubeX meta-rules-dat 的 geosite/google 和 geosite/youtube 快照，更新于 2026-12-19，必须与脚本一起保存。纯 IP 连接无法通过域名规则识别，不可声称覆盖所有 Google/AI 流量。

## TUN + 代理 DoH 模式下国内游戏与桌面程序直连（三层闭环与排障边界）

启用 `--relay 127.0.0.1:1054` 防送中后，仅在 `rules` 里写 `RULE-SET` 或 `DIRECT` 往往不足以让国内网游或桌面程序正常直连（容易出现“分流命中 `DIRECT`，却仍走海外 DoH 解析出跨区慢 CDN IP”或游戏客户端排斥 `198.18.x.x` Fake-IP 的问题）。按以下三层闭环配置即可在不破坏海外防送中的前提下实现正常直连：

1. **分流层（位于 `# net-guard-google-end` 之后、策略组与 `RULE-SET` 之前）**：
   - 使用 `PROCESS-NAME,<App>.exe,DIRECT` 兜底裸 IP、UDP 长连接以及同时走 TUN 与本地混合端口的流量（例如国服游戏本体、启动器、微信/QQ 等）。
   - 对国内 `.com`/`.net` 业务域名同时写显式 `DOMAIN-SUFFIX,<domain>,DIRECT`（注意国服与国际服域名隔离，避免误直连国际服或双服共用可执行文件）。显式规则还能让 `fix_clash_dns_tun.py` 自动识别并写入国内 `nameserver-policy`，弥补脚本不解析 `RULE-SET` 的盲区。
2. **DNS 解析层（`dns.nameserver-policy` → `'223.5.5.5'`）**：
   - 确保显式直连的国内 `.com`/`.net` 域名走国内 DNS，拿到本地最优节点 IP，避免经海外 DoH 解析出现 200~500ms 延迟与跨区回源。海外敏感域名（Google/Claude/OpenAI/Cloudflare 等）仍留给 `127.0.0.1:1054`。
3. **Fake-IP 排除层（`dns.fake-ip-filter`）**：
   - 对真实 IP 敏感的游戏、语音、UDP 会话、反作弊或登录校验域名加入 `dns.fake-ip-filter`，直接返回真实国内 IP。`fix_clash_dns_tun.py` 与 `startup_dns_guard.py` 会自动保留 Profile 中已有的非敏感自定义条目（仍受敏感域名与宽泛通配 Fail-Closed 拦截）。
   - **热重载后务必重启目标游戏/程序**，释放重载前建立的旧 UDP 会话与旧 Fake-IP 缓存。

**验收四项**：`@198.18.0.2:53` 与系统解析返回真实国内本地 IP（毫秒级）；Clash `/connections` 与日志确认进程和域名 `100%` 命中 `DIRECT`；目标程序重启后无新增超时断线；Google / Claude 仍返回 `198.18.x.x` Fake-IP 且出口地区未漂移。

**底层排障边界**：在 Windows + Clash Premium TUN 模式下，命中 `DIRECT` 仍是经 `wintun (MTU 9000) -> 用户态协议栈 -> 物理网卡 (MTU 1500)` 的逻辑直连。若三层配齐并重启程序后日志已全 `DIRECT` 且 DNS 正确，实时 UDP 游戏仍频繁超时断线，应继续按序排查：① 彻底退出代理/停用 TUN 做 5 分钟对照实验；② 检查第三方加速器残留 WFP 内核驱动冲突；③ 排查 Windows 动态短端口耗尽（事件日志 `Tcpip 4231/4266`）与第一跳网关延迟抖动；④ 必要时迁移至 Mihomo / sing-box 或改用系统代理分流。

## 所有 CLI 的全面防护：代理防直连保险丝

平时靠 Clash TUN 模式上网却没配 `HTTP_PROXY` / `HTTPS_PROXY` 环境变量？这里藏着一个特别容易忽略的大坑：像 `agy` 这类 Go 写的 CLI 默认根本不认 Windows 的“系统代理”开关，平时能连上全靠 TUN 虚拟网卡在路由层接管流量！一旦关掉代理软件、虚拟网卡一撤，默认路由 `0.0.0.0/0` 立刻接盘——**不管是手敲命令还是后台蹲着查额度的托盘监控，都会真刀真枪往外发直连请求！**

把用户级 `HTTP_PROXY` 与 `HTTPS_PROXY` 死死绑在本地代理端口（比如 `http://127.0.0.1:7890`），就像给整条插线板焊上了一根保险丝：代理开着时顺顺当当走本地端口；代理一关，所有认环境变量的 CLI 只会死磕这扇关着的门，秒报 `connection refused` 直接罢工（即 `fail-closed`（失败即阻断，不回退直连）），绝不偷偷直连裸奔！

```powershell
# 1. 只读体检：看环境变量、代理端口、PATH 里有没有多个 agy.exe 撞车、防火墙规则
python "<skill-dir>\scripts\cli_proxy_guard.py" --status

# 2. 先预览再安装（首次会自动备份原始环境变量到 %LOCALAPPDATA%\net-guard-kit\cli_proxy_guard_backup.json）
python "<skill-dir>\scripts\cli_proxy_guard.py" --apply --port 7890 --dry-run
python "<skill-dir>\scripts\cli_proxy_guard.py" --apply --port 7890

# 顺便摘掉旧遗留目录（例如老工具留在 User PATH 里的旧 agy 目录，保留原类型和其余顺序）
python "<skill-dir>\scripts\cli_proxy_guard.py" --apply --port 7890 --remove-path "<旧遗留目录>"

# 3. 无损实测熔断效果（不关你的 Clash！动态申请一个空闲死端口模拟关闭代理）
python "<skill-dir>\scripts\cli_proxy_guard.py" --verify

# 4. 随时一键还原（原值还原，原本不存在的变量自动删除）
python "<skill-dir>\scripts\cli_proxy_guard.py" --restore

# 5. 想再叠一道内核级防火墙兜底（防其他程序清空环境变量绕过）？打印现成管理员命令
python "<skill-dir>\scripts\cli_proxy_guard.py" --print-firewall-cmd
```

**防坑小抄：**
- **旧窗口不热更新**：写完已自动广播 `WM_SETTINGCHANGE`（Windows 环境变量变更通知），但之前已经开着的终端和后台托盘工具不会变，新开终端或重启监控工具才会吃到新环境变量！
- **全局生效有副作用**：关掉 Clash 后，`git`、`curl`、`python`、`npm` 等所有认这两个变量的 CLI 也会跟着报错罢工；要临时直连某个工具，在当前终端清一下变量或把域名/内网段补进 `NO_PROXY`（跳过代理的直连白名单，默认合并去重保留 `localhost,127.0.0.1,::1`）就行。
- **别忘了查 `PATH` 撞车**：老工具遗留的旧 `agy.exe` 如果排在官方 `Google.AntigravityCLI` 前面，`agy` 还是会调到旧版本！跑一遍 `--status` 就能一眼抓出来。
- **内核级兜底要配对使用**：加了 `--print-firewall-cmd` 输出的 `RemoteAddress = Internet` 出站阻断规则后，目标程序必须经 `127.0.0.1` 代理端口联网；光靠 TUN 不配环境变量反而会被这条防火墙拦住。
- **默认锁死回环地址**：脚本默认拦截非回环（非 `127.0.0.1` / `localhost` / `::1`）代理地址以防手滑误绑，同时自动脱敏 URL 里的账号密码；真有特殊需求再显式加 `--allow-non-local`。
- **连续 `--apply` 不覆盖老底子**：首次原始快照会一直保留最早那份，哪怕改了好几回，一条 `--restore` 照样回到最初状态！

## 脱敏故障样板

`examples/` 收录了 100% 脱敏的 Windows + Clash for Windows 0.20.39 + 国服 LOL 复合故障样板（[examples/README.md](examples/README.md)）：包含 `pitfall_clash_profile_sanitized.yml` 与 `pitfall_cfw_tun_override_and_host_pitfalls.example.json`，仅用于排障对照与回归参考；绝不提交真实 `secret`、订阅 URL、代理节点或公网 IP。
