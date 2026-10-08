---
name: computer-use-unblocker
description: Use proactively at the first sign of any Codex Computer Use issue, without waiting for the user to request this skill.
---

# Computer Use Unblocker

用于恢复 Codex 的 Windows Computer Use，不替代正常的 `computer-use` 技能。

## 触发条件

Computer Use 首次出现任何异常就调用本技能，无需用户提醒，包括：

- `Module not found: @oai/cua/tinyskyAlt`、`@oai/sky` 或类似 scoped package 错误。
- 路径出现 `%40oai`、`%40rollup`、`%24_StatsigGlobal` 等 URL 编码名称。
- `apps` 为空、`computer` surface 未启用，或原生 Windows 窗口无法枚举。

## 标准流程
1. 不先重复调用 CUA，也不凭空判断桌面不可用。
2. 先执行随本技能提供的 `scripts/ensure-computer-use.ps1 -DryRun`，确认目标。
3. 只补缺失的 Junction/HardLink，并确保 `CUA_REPL_ENABLED_SURFACES` 包含 `browser,computer`；不删除或覆盖已有路径。
4. 执行 `cua_repl.js_reset`，重新调用 `cua.getState()`；需要底层接口时按 `computer-use` 技能初始化。
5. `Trusted RPC service is not configured: sky` 时，读取当前 runtime `.mcp.json` 的 `NODE_REPL_TRUSTED_SERVICES`：缺少 `"sky":"@oai/sky/service"` 则保留已有服务并补充该映射，随后重建 CUA MCP 进程；只执行 `js_reset` 不会重新加载此配置。
6. Windows 上若 `cua.getState()` 已返回 native apps、但 `cua.getApp()` 或 `cua.listApps()` 报 `Native app bindings are unavailable for windows`，这不是 sky 服务故障：当前 CUA facade 的 app binding 仅实现 macOS。改按 `computer-use` Skill 直接 `import { sky } from "@oai/sky"`，再以 `sky.list_apps() → sky.get_window() → sky.get_window_state()` 验证；不重复调用 `cua.getApp()`。
7. 仍失败时记录最新错误、runtime 路径和脚本输出，停止重复探测；不要循环调用同一失败接口。
8. 每次调用都必须在修复尝试结束后完成并记录下面两项实测；不能因故障看起来只涉及其中一条通道而跳过另一项。无法执行时也要记为 `FAIL` 并写明阻断原因：
   - **Edge 浏览器控制**：确认目标应用是 Microsoft Edge；用 Edge 浏览器控制能力读取标签页状态，在新建标签页打开 `about:blank`，刷新状态并确认该标签属于 Edge 且页面为空白。不得用 Chrome、Chrome DevTools 或仅枚举/读取状态代替。
   - **Windows 原生桌面控制**：用 `sky.list_apps()` 或 `sky.list_windows()` 枚举窗口，选择一个明确不是 Edge 的原生应用窗口；读取窗口状态，调用 `sky.activate_window()` 激活它，再读取状态确认目标窗口处于活动状态且可见。
   每次调用结束时记录两项各自的 `PASS`/`FAIL`、目标应用/窗口标识、执行的动作、动作后观察到的状态，以及失败时的原始错误。只有两项都 `PASS` 才能报告恢复。

若 `sky` 返回 `Trusted RPC service is not configured: sky`，不要循环重试：`js_reset` 只重置 JavaScript kernel，不会让已运行的 CUA MCP 进程重新加载 env/config；重建 CUA MCP 会话后再初始化 `sky`。若返回 `Computer Use native pipe is unavailable`，检查 `SKY_CUA_NATIVE_PIPE_DIRECTORY` 指向的命名管道，并比较 Codex 宿主启动时间与配置修改时间；配置晚于宿主启动且管道不存在时，重启 Codex 宿主加载配置。不要直接启动 helper 或切换传输方式绕过管道问题。

## 永久修复：scoped package 的编码目录

当前 Windows runtime 的 scoped package 实际位于字面目录 `%40oai`，并通过兼容 Junction 映射到 `@oai`。因此标准 trusted-service 配置可以稳定使用包导出名 `@oai/sky/service`；不要把某台机器的绝对安装路径写进启动脚本。

如果 `@oai` Junction 缺失，先用本技能的 `ensure-computer-use.ps1` 只补缺失别名，再检查启动脚本和 `.mcp.json` 是否都把 `sky` 注册为 `@oai/sky/service`。若 `.mcp.json` 的 `NODE_REPL_TRUSTED_SERVICES` 仅有 browser 映射，应补为 `{"browser":"@oai/browser-desktop/service","sky":"@oai/sky/service"}`，不得覆盖其他已注册服务。修改启动配置后必须重新创建 CUA MCP 进程，不能只依赖 `js_reset`。

验证标准：

1. `nodeRepl.rpc("sky", {type: "setup"})` 成功返回 target 和 methods。
2. **Edge 实测**：确认 Microsoft Edge 身份（例如应用标识 `MSEdge`），通过 Edge 浏览器控制能力新建标签页并打开 `about:blank`；刷新后确认标签页归属 Edge 且页面为空白。只读枚举、状态读取、调用 Chrome 或使用 Chrome DevTools 均不通过此项。
3. **原生桌面实测**：`sky.list_apps()` 成功返回应用列表；选择明确属于 Edge 以外的一个原生窗口，读取状态、调用 `sky.activate_window()`，刷新后确认同一窗口处于活动状态且可见。只读枚举或状态读取不通过此项。
4. 两类控制动作都成功并经刷新确认后，才算 Computer Use 恢复。若 Edge 身份、URL 或浏览器策略无法确认，或系统要求本轮停止，禁止绕过策略、改用 Chrome 或宣称恢复；保留具体错误并报告 Edge 验收未通过。

不要再使用 native-pipe 临时桥接来掩盖 trusted-service 注册问题；失败时保留具体错误并回到 runtime 配置检查。

## 安全边界

- 只修复 Codex 用户插件缓存和 Computer Use runtime。整理本技能时，只允许移除已合并且经校验的用户技能重复副本；不得删除插件缓存或 runtime 文件。
- 不下载软件，不运行未知程序，不删除或覆盖任何插件缓存或 Computer Use runtime 文件。
- 修复完成后使用标准 `computer-use` API，遵循先观察、再操作、操作后刷新。
