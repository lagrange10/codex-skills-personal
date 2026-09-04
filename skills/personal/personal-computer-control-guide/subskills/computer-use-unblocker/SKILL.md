---
name: computer-use-unblocker
description: Use when Codex Computer Use cannot initialize because of runtime package paths, missing dependencies, empty app discovery, or a disabled computer surface.
---

# Computer Use Unblocker

用于恢复 Codex 的 Windows Computer Use，不替代正常的 `computer-use` 技能。

## 触发条件

- `Module not found: @oai/cua/tinyskyAlt`、`@oai/sky` 或类似 scoped package 错误。
- 路径出现 `%40oai`、`%40rollup`、`%24_StatsigGlobal` 等 URL 编码名称。
- `apps` 为空、`computer` surface 未启用、原生 Windows 窗口无法枚举。

## 标准流程

1. 不先重复调用 CUA，也不凭空判断桌面不可用。
2. 先执行随本技能提供的 `scripts/ensure-computer-use.ps1 -DryRun`，确认目标。
3. 只补缺失的 Junction/HardLink，并确保 `CUA_REPL_ENABLED_SURFACES` 包含 `browser,computer`；不删除或覆盖已有路径。
4. 若 DryRun 显示缺失项，再执行脚本实际修复；记录 runtime 配置路径、Node modules 路径和变更数量。
5. 执行 `cua_repl.js_reset`，重新调用 `cua.getState()`；需要底层接口时按 `computer-use` 技能初始化。
6. 注意：`js_reset` 只重置 JavaScript kernel，不保证已运行的 `cua_repl` MCP 进程重新加载 env/config。若 `sky` 返回 `Trusted RPC service is not configured: sky`，不要循环重试；重启 Codex 或重新建立 CUA MCP 会话后再初始化 `sky`。
7. 分别验证浏览器和 Windows 原生通道。原生通道必须用 `sky.list_apps()` 或 `sky.list_windows()` 成功枚举应用/窗口，再对一个返回的窗口执行 `sky.get_window_state()`；仅 `cua.getState()` 显示浏览器或 `apps: []` 不算原生通道恢复。
8. 若枚举成功但目标应用没有窗口，只能用返回的 app id 或明确 exe 启动；启动后重新枚举，并且只在筛选结果恰好一个窗口时继续。
9. 若轻量枚举或状态读取超时，按 `computer-use` 恢复规则只重试一次；仍失败时记录最新错误、runtime 路径和脚本输出，停止重复探测。

## 安全边界

- 只修复 Codex 用户插件缓存和 Computer Use runtime。
- 不下载软件，不运行未知程序，不删除或覆盖文件。
- 修复完成后切回 `computer-use`，遵循先观察、再操作、操作后刷新。
