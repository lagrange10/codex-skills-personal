---
name: easy-computer-use-setup
description: "省心电脑控制安装与日常使用说明书：在新 Windows 电脑上按需求一键选择并部署电脑控制方案，同时内置日常操作 Windows 桌面应用、浏览器或 Android 模拟器的分级路由说明书。顶层统一收编三个子 Skill 文件夹——cua-driver（宿主机后台 UIA + 按需智能升前台，推荐主力）、sandbox-desktop2（Windows Sandbox + DeskDive TCP 极速隔离桌面 2）与 freefall-windows-mcp（Freefall 窗口级后台替身），以及 guide（使用说明书）。"
metadata:
  os: windows
---

# 省心电脑控制安装（easy-computer-use-setup）

这是个人 Windows 电脑控制的**统一入口**：把日常操作规则说明书（`guide/`）和三套彼此独立的安装子方案（`subplans/`）收进同一个文件夹。核心原则很直接：**平时尽量不抢用户鼠标和前台焦点，真正需要时又能把权限和效率拉满。**

> **按需选装，不要写死全装**：三个子方案彼此**零依赖**，新电脑或其他用户完全可以只装其中 **1 个**、选装 **2 个**，或按需要装齐 **3 个**；甚至直接只拷贝单个 `subplans/<名称>/` 文件夹也能独立使用。Agent 执行安装时，如果用户没有点名具体子方案，先结合系统版本和现有工具简短说明各方案区别并让用户确认选哪几个，**禁止默认把三个子方案全部装一遍**。

## 日常使用说明书

操作任何 Windows 桌面应用、浏览器或 Android 模拟器之前，先读：

- [guide/SKILL.md](guide/SKILL.md)：原 `personal-computer-control-guide` 完整收编版，规定了应用原生 MCP 优先、浏览器 MCP 优先，再从**当前机器实际已安装且可用的子方案**里按分级路由执行（`cua-driver` / `sandbox-desktop2` / `freefall-windows-mcp` 互不强绑），并保留多标签应用先建空白页护栏与不可逆安全红线。
  - 观测选型子手册：[guide/observation/SKILL.md](guide/observation/SKILL.md)
  - 通道排障子手册：[guide/references/computer-use-unblocker/SKILL.md](guide/references/computer-use-unblocker/SKILL.md)

## 先看本机已装了哪些子方案

动手选装或开始操作桌面之前，先只读查一遍当前机器实际装了哪几个（只查不改）：

```powershell
python <本Skill目录>\scripts\check_installed.py
```

## 三个子方案（独立文件夹，按需任选）

| 子方案文件夹 | 定位 | 是否重装软件 / 保留登录态 | 焦点影响 | 安装与前置要求 |
| --- | --- | --- | --- | --- |
| **`subplans/cua-driver/`**（主力推荐） | 直接操控宿主机已打开、已登录的真实软件，平时后台 UIA/`PostMessageW`，碰到 `background_unavailable` 智能升到 `delivery_mode:"foreground"` | **零重装**，直接复用主机全部软件、文件与登录态 | 平时后台不抢焦点；仅遇到 XAML/Electron/画布等拒收后台消息的控件时按需切前台并尽量切回 | 免管理员安装官方 Rust 版（带 `SHA256SUMS` + Authenticode 签名）；推荐装到 E 盘省 C 盘空间 |
| **`subplans/sandbox-desktop2/`**（隔离桌面 2） | Windows Sandbox + DeskDive `v0.5.2` + 极速 TCP 长连接（实测 `ping` `0.4–0.6 ms`、抓屏 `58–137 ms`），放开完整真鼠键权限 | Sandbox 关窗即重置；绿色工具和 Edge profile 可挂持久化目录，安装版长期登录态需换 Hyper-V VM | **100% 物理级不抢桌面 1 焦点** | 需 Windows 10/11 专业版/企业版、开启虚拟化、`WindowsSandbox.exe` 和宿主机 `vcruntime140*.dll` |
| **`subplans/freefall-windows-mcp/`**（老方案备选） | Freefall `v0.2.0` 窗口级后台替身（带持续连接补丁），支持按可执行文件名切应用观察与操作 | **零重装**，直连主机窗口 | 窗口级后台模式为主，不接管全桌面 | 需要 Python 3.11+、Git、Rust/Cargo 和 Windows 构建工具链，且目前注册面向 Codex |

> 网页任务一律优先走浏览器控制（如 `edge-devtools` / `chrome-devtools` MCP），零抢焦点、最稳定，不要越级拿桌面控制硬点网页。

## 按需安装入口（只装你要的那一个）

以下方案 A / B / C **没有先后依赖**，想用哪个就只跑对应那一节；以后需要再补装其他子方案也互不影响。

### 方案 A：`cua-driver`（宿主机后台 + 按需智能升前台）

```powershell
# 预检本机磁盘、现有安装与 MCP 配置
python <本Skill目录>\scripts\setup_cua_driver.py check

# 下载官方 install.ps1、校验安装到 E:\Apps\cua-driver、关闭遥测并验证 doctor
python <本Skill目录>\scripts\setup_cua_driver.py install --home E:\Apps\cua-driver

# 无损备份后注册到 Antigravity MCP（启动参数：["mcp", "--allow-foreground"]；也可改 --agent codex 或 print）
python <本Skill目录>\scripts\setup_cua_driver.py register --home E:\Apps\cua-driver --agent antigravity

# 按需：开启开机无黑框高权限常驻（需要通过一次 UAC 确认）
python <本Skill目录>\scripts\setup_cua_driver.py autostart --home E:\Apps\cua-driver --enable

# 按需：检查当前 daemon 状态（不在跑时静默拉起）
python <本Skill目录>\scripts\setup_cua_driver.py serve --home E:\Apps\cua-driver
```

安装完成后查阅 [subplans/cua-driver/SKILL.md](subplans/cua-driver/SKILL.md)（默认 Packed MCP 暴露 `apps`、`computer`、`browser` 三个精简工具，也支持 `cua-driver call` 或 `--legacy-mcp` 调全套工具）。

### 方案 B：`sandbox-desktop2`（独立隔离桌面 2）

按 [subplans/sandbox-desktop2/SKILL.md](subplans/sandbox-desktop2/SKILL.md) 逐步执行（含 `20.0 s` 共享目录缓存改 TCP、`Console.InputEncoding` 隐藏 UTF-8 BOM、缺 `VCRUNTIME140.dll`、WMI 独立可见窗口防回收、`DeskDive v0.5.2` `action.text` vs `action.key` 脾气 5 个实测修复）：

```powershell
python <本Skill目录>\subplans\sandbox-desktop2\scripts\setup_desktop2.py check
python <本Skill目录>\subplans\sandbox-desktop2\scripts\setup_desktop2.py install --home E:\Apps\sandbox-desktop2
python <本Skill目录>\subplans\sandbox-desktop2\scripts\setup_desktop2.py register --home E:\Apps\sandbox-desktop2 --agent antigravity
python <本Skill目录>\subplans\sandbox-desktop2\scripts\setup_desktop2.py start --home E:\Apps\sandbox-desktop2
python <本Skill目录>\subplans\sandbox-desktop2\scripts\setup_desktop2.py verify --home E:\Apps\sandbox-desktop2
```

### 方案 C：`freefall-windows-mcp`（窗口级后台替身）

按 [subplans/freefall-windows-mcp/SKILL.md](subplans/freefall-windows-mcp/SKILL.md) 执行。新电脑没有预装 Rust/Cargo 时优先考虑方案 A 或 B，只有明确需要 Freefall 持续连接补丁时再启用此子方案。

## 生效与目录结构

- 不管选装哪一个 MCP，注册写入 `mcp_config.json` 后都要**新开一轮 Agent 会话**，新工具才会真正加载进来。
- `scripts/check_installed.py`：只读探测当前机器实际安装并注册了哪些子方案（纯 Python 标准库）。
- `scripts/setup_cua_driver.py`：`cua-driver` 跨电脑一键安装、关遥测、无损注册、静默拉起与开机自启脚本（纯 Python 标准库）。
- `guide/`：完整收编原 `personal-computer-control-guide`（含 `observation/` 与 `references/computer-use-unblocker/`）。
- `subplans/cua-driver/`：官方 `cua-driver v0.86.0` Skill 文档包（9 个 Markdown 文件）。
- `subplans/sandbox-desktop2/`：Windows Sandbox + DeskDive TCP 极速桌面 2 子方案（`SKILL.md`、`scripts/`、`assets/`）。
- `subplans/freefall-windows-mcp/`：原仓库 `freefall-windows-mcp` 子方案（`SKILL.md`、`scripts/`、`assets/`）。
