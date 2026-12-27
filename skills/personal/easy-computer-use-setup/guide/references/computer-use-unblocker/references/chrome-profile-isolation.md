# Chrome DevTools MCP 多实例配置目录冲突

适用报错：`The browser is already running for ... chrome-profile. Use --isolated to run multiple browser instances.` 用户要求修复该 MCP 时读取；不将它作为其他浏览器安全拒绝后的替代通道。

## 根因与修复

默认情况下多个 MCP 进程共用持久化 profile，一个进程启动 Chrome 后，其他进程可能因目录锁启动失败。这与用户日常浏览器已经打开不是同一个判断，不能直接关闭所有 Chrome。

1. 核对实际 MCP 启动命令、配置来源，以及主 Chrome 的父进程和 `--user-data-dir`。只输出相关进程，避免倾倒全部进程参数。
2. 对照已安装版本的 README 和 CLI 参数，确认支持 `--isolated`。用户需要多会话独立操作、无需共享登录态时，在对应 MCP 的 `args` 中加入该参数。
3. 先保存原配置，再做最小修改；保留其他服务器、环境变量、编码及换行。用 TOML 解析核对只有预期参数改变。不要删除锁文件、profile 或结束其他会话的进程。
4. `--isolated` 为各实例分配临时配置目录；代价是实例之间不共享登录和缓存。用户明确需要共享持久登录时重新讨论连接方式，不强制使用临时 profile。
5. 配置文件修改与已启动服务的重载分别确认。要求用户重启前，再次核验当前绑定工具；已经恢复时更新结论，不沿用旧故障。当前工具仍报旧 profile 时，不能宣称已生效；优先使用宿主提供的服务器重启入口。没有该能力时，交付已验证配置，并明确需要用户在 MCP 设置中重启对应服务器，避免结束整个宿主或所有 MCP。

配置差异示意：

```diff
- args = ["<installed-server.js>", "--no-usage-statistics", ...]
+ args = ["<installed-server.js>", "--no-usage-statistics", "--isolated", ...]
```

## 如何证明修复有效

- 使用已核实的官方 MCP 版本与修复后参数，同时启动两个新实例。两者分别列页、打开空白页、读取状态并截图，确认进程参数中的配置目录不同。
- 可通过安装包提供的官方 MCP Client/stdio transport 做连接诊断；这只证明新进程配置有效，不代表宿主中现有的工具连接已重载。诊断不取得其他通道拒绝的页面或数据。
- 仅关闭本次创建的会话，核对原有浏览器仍在。记录原始报错、配置 diff、实际使用参数、两实例结果和当前工具是否已重载。
- 空白页截图证明浏览器连接与截图能力，不证明目标报告的视觉质量。报告的图文、窄屏和点击仍须在获准的浏览器访问范围内另验。
- 修复目标包含本地 HTML 工作流时，可用完全自建、不含项目资料的诊断页检查 `file:` 加载、真实按钮点击与截图。它只验证修复后的工具链，不取得已被拒绝的报告内容，也不替代该报告验收。
- 调整窗口或视口后检查实际 `innerWidth/innerHeight` 与截图尺寸。`resize_page` 返回成功但尺寸未变时，若当前版本支持，使用 `emulate({viewport:"390x844x1,mobile,touch"})` 再核对实际尺寸；不要把请求尺寸当成实测尺寸。切换移动模拟可能重载页面，需重新取得快照和交互结果。

## 安全拒绝应单独处理

如果原始返回明确写了 URL policy / protocol 拒绝，并禁止 workaround、alternate browser surfaces 等，保留其原文并停止该目标操作。不能通过 localhost 转发、本地文件改写协议、另起 MCP、截图程序或修改策略来完成同一被拒绝操作。可继续处理与该目标无关的连接配置诊断；实际页面验收保持未完成，并向用户说明需要获准的访问方式或用户提供的画面。

已验证范围（2026-10-22）：Windows、已安装 Chrome DevTools MCP 0.25.0；两个新 stdio 实例使用不同临时 profile，原持久化实例保留。后续当前绑定 MCP 已恢复，自建诊断 HTML 的本地加载、实际按钮点击及桌面 1440×1000 / 移动 390×844 截图均通过，并回读确认截图尺寸。此次 `resize_page` 未改变实际视口，`emulate` 生效。原被拒绝报告的访问授权与视觉验收仍未完成。

## 官方依据

- [Chrome DevTools MCP 配置](https://github.com/ChromeDevTools/chrome-devtools-mcp/blob/main/docs/configuration.md)：`--isolated` 的临时配置目录行为；实际执行仍以安装版本为准。
- [Codex MCP 配置与重启](https://learn.chatgpt.com/docs/extend/mcp)：配置保存后通过宿主重启服务器。
