---
name: sandbox-desktop2
description: 在 Windows 10/11 专业版或企业版新电脑上部署隔离的“桌面 2”（Windows Sandbox + DeskDive Rust 原生 MCP + 极速 TCP 长连接桥接），让 Agent 在独立桌面内全权执行键鼠与网页操作而不抢占宿主机桌面 1 焦点。适用于新电脑搭建不抢焦点的 Computer Use 桌面 2、接入 Antigravity/Codex MCP 或排查 Sandbox 桥接延迟与启动报错。
metadata:
  os: windows
---

# Windows Sandbox Desktop 2（DeskDive TCP MCP）

> 已收编为统一入口 `easy-computer-use-setup`（省心电脑控制安装）的子方案 `subplans/sandbox-desktop2/`；需要一键选择并部署 `cua-driver` / `sandbox-desktop2` / `freefall-windows-mcp` 时，优先使用 `easy-computer-use-setup`。本目录保留作直达兼容入口。

这个 Skill 把一套已经实测跑通的“真·桌面 2”部署流程打包成了单脚本工具，换一台全新的 Windows 专业版/企业版电脑也能一键复现！先避开最坑的误解：**别被 Windows 自带的 `Win+Tab` 虚拟桌面唬住了！** 它只是把窗口分了组藏起来，底层照样共用同一个前台焦点和键鼠缓冲，根本拦不住自动化操作抢焦点！只有把 `DeskDive`（不到 25 MiB 的 Rust 原生桌面控制 MCP）关进 **Windows Sandbox** 里，再拉一条 **TCP 长连接**接回宿主机 Agent，才能既把自动化权限放满、又一点不碰宿主机桌面 1 的焦点！

## 先跑环境预检

执行任何下载或修改配置前，先在 Windows PowerShell 里检查宿主机条件（需要 Python 3.10+、Windows 10/11 专业版或企业版、`HypervisorPresent: True`、`WindowsSandbox.exe` 以及宿主机 `System32` 里的 `vcruntime140.dll`）：

```powershell
python <本Skill目录>\scripts\setup_desktop2.py check
```

如果报缺 `WindowsSandbox.exe` 或没开虚拟化，提示用户先去 BIOS/UEFI 打开虚拟化，再到“启用或关闭 Windows 功能”里勾选 Windows Sandbox 后重启；脚本绝不会强行改系统功能。如果宿主机缺 `vcruntime140.dll`，就先让用户补装 Microsoft Visual C++ 2015-2022 Redistributable (x64)——干净的 Sandbox 镜像压根不带这个运行时！安装器得从宿主机 `System32` 拷贝一份紧挨着 `deskdive.exe` 放进 `bin\`，才能稳稳随包带进沙盒。

## 新电脑一键部署流程

默认安装目录是 `E:\Apps\sandbox-desktop2`（没有 E 盘时退回到 `%USERPROFILE%\sandbox-desktop2`），也可以通过 `--home` 指定独立空目录。`install` 只从官方 GitHub Release（`lymvista/DeskDive`，固定默认 `v0.5.2`）拉取 `deskdive-x86_64-pc-windows-msvc.zip` 和 `SHA256SUMS`（官方校验清单），核对 SHA-256 哈希一字不差后才解包！**千万别去第三方仿冒域名 `deskdive.org` 下载，也别直接盲跑未校验的远程安装脚本！**

```powershell
# 1. 下载校验 DeskDive、随包补齐 VCRUNTIME140、缓存 MCP Schema 并生成 tcp_bridge.ps1 与 desktop2.wsb
python <本Skill目录>\scripts\setup_desktop2.py install --home E:\Apps\sandbox-desktop2

# 2. 注册 sandbox-desktop2 到 Antigravity MCP（会先备份原 mcp_config.json，同名已存在时不覆盖）
python <本Skill目录>\scripts\setup_desktop2.py register --home E:\Apps\sandbox-desktop2 --agent antigravity

# 3. 独立拉起可见的 Windows Sandbox 窗口并等待 TCP 桥接就绪（约 15 秒）
python <本Skill目录>\scripts\setup_desktop2.py start --home E:\Apps\sandbox-desktop2

# 4. 压测 TCP ping、desktop_observe 抓屏速度并对比宿主机桌面 1 前台窗口句柄
python <本Skill目录>\scripts\setup_desktop2.py verify --home E:\Apps\sandbox-desktop2
```

注册到 Codex 或只看通用配置片段时，把 `--agent antigravity` 换成 `--agent codex` 或 `--agent print`。注册完成后**一定要新开一轮 Agent 会话**，MCP 客户端才会真正加载 `desktop2_status`、`desktop2_launch`、`desktop_observe`、`desktop_act`、`overlay_annotate`、`session_status`、`session_resume` 和 `session_stop` 这 8 个工具！

### 可选参数与权限档位

- **默认全放开模式**：`desktop2.wsb` 默认启用 `Networking`（TCP 长连接必须开网）、`ClipboardRedirection`（剪贴板重定向）、`AudioInput`、`VideoInput`、`PrinterRedirection`，并给 DeskDive 传入 `--review-policy unattended`（无人值守免确认策略），免得沙盒里弹二次确认把自动化卡死；因为整个环境锁死在独立 Sandbox 窗口里，宿主机桌面 1 照旧稳如泰山！
- **按需挂载额外宿主机目录**：加 `--map "D:\work:C:\work:rw"` 或 `:ro`（可重复传入），把真正要用的目录挂进沙盒；没指定时只挂 `bin\` 和 `ipc\` 两个专用目录，绝不误碰宿主机私人浏览器配置或凭据。
- **想收紧安全档位**：加 `--read-only-bin` 把脚本目录锁成只读，或加 `--review-policy standard` 保留 DeskDive 本地确认。**注意！** `--isolated` 会把 `Networking` 直接关掉，宿主机的 TCP 桥接也会跟着断线，只有用户确认不需要 TCP 直连时才开它！

## 必避的 5 个实测踩坑

1. **别用共享目录轮询传指令，实测会卡死 `20.0 s`！** 跨环境靠轮询 `ipc\` 里的 JSON 文件传命令，连一条空 `ping` 都要 `20088 ms`！本 Skill 的 `tcp_bridge.ps1` 只拿 `ipc\tcp_endpoint.json` 当启动期一次性握手信标，之后全切到带随机 token 的 TCP 长连接——空 `ping` 瞬间飙到 `0.4–0.6 ms`，`1280×693` 抓屏也只要 `58–137 ms`！
2. **提防 PowerShell 5.1 偷塞 UTF-8 BOM！** Win11 Sandbox 默认把 `[Console]::InputEncoding` 设成带 3 字节 BOM 的 UTF-8，首次访问 `Process.StandardInput` 时会往管道首行悄悄垫 `EF BB BF`，DeskDive 的 `initialize` 一解析就直接炸 JSON-RPC `Parse error (-32700)`。`assets/tcp_bridge.ps1` 已经显式切回 `UTF8Encoding($false)`（无 BOM 编码）堵死这个坑，改写桥接脚本时那三行千万别删！
3. **干净 Sandbox 镜像压根没带 `VCRUNTIME140.dll`！** 不补 app-local DLL（紧挨可执行文件放置的随包动态库）时，`deskdive.exe` 在加载期直接静默退出，连 `stderr` 都来不及写一个字！`install` 会自动从宿主机 `System32` 复制 `vcruntime140.dll` 和 `vcruntime140_1.dll` 塞进 `bin\`。
4. **千万别用普通子进程拉起 `WindowsSandbox.exe`！** 很多 Agent 命令行会在命令结束时把 Job Object（作业对象进程组）里的子进程树一锅端，加 `-WindowStyle Minimized` 还会让用户干瞪眼看不见画面。`start` 改走 WMI `Win32_Process.Create`（Windows 系统级独立创建进程接口）直接拉起可见窗口，命令退出后沙盒窗口照样稳稳留在屏幕上！
5. **精简镜像少软件 + `DeskDive v0.5.2` 有脾气**：Win11 `26300` 精简 Sandbox 镜像连经典 `notepad.exe`、`mspaint.exe` 都没有，点 `calc.exe` 也会弹 `ms-calculator` 缺失提示，所以实测演示优先用 `cmd.exe` 或 `Microsoft Edge`！另外 `action.text`（整段 Unicode 注入）在管理员 `cmd.exe` 和刚聚焦的 Edge 地址栏会直接报 `preflight_unavailable`（预检未就绪），改用真实按键 `action.key`（模拟逐键按下）就能稳稳落字（`60–70 ms`/键）；**小提醒**：中文输入法开着时字母会被拼成汉字，输网址或英文前先盯一眼任务栏有没有切到 `英`！

## 持久化边界与收尾

Windows Sandbox 关窗就会清空内部状态，**留不住微信、网站等长期登录态**。如果用户需要一个能跨重启保存登录态的常驻“桌面 2”，建议改建 Hyper-V 持久化 Windows VM，把同样的 `bin\deskdive.exe`、`bin\tcp_bridge.ps1` 和宿主机 `sandbox_mcp_server.py` 复用进去即可。

结束沙盒会话时，用户可以直接点 `Windows Sandbox` 右上角关闭，或执行：

```powershell
python <本Skill目录>\scripts\setup_desktop2.py stop
```

## 文件组成

- `scripts/setup_desktop2.py`：跨电脑统一入口（`check` / `install` / `register` / `start` / `verify` / `stop`，纯 Python 标准库）。
- `assets/tcp_bridge.ps1`：沙盒侧桥接脚本（放行沙盒内防火墙、拉起 `deskdive mcp --headless`、处理无 BOM UTF-8 与 TCP token 鉴权）。
- `assets/host_tcp_client.py`：宿主机 TCP 长连接客户端，带图片落盘辅助函数 `save_images`。
- `assets/sandbox_mcp_server.py`：面向 Antigravity/Codex 的 stdio MCP 包装层，支持断线重连并透传 DeskDive 全部工具。
