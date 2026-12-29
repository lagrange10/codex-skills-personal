---
name: sandbox-desktop2
description: 在 Windows 10/11 专业版或企业版新电脑上部署隔离的“桌面 2”（Windows Sandbox + DeskDive Rust 原生 MCP + 极速 TCP 长连接桥接），让 Agent 在独立桌面内全权执行键鼠与网页操作而不抢占宿主机桌面 1 焦点。适用于新电脑搭建不抢焦点的 Computer Use 桌面 2、接入 Antigravity/Codex MCP 或排查 Sandbox 桥接延迟与启动报错。
metadata:
  os: windows
---

# Windows Sandbox Desktop 2（DeskDive TCP MCP）

这个子方案把一套实测跑通的“真·桌面 2”打包成单脚本工具，换台新的 Windows 专业版/企业版电脑也能一把复现！**别指望 Windows 自带的 `Win+Tab` 虚拟桌面隔开焦点**——它只是把窗口藏起来分组切换，底层还共用同一套 `WinSta0\Default` 输入桌面和键鼠缓冲，AI 一发按键照样抢焦点！把 `DeskDive`（不到 25 MiB 的 Rust 原生桌面控制 MCP）关进 **Windows Sandbox** 里，再拉一条 **TCP 长连接**接回宿主机 Agent，才能既放开完整自动化权限、又稳保桌面 1 纹丝不动！

## 先跑环境预检

下载或改任何配置之前，先在 Windows PowerShell 里检查宿主机底子（需要 Python 3.10+、Windows 10/11 专业版或企业版、`HypervisorPresent: True`（硬件虚拟化已开）、`WindowsSandbox.exe` 以及宿主机 `System32` 里的 `vcruntime140.dll`）：

```powershell
python <本Skill目录>\scripts\setup_desktop2.py check
```

要是报缺 `WindowsSandbox.exe` 或没开虚拟化，直接让用户进 BIOS/UEFI 开虚拟化，再去“启用或关闭 Windows 功能”里勾上 Windows Sandbox 后重启——脚本不会硬改系统功能。如果宿主机缺 `vcruntime140.dll`，先装一份 Microsoft Visual C++ 2015-2022 Redistributable (x64)，因为干净的 Sandbox 镜像不带它，安装器必须从宿主机 `System32` 拷一份放进 `bin\` 随包带进沙盒！

## 新电脑一键部署流程

默认安装目录是 `E:\Apps\sandbox-desktop2`（没有 E 盘时自动退回 `%USERPROFILE%\sandbox-desktop2`），也可以传 `--home` 指定独立空目录。`install` 只认官方 GitHub Release（`lymvista/DeskDive`，默认 `v0.5.2`），拉下 `deskdive-x86_64-pc-windows-msvc.zip` 和 `SHA256SUMS`（官方哈希清单）核对一致才解包！**千万别去第三方仿冒域名 `deskdive.org` 下载，也别盲跑没校验过的远程安装脚本！**

```powershell
# 1. 下载校验 DeskDive、随包补齐 VCRUNTIME140、缓存 MCP Schema 并生成 tcp_bridge.ps1 与 desktop2.wsb
python <本Skill目录>\scripts\setup_desktop2.py install --home E:\Apps\sandbox-desktop2

# 2. 注册 sandbox-desktop2 到 Antigravity MCP（先备份原 mcp_config.json，同名已存在时自动跳过）
python <本Skill目录>\scripts\setup_desktop2.py register --home E:\Apps\sandbox-desktop2 --agent antigravity

# 3. 通过 WMI 独立拉起可见的 Windows Sandbox 窗口并等待 TCP 桥接就绪（约 15 秒）
python <本Skill目录>\scripts\setup_desktop2.py start --home E:\Apps\sandbox-desktop2

# 4. 压测 TCP ping、desktop_observe 抓屏速度，顺便比对宿主机桌面 1 前台窗口句柄
python <本Skill目录>\scripts\setup_desktop2.py verify --home E:\Apps\sandbox-desktop2
```

要接进 Codex 或只想打印通用配置片段，把 `--agent antigravity` 换成 `--agent codex` 或 `--agent print` 就行。注册完**记得新开一轮 Agent 会话**，客户端才会真正加载 `desktop2_status`、`desktop2_launch`、`desktop_observe`、`desktop_act`、`overlay_annotate`、`session_status`、`session_resume` 和 `session_stop` 这 8 个工具！

### 可选参数与权限档位

- **默认全放开模式**：`desktop2.wsb` 默认全开 `Networking`（TCP 长连接必须开网！）、`ClipboardRedirection`（剪贴板互通）、`AudioInput`、`VideoInput` 与 `PrinterRedirection`，并给 DeskDive 传 `--review-policy unattended`（无人值守免确认），省得在沙盒里弹确认框卡住自动化；因为整套跑在独立 Sandbox 里，宿主机桌面 1 照样稳如泰山！
- **按需挂宿主机目录**：加 `--map "D:\work:C:\work:rw"` 或 `:ro`（可重复传多个），把需要操作的目录精准挂进沙盒；不传时只挂 `bin\` 和 `ipc\` 两个专用目录，免得误碰宿主机私人浏览器配置或凭据。
- **想收紧权限也很简单**：加 `--read-only-bin` 把脚本目录设成只读，或加 `--review-policy standard` 保留 DeskDive 本地确认。注意 `--isolated` 会关掉 `Networking`，这会直接切断宿主机到沙盒的 TCP 桥接——只在确认不需要 TCP 直连时才开它！

## 必避的 5 个实测大坑！

1. **别用共享目录轮询传指令，实测会卡死整整 `20.0 s`！** 在宿主机和 Sandbox 之间靠轮询 `ipc\` 小文件传命令，连一条空 `ping` 都要 `20088 ms`，全卡在 Sandbox 共享目录的缓存刷新周期上！本子方案的 `tcp_bridge.ps1` 只在启动时拿 `ipc\tcp_endpoint.json`（握手信标文件）碰一次头，后面全切到带随机 `token`（鉴权令牌）的 TCP 长连接，空 `ping` 直接飙到 `0.4–0.6 ms`，`1280×693` 抓屏只要 `58–137 ms`！
2. **提防 PowerShell 偷塞 UTF-8 BOM！** Win11 Sandbox 默认把 `[Console]::InputEncoding` 设成带 3 字节 `EF BB BF`（UTF-8 BOM）的编码，首次碰 `Process.StandardInput` 时会悄悄把 BOM 垫在 JSON 首行前面，让 DeskDive 的 `initialize`（初始化握手）直接炸 `Parse error (-32700)`！`assets/tcp_bridge.ps1` 顶上显式切回 `UTF8Encoding($false)`（无 BOM 编码）的那三行千万别删！
3. **干净 Sandbox 镜像缺 `VCRUNTIME140.dll`，不补直接静默秒退！** 少了这个运行库，`deskdive.exe` 在加载期就会退出（连 `stderr` 都来不及写进去！）。`install` 会自动从宿主机 `System32` 拷一份 `vcruntime140.dll` 和 `vcruntime140_1.dll` 进 `bin\`，省得在新电脑再踩一回！
4. **别用普通子进程拉起 `WindowsSandbox.exe`！** 很多 Agent 的命令行工具会在命令结束时回收 Job Object（作业对象）里的子进程树，加上 `-WindowStyle Minimized` 还会让人根本看不见沙盒画面！`start` 改成走 WMI `Win32_Process.Create` 独立拉起可见窗口，命令退完沙盒窗口照样稳稳留在屏幕上！
5. **留意精简镜像缺失项与 `DeskDive v0.5.2` 的脾气！** Win11 `26300` 精简 Sandbox 镜像没带经典 `notepad.exe`、`mspaint.exe`，`calc.exe` 也会弹 `ms-calculator` 缺失提示，实测演示优先开 `cmd.exe` 或 `Microsoft Edge`；另外 `action.text`（整段 Unicode 注入）在管理员 `cmd.exe` 和刚聚焦的 Edge 地址栏会返 `preflight_unavailable`（预检未就绪），改走 `action.key`（模拟真实按键，`60–70 ms`/键）就能稳稳落字！唯一要留神的是中文输入法开着会把英文字母拼成汉字，输网址或英文前先确认任务栏已切回 `英`！

## 持久化边界与收尾

Windows Sandbox 关窗就会清空内部状态，**留不住微信、网站等长期登录态！** 如果用户需要一台重启后软件和登录态全都在的常驻“桌面 2”，直接升级成 Hyper-V 持久化 Windows VM，把同样的 `bin\deskdive.exe`、`bin\tcp_bridge.ps1` 和宿主机 `sandbox_mcp_server.py` 搬进去就能无缝接着跑！

用完想关沙盒，直接点 `Windows Sandbox` 右上角叉掉，或者执行：

```powershell
python <本Skill目录>\scripts\setup_desktop2.py stop
```

## 文件组成

- `scripts/setup_desktop2.py`：跨电脑统一入口（`check` / `install` / `register` / `start` / `verify` / `stop`，纯 Python 标准库）。
- `assets/tcp_bridge.ps1`：沙盒侧桥接脚本（放行沙盒内防火墙、拉起 `deskdive mcp --headless`、强制无 BOM UTF-8 与 TCP `token` 鉴权）。
- `assets/host_tcp_client.py`：宿主机 TCP 长连接客户端，自带截图落盘函数 `save_images`。
- `assets/sandbox_mcp_server.py`：面向 Antigravity/Codex 的 stdio MCP 包装层，断线自动重连并透传 DeskDive 全部工具。
