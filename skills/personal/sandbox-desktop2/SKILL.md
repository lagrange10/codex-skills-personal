---
name: sandbox-desktop2
description: 在 Windows 10/11 专业版或企业版新电脑上部署隔离的“桌面 2”（Windows Sandbox + DeskDive Rust 原生 MCP + 极速 TCP 长连接桥接），让 Agent 在独立桌面内全权执行键鼠与网页操作而不抢占宿主机桌面 1 焦点。适用于新电脑搭建不抢焦点的 Computer Use 桌面 2、接入 Antigravity/Codex MCP 或排查 Sandbox 桥接延迟与启动报错。
metadata:
  os: windows
---

# Windows Sandbox Desktop 2（DeskDive TCP MCP）

> 已收编为统一入口 `easy-computer-use-setup`（省心电脑控制安装）的子方案 `subplans/sandbox-desktop2/`；需要一键选择并部署 `cua-driver` / `sandbox-desktop2` / `freefall-windows-mcp` 时，优先使用 `easy-computer-use-setup`。本目录保留作直达兼容入口。

这个 Skill 把一套已经实测跑通的“真·桌面 2”部署流程打包成单脚本工具，拿到一台全新的 Windows 专业版/企业版电脑就能复现。核心思路很直接：Windows 自带的 `Win+Tab` 虚拟桌面只是隐藏窗口，底层仍然共用同一个前台焦点和键鼠缓冲，无法阻止自动化操作抢焦点；把 `DeskDive`（不到 25 MiB 的 Rust 原生桌面控制 MCP）放进 **Windows Sandbox** 里，再通过 **TCP 长连接**接回宿主机 Agent，才能既放开自动化权限、又不碰宿主机桌面 1 的焦点。

## 先跑环境预检

执行任何下载或修改配置前，先在 Windows PowerShell 里检查宿主机条件（需要 Python 3.10+、Windows 10/11 专业版或企业版、`HypervisorPresent: True`、`WindowsSandbox.exe` 以及宿主机 `System32` 里的 `vcruntime140.dll`）：

```powershell
python <本Skill目录>\scripts\setup_desktop2.py check
```

如果报缺 `WindowsSandbox.exe` 或未开虚拟化，就提示用户在 BIOS/UEFI 开启虚拟化并在“启用或关闭 Windows 功能”里勾选 Windows Sandbox 后重启，脚本不会强行改系统功能。如果宿主机缺 `vcruntime140.dll`，先让用户安装 Microsoft Visual C++ 2015-2022 Redistributable (x64)，因为干净的 Sandbox 镜像不带这个运行时，安装器需要从宿主机 `System32` 拷贝一份放到 `bin\`（紧挨 `deskdive.exe`）随包带进沙盒。

## 新电脑一键部署流程

默认安装目录是 `E:\Apps\sandbox-desktop2`（没有 E 盘时退回到 `%USERPROFILE%\sandbox-desktop2`），也可以通过 `--home` 指定独立空目录。`install` 只从官方 GitHub Release（`lymvista/DeskDive`，固定默认 `v0.5.2`）拉取 `deskdive-x86_64-pc-windows-msvc.zip` 和 `SHA256SUMS`，核对 SHA-256 哈希一致后才解包；**不要从第三方仿冒域名 `deskdive.org` 下载，也不要盲跑未校验的远程安装脚本**。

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

注册到 Codex 或只看通用配置片段时，把 `--agent antigravity` 换成 `--agent codex` 或 `--agent print`。注册完成后**必须新开一轮 Agent 会话**，MCP 客户端才会真正加载 `desktop2_status`、`desktop2_launch`、`desktop_observe`、`desktop_act`、`overlay_annotate`、`session_status`、`session_resume` 和 `session_stop` 这 8 个工具。

### 可选参数与权限档位

- **默认全放开模式**：`desktop2.wsb` 默认启用 `Networking`（TCP 长连接必须开网）、`ClipboardRedirection`、`AudioInput`、`VideoInput`、`PrinterRedirection`，并给 DeskDive 传入 `--review-policy unattended`，避免沙盒里弹二次确认卡住自动化；同时因为隔离在独立 Sandbox 窗口内，宿主机桌面 1 不会被抢焦点。
- **挂载额外宿主机目录**：加 `--map "D:\work:C:\work:rw"` 或 `:ro`（可重复传入），把需要的目录按需挂进沙盒；未指定时只挂载 `bin\` 和 `ipc\` 两个专用目录，免得误碰宿主机私人浏览器配置或凭据。
- **更严格的安全档位**：加 `--read-only-bin` 把脚本目录设为只读，或加 `--review-policy standard` 保留 DeskDive 本地确认。注意 `--isolated` 会把 `Networking` 关掉，这会直接切断宿主机的 TCP 桥接；仅在用户确认不需要 TCP 直连时使用。

## 必避的 5 个实测踩坑

1. **共享目录轮询有固定 `20.0 s` 缓存延迟**：不要在宿主机和 Sandbox 之间靠轮询 `ipc\` 里的 JSON 文件传指令，实测连空 `ping` 都要 `20088 ms`。本 Skill 的 `tcp_bridge.ps1` 只把 `ipc\tcp_endpoint.json` 当启动期一次性握手信标，之后全部走带一次性随机 token 的 TCP 长连接（实测 `ping` `0.4–0.6 ms`，`1280×693` 抓屏 `58–137 ms`）。
2. **PowerShell 5.1 隐藏 UTF-8 BOM**：Win11 Sandbox 默认把 `[Console]::InputEncoding` 设成带 3 字节 BOM 的 UTF-8，首次访问 `Process.StandardInput` 时会往管道首行偷塞 `EF BB BF`，导致 DeskDive `initialize` 直接返回 JSON-RPC `Parse error (-32700)`。`assets/tcp_bridge.ps1` 已显式将输入输出编码切回 `UTF8Encoding($false)` 堵死这个坑，改写桥接脚本时不要删掉这三行。
3. **干净 Sandbox 镜像缺 `VCRUNTIME140.dll`**：不补 app-local DLL 时，`deskdive.exe` 在加载期直接静默退出（连 stderr 都写不进去）。`install` 会自动从宿主机 `System32` 复制 `vcruntime140.dll` 和 `vcruntime140_1.dll` 进 `bin\`。
4. **不要用普通子进程启动 `WindowsSandbox.exe`**：很多 Agent 的命令行工具会在命令结束时回收 Job Object 里的子进程树，而且 `-WindowStyle Minimized` 会让用户看不见画面。`start` 通过 WMI `Win32_Process.Create` 独立拉起可见窗口，命令退出后沙盒窗口依然稳稳留在屏幕上。
5. **精简镜像缺失项与 `DeskDive v0.5.2` 脾气**：Win11 26300 精简 Sandbox 镜像没有经典 `notepad.exe`、`mspaint.exe`，`calc.exe` 也会弹 `ms-calculator` 缺失提示，实测演示优先用 `cmd.exe` 或 `Microsoft Edge`；另外 `action.text`（Unicode 注入）在管理员 `cmd.exe` 和刚聚焦的 Edge 地址栏会返回 `preflight_unavailable`，改用真实按键 `action.key` 就能稳稳输入（`60–70 ms`/键），但中文输入法打开时字母会被拼成汉字，输网址或英文前先确认任务栏已切到 `英`。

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
