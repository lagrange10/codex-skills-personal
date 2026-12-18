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

1. `scripts/net_check.py`（纯只读全量体检）：
   - 模块 1：代理进程、Windows 系统代理、环境变量与本地代理端口连通性。
   - 模块 2：TUN 虚拟网卡状态与 Windows 内核真实路由决策（`Find-NetRoute`，兼容任意网段拆分）。
   - 模块 3：IPv4/IPv6 网卡 DNS 配置、TUN 虚拟网卡 DNS（如 `198.18.0.2:53`）UDP 探活、Fake-IP 命中与经代理 DoH 权威记录交叉污染检测。
   - 模块 4：三路径出口对比（默认系统栈/TUN、显式本地代理、纯 IPv6 直连泄露实测）+ Cloudflare 与 Google 自身 GeoIP 地区交叉验证。
   - 模块 5：并发测试 6 项核心服务（Google 204、Gemini Web、Google AI API、GitHub、OpenAI API、Claude Web）双路径连通性。
   - 模块 6：节点 IP 纯净度评估（整合多源网络属性、IANA RDAP 原生/广播判定、6 大有效 DNSBL 黑名单与 Google 搜索实时风控），支持 `--purity-only` 单测或 `--skip-purity` 跳过。
2. `scripts/ip_purity.py`（独立节点 IP 纯净度检测脚本，纯只读）：
   - 自动探测当前代理出口（或通过 `--ip <IPv4>` 指定任意公网 IP），并发查询 `ipinfo.io/widget/demo`、`proxycheck.io`、`ip-api.com`、`ip2location.io`、`rdap.org`（RIR 原生/跨区广播识别）、6 大 DNSBL 黑名单（经 Cloudflare DoH 防 Fake-IP 干扰）、PTR 反向解析与 Google 实时风控信号。
   - 输出 0~100 分制纯净度总评、等级（`A/B/C/D`）与逐条扣分明细，支持 `--direct`、`--proxy-port`、`--skip-google-risk`、`--json-out`。
3. `scripts/toggle_nic_ipv6.py`（物理网卡 IPv6 开关）：
   - 自动识别物理网卡（以太网 / WLAN），跳过 Clash / VMware / WSL 等虚拟网卡。
   - 支持 `--status`（查看）、`--disable`（关闭并刷新 DNS 缓存）、`--enable`（一键恢复）；非管理员时自动弹出标准 UAC 提权窗口。
4. `scripts/fix_clash_dns_tun.py`（Clash TUN DNS / Fake-IP / IPv6 修复）：
   - 自动发现 `%USERPROFILE%\.config\clash` 下当前激活的 Profile，仅替换 `ipv6` / `dns` / `tun` 区块，原封不动保留 `proxies` / `proxy-groups` / `rules`。
   - 写盘前先用核心 `-t` 校验语法、自动生成 `.bak` 备份、通过本地 REST API 无感热重载并自动恢复所有策略组原有节点选择，随后探活 `198.18.0.2:53`。
   - 支持 `--dry-run` 预览与 `--restore <bak>` 一键回滚。
5. `scripts/net_diff.py`（前后对比）：
   - 对比两次 `net_check.py --json-out` 导出的 JSON 报告，直观展示每项状态迁移（如 `WARN -> PASS`）与待整改项清零情况。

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

如果计划任务创建被拒绝，也可使用当前用户启动文件夹中的快捷方式运行 `pythonw.exe "<工具包>\scripts\startup_dns_guard.py" --run`。这种方式不由 `--status` 或 `--uninstall` 管理；卸载时删除自己创建的启动文件夹快捷方式。

登录守护还会在启动时检查并优先加载 `google-analytics.com`、`gstatic.com`、`doubleclick.net` 的节点选择规则；缺失时先校验并备份，随后验证新连接并关闭这些域名的直连旧连接。该检查只在登录时执行，订阅更新或中途切换配置后需要重新运行守护。当前实现依赖策略组 `🚀 节点选择` 和本地代理端口 7890，缺少时将报告失败，不保证其他域名的分流。
