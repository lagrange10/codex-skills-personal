# Windows 代理 / TUN 防送中网络诊断与修复工具包 (`net-guard-kit`)

一套**零第三方依赖（仅使用 Python 标准库）**、可整包复制到任意 Windows 电脑直接运行的网络体检与修复工具包。专门用于排查和解决使用 Clash / TUN 模式时常见的**真实国内 IP 泄露（IPv6 绕过）、DNS 污染与 11 秒卡顿、Google 地区误判（送中风险）以及节点 IP 纯净度评估**问题。

---

## 一、环境要求

- **操作系统**：Windows 10 / 11（内置 PowerShell 5.1 即可，无需额外安装模块）
- **Python 版本**：Python 3.10+（无需 `pip install` 任何第三方包）
- **移植方式**：直接将整个 `net-guard-kit` 文件夹复制到另一台电脑的任意位置即可运行（**不包含任何个人账号、密钥、订阅链接或节点信息**）。

---

## 二、工具包目录与脚本说明

| 文件 | 作用 | 是否修改系统/配置 |
| :--- | :--- | :--- |
| `net_check.py` | **核心全量体检脚本**：7 大模块全面检查代理、TUN 路由、DNS 污染与上游泄露（含 `o-o.myaddr.l.google.com TXT`）、三路径出口（含 Cloudflare/Claude 边缘与 Google GeoIP、IPv6 实测）、6 项海外/AI 服务连通性、节点 IPv4/IPv6 纯净度以及 Clash 规则/设备时区审计 | 否（纯只读） |
| `ip_purity.py` | **独立节点 IP 纯净度检测脚本**：支持 IPv4 与 IPv6，多源评估住宅/机房/VPN 标记、IANA RDAP 原生/租用/底层 `abuse` 与维护主体受限地区、7 大 DNSBL 黑名单（含 `dnsbl.spfbl.net` 动态 IP 标记）、PTR 与 Google 实时风控，输出 0~100 分与扣分明细 | 否（纯只读） |
| `proxy_dns_relay.py` | **本地 DNS 转 DoH 代理中继**：仅监听 `127.0.0.1:1054`（UDP，`SO_EXCLUSIVEADDRUSE` 防多开），HTTPS Keep-Alive 隧道复用且强制核实 Clash 非 `DIRECT`/`REJECT` 代理链，失败返回 `SERVFAIL` 不回退国内 DNS | 是（本地后台监听） |
| `fix_clash_dns_tun.py` | **Clash TUN DNS & Fake-IP 修复脚本**：自动定位当前激活的 Clash 配置文件，补齐 `tun.dns-hijack` + `fake-ip` + `ipv6: false`，支持 `--relay 127.0.0.1:1054` 接入代理 DoH 中继并自动生成脱敏的域名节点防死锁 `nameserver-policy` | 是（带自动备份与一键回滚） |
| `startup_dns_guard.py` | **登录后自动守护脚本**：支持计划任务（`--install`/`--uninstall`）与当前用户启动文件夹（`--install-startup`/`--uninstall-startup`），自动保活代理 DoH 中继、注入 DoH/Google 规则、后置 `GEOIP,CN`、补齐 `IP-CIDR` `no-resolve` | 是（带自动备份与语法校验） |
| `toggle_nic_ipv6.py` | **物理网卡 IPv6 开关脚本**：自动识别以太网 / WLAN 物理网卡（跳过虚拟网卡），支持一键查看、关闭或恢复 IPv6，堵死 IPv6 绕过 TUN 暴露国内运营商真实 IP 的漏洞 | 是（需 UAC 管理员确认，支持一键恢复） |
| `net_diff.py` | **改前 / 改后报告对比工具**：对比两次 `net_check.py --json-out` 导出的 JSON 报告，直观展示每一项状态变化与整改结果 | 否（纯只读） |
| `scan_nodes.py` | **按需节点横向扫描脚本**：临时切换策略组比较候选节点纯净度、伴随 IPv6 归属与 Claude 边缘延迟，`finally` 自动恢复原选节点 | 否（仅临时切组并恢复） |
| `toggle_timezone.py` | **时区切换与一键恢复（区分电脑版与手机版）**：电脑版 Windows 支持 `--status` / `--set` / `--restore`；Android ADB 支持 `--adb`（备份 `auto_time_zone` 与时区并回读校验，支持 `--dry-run` / `--restore`）；`--mobile` 输出 iOS / Android 手动指南 | 电脑版或 `--adb` 的 `--set`/`--restore` 修改时区（带备份可恢复） |
| `android_adb_check.py` | **Android 手机 ADB 零依赖只读体检**：无需安装 Termux/Python，检测 VPN/TUN、IPv6 防直连泄露、出口与 Claude 边缘、核心服务连通性、时区/语言/浏览器/私人 DNS，并复用 `ip_purity.py` 评估手机出口纯净度 | 否（纯只读；仅 `--open-checkmyip` 会拉起浏览器） |
| `toggle_browser_lang.py` | **浏览器 `Accept-Languages` 切换与一键恢复（区分电脑版与手机版）**：电脑版支持 Edge/Chrome（运行中保护不强杀浏览器，带备份与 `--restore`）；手机版 `--mobile` 输出步骤 | 电脑版 `--set`/`--restore` 修改浏览器语言 |
| `cli_proxy_guard.py` | **所有 CLI 的全面防护（代理防直连保险丝）**：把用户级 `HTTP_PROXY` / `HTTPS_PROXY` 锁定到本地回环代理端口（合并 `NO_PROXY`、默认拦截非回环地址），顺带体检 `PATH` 中多个 `agy.exe` 撞车、动态死端口熔断实测与防火墙命令生成 | 是（带首次原始备份、`--dry-run` 与 `--restore` 一键还原） |
| `tests/test_cli_proxy_guard.py` | **CLI 代理保险丝离线单元测试**：验证 URL 脱敏、回环地址安全闸门、`NO_PROXY` 合并、`PATH` 剔除、熔断输出判定及备份回滚闭环 | 否（离线只读） |
| `tests/test_net_guard_kit.py` | **离线单元测试套件**：纯标准库 `unittest`，验证 DNS 中继解析、防死锁配置幂等、规则优化、节点扫描过滤排序、时区/浏览器语言备份恢复、IPv6/RDAP/SPFBL 判定及脱敏约束 | 否（离线只读） |
| `README.md` | 本使用说明书 | — |

> 运行 `net_check.py` 后，默认会在系统临时目录 `%TEMP%\net-guard-kit-logs` 中生成（也可通过 `--log-dir` 自定义），不会污染 Skill 目录带时间戳的详细 `DEBUG` 日志，方便随时排障。

---

## 三、换到新电脑后的推荐标准操作流程（4 步搞定）

打开 PowerShell 或 CMD，先 `cd` 进入本工具包目录（例如 `cd D:\tools\net-guard-kit`）：

### 第 1 步：先做一次体检并保存“改前快照”
```powershell
python scripts\net_check.py --json-out logs\before.json
```
- 控制台会打印简洁的 6 大模块检查结果与**可执行改进建议**；
- 如想在控制台看到更详细的底层调试信息，加上 `-v` 参数即可。

### 单独测当前节点（或指定 IP）的纯净度
如果你只想快速评估当前挂着的节点干不干净（不用跑全量路由与服务体检），可以直接运行：
```powershell
python scripts\ip_purity.py
```
或者通过全量脚本的单模块模式（同时记录日志、支持导出 JSON）：
```powershell
python scripts\net_check.py --purity-only
```
也可以指定任意公网 IPv4 进行离线信誉与原生性核查（自动跳过 Google 实时风控探测）：
```powershell
python scripts\ip_purity.py --ip 8.8.8.8
```

### 第 2 步：若提示「实锤 IPv6 直连泄露 / IPv6 路由直出物理网卡」
先查看当前网卡 IPv6 状态：
```powershell
python scripts\toggle_nic_ipv6.py --status
```
一键关闭物理网卡（以太网 / WLAN）的 IPv6 并刷新系统 DNS 缓存（若当前非管理员终端，会自动弹出 Windows UAC 授权框，点“是”即可）：
```powershell
python scripts\toggle_nic_ipv6.py --disable
```
> 随时可一键恢复：`python scripts\toggle_nic_ipv6.py --enable`

### 第 3 步：若提示「TUN DNS 无响应 / 疑似 DNS 污染 / 慢查询」
先预览将要修改的目标配置文件和配置块（不写入磁盘）：
```powershell
python scripts\fix_clash_dns_tun.py --dry-run
```
确认无误后执行修复（自动做 `-t` 语法校验、自动备份原配置、热重载并自动恢复你原来选中的代理节点）：
```powershell
python scripts\fix_clash_dns_tun.py
```
> **提示**：如日后更新机场订阅后配置被覆盖，再次运行 `python scripts\fix_clash_dns_tun.py` 即可重新注入并热重载。
> 如需回滚到修改前，脚本执行完毕会打印对应的 `--restore` 完整回滚命令。

### 第 4 步：复测验收并对比前后变化
```powershell
python scripts\net_check.py --json-out logs\after.json
python scripts\net_diff.py logs\before.json logs\after.json
```
目标健康状态：**前 6 项 `PASS`、Fake-IP 全命中且上游 DNS 无国内泄露、IPv6 无本机泄露、Cloudflare/Claude 边缘与 Google GeoIP 均为目标海外地区（非 `CN`/`HK`）、核心服务 `6/6` 双路径全通、节点纯净度 `>= 70` 且零恶性黑名单/零风控拦截、模块 7 无严重分流或中继异常**。

---

## 四、各脚本常用参数速查

### 1. `net_check.py`
```powershell
python scripts\net_check.py --help
```
- `--proxy-port 7890`：手动指定本地代理端口（默认自动从系统代理推导，缺省 `7890`）
- `--timeout 8.0`：单次 HTTP 请求超时秒数
- `--skip-ipv6`：跳过纯 IPv6 直连泄露探测
- `--skip-purity`：跳过模块 6（节点 IP 纯净度评估）
- `--purity-only`：仅检查本地代理端口并测试节点 IP 纯净度
- `--ip <IPv4>`：在纯净度检测中指定待测公网 IPv4
- `-v / --verbose`：控制台同时输出完整 `DEBUG` 日志（日志文件默认始终包含完整 `DEBUG`）
- `--json-out logs\report.json`：额外导出结构化 JSON 报告

### 2. `ip_purity.py`
```powershell
python scripts\ip_purity.py --help
```
- `--ip <IPv4>`：指定待测公网 IPv4（不指定则自动探测当前出口）
- `--proxy-port 7890`：手动指定本地代理端口
- `--direct`：强制走默认系统栈/TUN，不使用显式本地 HTTP 代理端口
- `--skip-google-risk`：跳过 Google 搜索实时风控/验证码探测
- `-v / --verbose`：显示各数据源与 DNSBL 明细
- `--json-out logs\purity.json`：导出结构化 JSON 纯净度报告

### 3. `fix_clash_dns_tun.py`
```powershell
python scripts\fix_clash_dns_tun.py --help
```
- `--clash-dir "<目录>"`：指定 Clash 配置目录（默认 `%USERPROFILE%\.config\clash`，便携版可手动指定 `data` 目录）
- `--profile "<路径>"`：手动指定某份 Profile YAML 文件
- `--clash-exe "<路径>"`：手动指定 `clash-win64.exe` 或 `mihomo.exe` 用于语法校验
- `--dry-run`：仅预览不落盘
- `--no-reload`：仅改文件，不调用本地 REST API 重载
- `--relay 127.0.0.1:1054`：使用本地代理 DoH 中继作为 `dns.nameserver`（写入前探活，自动提取域名节点写脱敏单字符串 `nameserver-policy` 防死锁）
- `--no-cn-policy`：配合 `--relay` 使用时不为 `+.cn` 添加国内 `nameserver-policy`
- `--restore "<备份文件路径>"`：从 `.bak` 备份一键还原并重载

### 4. `toggle_nic_ipv6.py`
```powershell
python scripts\toggle_nic_ipv6.py --help
```
- `--status`：查看所有网卡 IPv6 状态（默认动作）
- `--disable`：关闭物理网卡 IPv6 并执行 `ipconfig /flushdns`
- `--enable`：恢复物理网卡 IPv6
- `--adapters "以太网,WLAN"`：手动指定目标网卡名称（逗号分隔）

### 5. `toggle_timezone.py`（区分电脑版与手机版）

**只改时区偏移，不改 UTC 系统时钟**（不影响两步验证 TOTP 验证码，但会影响系统显示时间、闹钟、日程与聊天本地时间戳；切换后需刷新/重启浏览器生效）。

**电脑版（Windows）**：
```powershell
python scripts\toggle_timezone.py --status
python scripts\toggle_timezone.py --set JP --dry-run   # 预览，不修改
python scripts\toggle_timezone.py --set JP             # 支持国家码(JP/SG/US/TW)、IANA(Asia/Tokyo)或 Windows ID
python scripts\toggle_timezone.py --restore            # 一键恢复原始时区（默认备份在 %LOCALAPPDATA%\net-guard-kit\timezone_backup.json）
```

**手机版（Android ADB，无需在手机安装 Termux/Python）**：
```powershell
python scripts\android_adb_check.py                      # 6 模块只读体检 + 调用 ip_purity.py 评分
python scripts\android_adb_check.py --skip-purity        # 快速体检（跳过 IP 纯净度查询）
python scripts\android_adb_check.py --open-checkmyip     # 体检后在手机浏览器打开 checkmyip.com
python scripts\toggle_timezone.py --adb --status         # 查看手机时区与备份
python scripts\toggle_timezone.py --adb --set JP --dry-run
python scripts\toggle_timezone.py --adb --set JP         # 写入前备份至 android_timezone_backup.json 并回读校验
python scripts\toggle_timezone.py --adb --restore        # 一键恢复原始时区设置
```

**手机版（iOS / Android 手动指南）**：
```powershell
python scripts\toggle_timezone.py --mobile             # 同时查看 iOS 与 Android
python scripts\toggle_timezone.py --mobile ios         # 仅 iOS：设置 → 通用 → 日期与时间 → 关闭/重开「自动设置」
python scripts\toggle_timezone.py --mobile android     # 仅 Android：手动路径 + 可选 USB ADB 命令
```

### 6. `toggle_browser_lang.py`（浏览器请求语言，区分电脑版与手机版）

只修改浏览器 `Accept-Languages`（不影响 Windows 中文界面与 Cookie）；**电脑版**在检测到浏览器运行时会保护性拒绝改写（防退出覆盖或丢标签页）：

```powershell
python scripts\toggle_browser_lang.py --status
python scripts\toggle_browser_lang.py --set JP --dry-run
python scripts\toggle_browser_lang.py --set JP       # 退出 Edge/Chrome 后运行
python scripts\toggle_browser_lang.py --restore      # 一键恢复原始语言列表
python scripts\toggle_browser_lang.py --mobile       # 手机版 iOS/Android 浏览器步骤
```

---

## 五、常见问题（FAQ）

1. **为什么之前开了 Clash TUN 模式，还是会暴露国内真实 IP？**
   因为 Clash TUN 默认只接管了 IPv4 流量；如果 Windows 物理网卡开启了 IPv6，支持 IPv6 的程序会直接顺着以太网的 `::/0` 默认路由绕过 Clash，把运营商公网 IPv6（如电信 `240e:`）直接发出去。关闭物理网卡 IPv6 即可彻底堵住。
2. **为什么之前查一个域名要卡整整 11 秒，还拿到假 IP？**
   因为 Clash TUN 虚拟网卡把自己设为 DNS（`198.18.0.2`），但如果配置文件里没配 `tun.dns-hijack` 或没启用 `dns.enable`，`198.18.0.2:53` 就会完全无响应；Windows 苦等 11 秒超时后回退去问运营商 DNS，从而拿到被污染的假 IP。启用 `dns-hijack` 与 `fake-ip` 后即可降至 1ms 左右。
3. **工具包是否安全？会泄露代理信息吗？**
   所有脚本仅在本地运行，不上传任何配置。`fix_clash_dns_tun.py` 仅在内存中读取本地 API `secret` 用于触发热重载，**绝不打印任何密钥、节点服务器地址、密码或订阅链接**。
4. **开了 TUN + 代理 DoH 中继后，国内网游或常用桌面程序卡顿/掉线怎么处理？**
   仅靠 `RULE-SET` 或单条 `DIRECT` 容易出现“分流直连、却走海外 DoH 解析出跨区慢 IP”或游戏对 `198.18.x.x` Fake-IP 敏感的问题。建议在 `# net-guard-google-end` 之后按三层配齐：① 用 `PROCESS-NAME,<App>.exe,DIRECT` 兜底裸 IP/UDP，并用显式 `DOMAIN-SUFFIX,<domain>,DIRECT` 声明国内服域名（注意与国际服域名隔离）；② 在 `dns.nameserver-policy` 中将对应国内 `.com`/`.net` 域名指向 `'223.5.5.5'`；③ 对真实 IP 敏感的游戏/语音域名加入 `dns.fake-ip-filter`（`fix_clash_dns_tun.py` 与 `startup_dns_guard.py` 会自动保留非敏感自定义条目，并拦截海外敏感域名），热重载后**重启目标游戏/程序**验收。若全量 `DIRECT` 且 DNS 正确后实时 UDP 游戏仍掉线，再做关 TUN 对照实验并排查加速器 WFP 驱动、动态端口耗尽（`Tcpip 4231/4266`）或第一跳网关抖动。

## 六、登录后自动恢复 TUN DNS

对于重启后 TUN DNS 再次超时、热重载后恢复的情况，可先完成上述体检和修复，再安装登录后守护：

```powershell
python scripts\startup_dns_guard.py --install
python scripts\startup_dns_guard.py --install-startup
python scripts\startup_dns_guard.py --status
python scripts\startup_dns_guard.py --uninstall
python scripts\startup_dns_guard.py --uninstall-startup
```

任务在用户登录后运行；若计划任务创建被拒绝，可使用 `--install-startup` 在当前用户启动文件夹创建无窗口 `Net Guard DNS Relay.lnk` 与 `Net Guard Clash DNS.lnk` 快捷方式（`--status` 会一并检查计划任务、快捷方式、`127.0.0.1:1054` 中继与 `198.18.0.2:53` 探活状态）。

登录守护会自动保活 `proxy_dns_relay.py`，在规则开头加载 `1.1.1.1/32`、`1.0.0.1/32`、`cloudflare-dns.com`、Claude/Anthropic 专属域名（按 `🤖 Claude` -> `🤖 OpenAI` -> `🚀 节点选择` 自动绑定，支持 `--claude-policy` 指定）、`DOMAIN-KEYWORD,google` 及 `scripts/google_domains.txt`（MetaCubeX meta-rules-dat 的 geosite/google 和 geosite/youtube 快照，更新于 2026-12-19，必须与脚本一起保存），将 `GEOIP,CN` 后置到所有域名规则之后并为 `IP-CIDR`/`IP-CIDR6` 补齐 `no-resolve`；故障修复时保留 `--relay 127.0.0.1:1054`。规则集仍可能遗漏域名，纯 IP 连接无法通过域名规则识别，不可声称覆盖所有 Google/AI 流量。

## 七、所有 CLI 的全面防护（代理防直连保险丝）

只开了 Clash TUN 模式却没配 `HTTP_PROXY` / `HTTPS_PROXY` 时，像 `agy` 这类 Go CLI 和后台托盘监控工具默认不认系统代理开关；代理软件一关、TUN 网卡撤出，它们就会顺着默认路由直连外网。用 `cli_proxy_guard.py` 把用户级代理环境变量锁定到本地回环端口（如 `http://127.0.0.1:7890`），代理一关就会秒报 `connection refused` 直接阻断，绝不偷偷直连！

```powershell
python scripts\cli_proxy_guard.py --status
python scripts\cli_proxy_guard.py --apply --port 7890 --dry-run
python scripts\cli_proxy_guard.py --apply --port 7890
python scripts\cli_proxy_guard.py --verify
python scripts\cli_proxy_guard.py --restore
python scripts\cli_proxy_guard.py --print-firewall-cmd
```

> 首次 `--apply` 会把原始环境变量（及可选 `--remove-path` 时的原始 `User PATH` 与注册表类型）持久化备份到 `%LOCALAPPDATA%\net-guard-kit\cli_proxy_guard_backup.json`，连续执行不会覆盖最早备份。改完记得新开终端或重启后台监控工具才会吃到新环境变量；关代理后 `git`、`curl`、`python`、`npm` 等认这两个变量的 CLI 也会一起报错罢工，需要内网直连时可补进 `NO_PROXY`。

运行离线单元测试：

```powershell
python -m unittest discover -s tests -v
```
