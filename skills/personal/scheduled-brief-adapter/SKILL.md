---
name: scheduled-brief-adapter
description: 给 Windows Freefall 私有后台会话安装、验证或禁用定时简报导航扩展。仅适用于已授权的应用和匹配的任务详情界面。
---

# 定时简报导航扩展

扩展只导航到指定任务的历史记录，不创建计划、不触发运行、不发送消息。应用、任务名和本地状态均由使用者另行配置。适用界面需提供 Scheduled、Past Runs 和可访问的按钮名称。示例为虚构数据。

## 安装

使用受信任的 Freefall Windows 0.2.0 安装，包含 freefall-windows-mcp 的持续连接补丁、随附 Python 与原始 MCP 启动脚本。需要 Python 3.11+、Git、Cargo 和可用的 Windows Rust 工具链。安装前读取脚本。只选用可信的本地安装目录和源代码。上游来源 https://github.com/walidboulanouar/freefall/tree/v0.2.0 ，许可证见 assets/FREEFALL-LICENSE。

把 assets/example.json 复制到仓库外的私有目录。填写 app（带扩展名的进程名）、window（窗口与文档标题）、title（唯一任务名）、prefix（1 至 24 个小写英文字母）和 zone（界面显示的 GMT 偏移）。不要在配置中保存口令、聊天内容或收件人。

在此目录运行以下 PowerShell 命令。变量分别指已有安装目录、原始启动脚本、已含持续连接补丁的源码目录、私有配置和随附的 Python 解释器。

~~~powershell
python -B scripts/install.py install --home $homeDir --launcher $launcherPath --source $sourceDir --settings $localConfig
& $embeddedPython -B scripts/test_adapter.py -v
~~~

安装器将 clients 复制到临时目录，应用通用多屏补丁并构建单独的客户端，不修改上游源码。已通过同一补丁和测试构建时，可用 --built-client 指向核验过的可执行文件代替 --source。输出为安装目录的 brief-adapter 和 brief-mcp.py，已有目标时停止。将当前 MCP 启动脚本路径改为新生成的 brief-mcp.py，保留解释器、其他参数和原脚本备份，重启该 MCP 会话。若原脚本使用 --home，继续传入同一安装目录。不要并行注册第二个定时任务。

## 验证和使用

选择目标应用并核对后台模式。观察返回的 <prefix>_navigation，只把当前返回的一条完整命令交给 freefall_act，每步重新观察。按页面选择 open、scheduled、brief 或带完整时间的 run 项。run 只打开已有历史。空列表不代表没有新运行。白屏时只能使用唯一匹配的导航项，必须完整读取结果并确认时间后才能交给独立的简报流程。遇拒绝、状态不明或用户接管立即停止，禁止切换通道重试。结束调用 freefall_disconnect_app。

扩展只在专用服务进程内追加导航字段，沿用原始分发与控件复核。只允许匹配的私有应用、后台模式、相同帧和表、未截断且唯一的按钮。兼容性取决于控件名称、语言和日期格式。应用响应控件时可能获取焦点。

## 禁用与回退

~~~powershell
python -B scripts/install.py disable --home $homeDir
python -B scripts/install.py enable --home $homeDir
~~~

每次切换后重启 MCP 会话。禁用后使用原客户端和服务端，验证观察结果没有扩展字段。要完全回退，恢复原启动脚本路径和参数，保留独立安装目录。不要把本机配置、运行结果、二进制或日志放入源代码仓库。
