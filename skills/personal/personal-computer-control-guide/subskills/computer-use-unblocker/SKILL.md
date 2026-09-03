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
4. 执行 `cua_repl.js_reset`，重新调用 `cua.getState()`；需要底层接口时按 `computer-use` 技能初始化。
5. 至少验证一次应用枚举和一个已返回窗口的状态读取，二者成功才算恢复。
6. 仍失败时记录最新错误、runtime 路径和脚本输出，停止重复探测。

## 安全边界

- 只修复 Codex 用户插件缓存和 Computer Use runtime。
- 不下载软件，不运行未知程序，不删除或覆盖文件。
- 修复完成后切回 `computer-use`，遵循先观察、再操作、操作后刷新。

