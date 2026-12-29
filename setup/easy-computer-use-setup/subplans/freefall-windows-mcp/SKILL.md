---
name: freefall-windows-mcp
description: 安装、接入和使用 Freefall 的 Windows 后台电脑操作 MCP，让 Codex 选择正在运行的应用并通过 Freefall 看画面、执行操作；适用于 Freefall Windows 预览版，不管理其他电脑操作工具。
metadata:
  os: windows
---

# Freefall Windows MCP

此 Skill 将 Freefall v0.2.0 的 Windows 客户端接入 Codex。Codex 负责理解任务，Freefall MCP 在指定应用中读取画面并执行操作；直接使用 `freefall_act` 不需要额外模型 API。`freefall_run_task` 则由 Freefall 自己调用模型，需要另行配置可用的模型服务。

## 已安装时使用

1. 在目标 Windows 应用运行后，调用 `freefall_select_app`，传入可执行文件名，例如 `notepad.exe`；选择其他应用时再次调用即可切换。
2. 调用 `freefall_observe` 读取画面，通过 `freefall_act` 执行指令；必要时使用 `freefall_connection_status` 检查当前目标。先选择目标再读取，避免无会话时退回到全屏画面。
3. 不再需要时调用 `freefall_disconnect_app`。连续按两次 Esc 可停止客户端；如果管理员权限窗口正在前台，普通权限客户端可能接收不到 Esc，先切回普通窗口或结束客户端。

后台模式限定在所选应用的窗口，使用 Windows UI Automation 或窗口消息；部分程序、快捷键和管理员权限窗口可能不支持。此版本不支持无界的全桌面 Drive 模式，也不提供 Windows 语音界面。需要确认的操作由无界面客户端拒绝，不要绕过 Freefall 的检查。屏幕画面会进入当前 Codex 会话，具体服务的数据处理以所使用的 Codex 配置为准。

## 已验证的 Windows 后台模式限制

- **多屏捕获**：未命中 `brief-adapter` 专用 `app` 时，默认 `freefall-windows.exe` 只捕获主屏；目标窗口位于副屏（如 `X >= 1920`）会报 `no screen frame`，窗口最小化/藏托盘会报 `no visible window`。
- **窗口置前授权**：执行用户授权的 Freefall 任务时，目标窗口被遮挡、最小化或位于后台，允许按需恢复并置于前台，无需逐次确认或汇报。
- **遮挡拦截**：`background` 模式通过 `WindowFromPoint` 校验目标是否被其他窗口遮挡；遮挡时点击会返回 `off_target_window`，须先置前或避开遮挡（不要盲改坐标）。
- **Qt / 微信 4.x（`Weixin.exe` / `Qt51514QWindowIcon`）**：移至主屏且置前后可正常截图，但实测会忽略 `PostMessageW` 合成点击（工具返回 `ok` 而界面不切换），且 UIA 树无 `ListItem`。遇此现象应立即停止连点或盲发快捷键，向用户说明后决定是否改用前台操作或手动处理。

## 当前会话尚未加载 MCP

已注册 Freefall 而当前会话没有对应工具时，可运行 `python -u <本Skill目录>\scripts\mcp_session.py`；脚本从 `codex mcp get freefall --json` 读取现有配置并保持同一连接。通过标准输入每行发送一个 JSON 对象，通过标准输出读取结果；无需为不同应用重新编写客户端。例如：

```json
{"tool":"freefall_select_app","args":{"app":"notepad.exe"}}
{"tool":"freefall_observe"}
{"tool":"freefall_act","args":{"lines":["click 100 100"]}}
{"tool":"freefall_disconnect_app"}
{"quit":true}
```

`{"list":true}` 可列出工具。截图返回临时文件路径，按需读取；临时图片不会自动删除。此方式仍使用同一 Freefall MCP 的模式、权限和安全检查。优先使用当前会话已加载的 Freefall 工具。

## 安装和注册

在 Windows PowerShell 中执行，不要在 WSL 中安装 Windows 客户端。需要 Python 3.11+、Git、Rust/Cargo 和 Windows Rust 构建工具链；工具须能在当前终端中找到。推荐将运行文件放到单独的 E 盘空目录；目录非空时安装器会停止，避免覆盖原有文件。

```powershell
python <本Skill目录>\scripts\install.py install --home E:\Apps\freefall-skill
python <本Skill目录>\scripts\install.py register --home E:\Apps\freefall-skill
```

第一步下载并校验上游 MSI 的 SHA-256，以用户权限解包，检出固定的上游提交、应用本 Skill 的补丁并编译客户端；第二步将 MCP 注册到本机 Codex。已存在名为 `freefall` 的注册项时，安装器不会覆盖它。注册后新建 Codex 会话，再确认出现 `freefall_select_app` 等工具。安装失败时保留目录供排查，不自动删除或覆盖。

## 边界与来源

- 只在用户授权的应用和任务范围内操作；遵循当前环境的应用操作、确认和删除规则。
- 如果目标程序有可用且适合任务的专用 MCP，按当前环境的操作路由优先使用该 MCP。
- 上游：[Freefall v0.2.0](https://github.com/walidboulanouar/freefall/tree/v0.2.0)，固定提交 `e92774592e0f7502c630040acdf3fe2df6da1872`。上游 MIT 许可证见 [FREEFALL-LICENSE](assets/FREEFALL-LICENSE)。本 Skill 的补丁增加持续连接模式，并保留目标应用限定、停止机制和确认策略。
- 可选扩展：[定时简报导航与窗口准备扩展（scheduled-brief-adapter）](extensions/scheduled-brief-adapter/SKILL.md)，用于给受信任的 Freefall 私有后台会话挂载任务历史导航及窗口准备扩展（已自顶层收编至此）。
