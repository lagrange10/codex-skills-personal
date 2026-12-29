---
name: scheduled-brief-adapter
description: 给 Windows Freefall 私有后台会话安装、验证或禁用定时简报导航及窗口准备扩展。仅适用于已授权的应用和匹配的任务详情界面。
---

# 定时简报导航扩展

扩展只导航到指定任务的历史记录，不创建计划、不触发运行、不发送消息。应用、任务名和本地状态均由使用者另行配置。适用界面需提供 Scheduled、Past Runs 和可访问的按钮名称。示例为虚构数据。

## 安装

使用受信任的 Freefall Windows 0.2.0 安装，包含同上级目录的 `freefall-windows-mcp`（即 `easy-computer-use-setup/subplans/freefall-windows-mcp/`）持续连接补丁、随附 Python 与原始 MCP 启动脚本。需要带有 pywin32 的 Windows Python 3.11+、Git、Cargo 和可用的 Windows Rust 工具链。安装前读取脚本。只选用可信的本地安装目录和源代码。上游来源 https://github.com/walidboulanouar/freefall/tree/v0.2.0 ，许可证见 assets/FREEFALL-LICENSE。

把 assets/example.json 复制到仓库外的私有目录。填写 app（带扩展名的进程名）、window（窗口与文档标题）、title（唯一任务名）、prefix（1 至 24 个小写英文字母）和 zone（界面显示的 GMT 偏移）。不要在配置中保存口令、聊天内容或收件人。

在此目录运行以下 PowerShell 命令。变量分别指已有安装目录、原始启动脚本、已含持续连接补丁的源码目录、私有配置和随附的 Python 解释器。

~~~powershell
python -B scripts/install.py install --home $homeDir --launcher $launcherPath --source $sourceDir --settings $localConfig
& $embeddedPython -B scripts/test_adapter.py -v
& $embeddedPython -B scripts/test_window_readiness.py -v
~~~

安装器将 clients 复制到临时目录，应用通用多屏补丁并构建单独的客户端，不修改上游源码。已通过同一补丁和测试构建时，可用 --built-client 指向核验过的可执行文件代替 --source。输出为安装目录的 brief-adapter 和 brief-mcp.py，已有目标时停止。将当前 MCP 启动脚本路径改为新生成的 brief-mcp.py，保留解释器、其他参数和原脚本备份，重启该 MCP 会话。若原脚本使用 --home，继续传入同一安装目录。不要并行注册第二个定时任务。

## 验证和使用

选择目标应用并核对后台模式。观察返回的 <prefix>_navigation，只把当前返回的一条完整命令交给 freefall_act，每步重新观察。按页面选择 open、scheduled、brief 或带完整时间的 run 项。run 只打开已有历史。空列表不代表没有新运行。白屏时只能使用唯一匹配的导航项，必须完整读取结果并确认时间后才能交给独立的简报流程。遇拒绝、状态不明或用户接管立即停止，禁止切换通道重试。结束调用 freefall_disconnect_app。

扩展只在专用服务进程内追加导航字段，沿用原始分发与控件复核。只允许匹配的私有应用、后台模式、相同帧和表、未截断且唯一的按钮。兼容性取决于控件名称、语言和日期格式。应用响应控件时可能获取焦点。

## 可选窗口准备

在私有配置中将 `window_readiness.enabled` 设为 `true`，用 `executable` 指定程序的完整路径，`window` 指定首选窗口的精确标题。`entry_window` 可指定同一应用的精确入口标题。选择应用时核验交互会话、唯一窗口、完整路径、PID 和进程创建时间。首选窗口已可见时保持焦点，最小化时还原一次并重新核验。首选窗口缺失且有唯一入口时准备入口，重新私有观察后依据当帧控件执行原有导航。入口被遮挡时，可尝试非置顶重排并核验桌面命中。只有 `move_entry_to_primary` 已启用、普通重排仍无法露出入口且其尺寸适合主屏工作区时才移到主屏。断开不会自动移回入口窗口。

`compact_preferred` 为可选尺寸上限。启用后以 `width_dip` 与 `height_dip` 指定首选窗口外框尺寸。按目标窗口 DPI 折算，遵循应用最小跟踪尺寸，只缩小首选窗口，保持位置、层级和焦点。已紧凑或最大化时保持现状。尺寸准备遭到 Windows 拒绝时，只有重新确认窗口身份、会话及可见性后才按实际尺寸读取。如果本次选择仅准备了入口，确认首选窗口打开后重新选择应用一次以应用尺寸设置，观察新帧再继续。

对已核验的 Squirrel 安装，可将 `registered_install.enabled` 设为 `true`，填写精确安装根 `root`、当前用户的 `install_record` 及签名证书的 `signer_sha256`。扩展从该记录解析唯一版本路径，在 Windows 上核验 Authenticode 签名和证书，随后仍按完整路径匹配窗口所属进程。注册版本或文件在本次就绪期间变化时停止，签名证书轮换或更换安装根后需重新核验。

`start_if_exited` 默认关闭。启用前按可信安装记录、已安装入口与安装包核验 `launcher`，固定其 `launcher_sha256`。使用固定路径模式时也须配置 `install_record` 和 `executable_sha256`；使用已签名的注册版本模式时复用前述安装记录和签名验证。只有同一交互会话可用、应用确实未运行且入口通过核验时才请求启动一次，并等待已核验的窗口出现。应用已运行但无合格窗口时报告 `entry_window_missing`，会话不可用时报告 `session_unavailable`。示例中的路径及哈希均是虚构占位，所有窗口准备选项默认关闭。

更改任何本机设置后，结束现有连接并启动新的 MCP 会话。一个运行中的 MCP 进程会保留启动时读取的设置。

## 逐帧读取

每次操作后等待新私有帧，核对预期页面是否出现，再从当前控件表取下一条指令。折叠导航栏时，先从新帧确认展开控件，再观察 Scheduled。若 Freefall 在分发前明确返回 `stale or invalid navigation request`，可重新观察一次。只有新帧仍显示同一明确目标和唯一控件时才使用新返回的指令。收到输入保护拒绝、目标不明或再次过期时停止。

Windows 上的滚动命令是 `scroll X Y DX DY`，`DX` 与 `DY` 是带符号的滚轮刻度。每次使用 1 至 3 格，纵向 `DY` 为负向下、为正向上。横向 `DX` 为负向右、为正向左。根据新帧确定滚动区域，每步确认内容已移动且与上帧有重叠。阅读到已完成历史的正文末尾及覆盖说明。

## 禁用与回退

~~~powershell
python -B scripts/install.py disable --home $homeDir
python -B scripts/install.py enable --home $homeDir
~~~

每次切换后重启 MCP 会话。禁用后使用原客户端和服务端，验证观察结果没有扩展字段。要完全回退，恢复原启动脚本路径和参数，保留独立安装目录。不要把本机配置、运行结果、二进制或日志放入源代码仓库。
