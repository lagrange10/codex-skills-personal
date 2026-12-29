---
name: easy-computer-use-setup
description: "省心电脑控制安装与日常使用说明书：在新 Windows 电脑上按需求一键选择并部署电脑控制方案，同时内置日常操作 Windows 桌面应用、浏览器或 Android 模拟器的分级路由说明书。顶层统一收编三个子 Skill 文件夹——cua-driver（宿主机后台 UIA + 按需智能升前台，推荐主力）、sandbox-desktop2（Windows Sandbox + DeskDive TCP 极速隔离桌面 2）与 freefall-windows-mcp（Freefall 窗口级后台替身），以及 guide（使用说明书）。"
metadata:
  os: windows
---

# 省心电脑控制安装（easy-computer-use-setup）

这是个人 Windows 电脑控制的**唯一统一入口**！日常操作规则说明书（`guide/`）和三套互相独立的安装子方案（`subplans/`）全收在这一个文件夹里，顶层不再散落一堆同名系 Skill。核心思路很痛快：**平时尽量不抢用户鼠标和前台焦点，真正需要时又能把权限和效率拉满！**

> **按需选装，千万别写死全装！** 三个子方案彼此**零依赖**——新电脑或其他用户完全可以只装其中 **1 个**、选装 **2 个**，或者按需要装齐 **3 个**，甚至直接只拷贝单个 `subplans/<名称>/` 文件夹也能独立开跑！Agent 动手安装前，如果用户没点名具体子方案，先结合本机系统版本和已有工具简短说清区别让用户确认，**禁止默认把三个子方案一股脑全装一遍！**

## 日常使用说明书

操作任何 Windows 桌面应用、浏览器或 Android 模拟器之前，先看一眼：

- [guide/SKILL.md](guide/SKILL.md)：原 `personal-computer-control-guide` 的完整收编版。它钉死了应用原生 MCP（模型上下文协议）优先、浏览器 MCP 优先，再从**当前机器实际已安装且可用的子方案**里按分级路由执行（`cua-driver` / `sandbox-desktop2` / `freefall-windows-mcp` 互不强绑），并写死了多标签应用先建空白页护栏与不可逆安全红线！
  - 观测选型子手册：[guide/observation/SKILL.md](guide/observation/SKILL.md)
  - 通道排障子手册：[guide/references/computer-use-unblocker/SKILL.md](guide/references/computer-use-unblocker/SKILL.md)

## 动手前先查本机装了哪几个

选装或开始操控桌面之前，先跑一遍只读探测脚本，摸清当前机器实际装了啥、注册了啥（只查不改，零副作用！）：

```powershell
python <本Skill目录>\scripts\check_installed.py
```

## 三个子方案（各占一个独立文件夹，按需任选）

| 子方案文件夹 | 定位 | 是否重装软件 / 保留登录态 | 焦点影响 | 安装与前置要求 |
| --- | --- | --- | --- | --- |
| **`subplans/cua-driver/`**（主力推荐） | 直接操控宿主机已打开、已登录的真实软件，平时后台走 UIA（无障碍树）与 `PostMessageW`（窗口后台消息），遇到 `background_unavailable`（后台通道不可用）就智能升到 `delivery_mode:"foreground"`（前台投递模式） | **零重装**，直接复用主机全部软件、文件与登录态 | 平时后台不抢焦点；只有遇到 XAML/Electron/画布等拒收后台消息的控件时才按需切前台并尽量切回 | 免管理员安装官方 Rust 版（带 `SHA256SUMS` 与 Authenticode 签名校验）；推荐装到 E 盘省 C 盘空间 |
| **`subplans/sandbox-desktop2/`**（隔离桌面 2） | Windows Sandbox + `DeskDive v0.5.2` + 极速 TCP 长连接（实测空 `ping` `0.4–0.6 ms`、抓屏 `58–137 ms`），可以放开完整真实键鼠权限 | Sandbox 关窗即重置；绿色工具和 Edge profile 可挂持久化目录，安装版长期登录态需换 Hyper-V VM | **100% 物理级不抢桌面 1 焦点** | 需 Windows 10/11 专业版/企业版、开启虚拟化、`WindowsSandbox.exe` 和宿主机 `vcruntime140*.dll` |
| **`subplans/freefall-windows-mcp/`**（老方案备选） | Freefall `v0.2.0` 窗口级后台替身（带持续连接补丁），支持按可执行文件名切应用观察与操作 | **零重装**，直连主机窗口 | 窗口级后台模式为主，不接管全桌面 | 需要 Python 3.11+、Git、Rust/Cargo 和 Windows 构建工具链，且目前注册面向 Codex |

> **网页任务别越级硬点屏幕！** 凡是浏览器里的活，一律优先走浏览器控制（如 `edge-devtools` / `chrome-devtools` MCP），零抢焦点又最稳！

## 按需安装入口（只装你要的那一个）

下面方案 A / B / C **没有任何先后依赖**，想要哪个就只跑对应那一节；以后需要再补装另外的也完全互不打架！

### 方案 A：`cua-driver`（宿主机后台 + 按需智能升前台）

```powershell
# 预检本机磁盘、现有安装与 MCP 配置
python <本Skill目录>\scripts\setup_cua_driver.py check

# 下载官方 install.ps1、校验安装到 E:\Apps\cua-driver、关闭遥测并验证 doctor
python <本Skill目录>\scripts\setup_cua_driver.py install --home E:\Apps\cua-driver

# 无损备份后注册到 Antigravity MCP（启动参数：["mcp", "--allow-foreground"]；也可改 --agent codex 或 print）
python <本Skill目录>\scripts\setup_cua_driver.py register --home E:\Apps\cua-driver --agent antigravity

# 按需：开启开机无黑框高权限常驻（会弹一次 UAC 提权确认）
python <本Skill目录>\scripts\setup_cua_driver.py autostart --home E:\Apps\cua-driver --enable

# 按需：检查当前 daemon（后台守护进程）状态，不在跑时静默拉起
python <本Skill目录>\scripts\setup_cua_driver.py serve --home E:\Apps\cua-driver
```

装完直接看 [subplans/cua-driver/SKILL.md](subplans/cua-driver/SKILL.md)！默认 Packed MCP（打包精简模式）只暴露 `apps`、`computer`、`browser` 三个省上下文的工具；需要全套工具时走 `cua-driver call` 或加 `--legacy-mcp`（完整旧版工具面）就行。**避坑提醒**：Win11 新版记事本等多标签应用是单实例的，测试或新建内容前**先新建空白标签页**，千万别直接用 `set_value`（UIA 覆写文本值）盖掉用户原本打开的活动标签！

### 方案 B：`sandbox-desktop2`（独立隔离桌面 2）

想让 Agent 彻底放开完整真实鼠标键盘、又不想桌面 1 抖一下，直接按 [subplans/sandbox-desktop2/SKILL.md](subplans/sandbox-desktop2/SKILL.md) 执行！里面已经把我们实测抓出的 5 个大坑（`20.0 s` 共享目录缓存改 TCP、`Console.InputEncoding` 偷塞 UTF-8 BOM、沙盒缺 `VCRUNTIME140.dll`、WMI 独立可见窗口防回收、`DeskDive v0.5.2` `action.text` vs `action.key` 脾气）全固化成默认逻辑了：

```powershell
python <本Skill目录>\subplans\sandbox-desktop2\scripts\setup_desktop2.py check
python <本Skill目录>\subplans\sandbox-desktop2\scripts\setup_desktop2.py install --home E:\Apps\sandbox-desktop2
python <本Skill目录>\subplans\sandbox-desktop2\scripts\setup_desktop2.py register --home E:\Apps\sandbox-desktop2 --agent antigravity
python <本Skill目录>\subplans\sandbox-desktop2\scripts\setup_desktop2.py start --home E:\Apps\sandbox-desktop2
python <本Skill目录>\subplans\sandbox-desktop2\scripts\setup_desktop2.py verify --home E:\Apps\sandbox-desktop2
```

### 方案 C：`freefall-windows-mcp`（窗口级后台替身）

按 [subplans/freefall-windows-mcp/SKILL.md](subplans/freefall-windows-mcp/SKILL.md) 执行。如果新电脑没预装 Rust/Cargo，优先选方案 A 或 B 这种现成二进制，省得折腾编译链！只有明确需要 Freefall 持续连接补丁时再开这一套。

## 生效与目录结构

- **别忘了重开一轮会话！** 不管选装哪一个 MCP，往 `mcp_config.json` 写完配置后都要**新开一轮 Agent 会话**，新工具才会真正加载进来！
- `scripts/check_installed.py`：只读探测当前机器实际安装并注册了哪些子方案（纯 Python 标准库）。
- `scripts/setup_cua_driver.py`：`cua-driver` 跨电脑一键安装、关遥测、无损注册、静默拉起与开机自启脚本（纯 Python 标准库）。
- `guide/`：完整收编原 `personal-computer-control-guide`（含 `observation/` 观测选型与 `references/computer-use-unblocker/` 排障手册）。
- `subplans/cua-driver/`：官方 `cua-driver v0.86.0` Skill 文档包（9 个 Markdown 文件）。
- `subplans/sandbox-desktop2/`：Windows Sandbox + DeskDive TCP 极速桌面 2 子方案（`SKILL.md`、`scripts/`、`assets/`）。
- `subplans/freefall-windows-mcp/`：原仓库 `freefall-windows-mcp` 子方案（`SKILL.md`、`scripts/`、`assets/`，含收编的 `extensions/scheduled-brief-adapter/` 定时简报导航扩展）。
