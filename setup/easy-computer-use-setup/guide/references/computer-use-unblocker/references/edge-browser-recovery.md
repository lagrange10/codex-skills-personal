# 统一入口初始化失败时恢复 Edge 浏览器 API

适用：`cua_repl` 在执行浏览器操作前报 `Trusted RPC service is not configured: sky`，而 `node_repl` 已配置官方 `browser` trusted service。此处恢复的是浏览器 API，不使用原生桌面，不自行搭建 RPC、CDP 或 helper 桥接。

## 判断与初始化

1. 核对实际插件路径和启动配置。配置缺项与运行进程仍持有旧配置是两回事；`js_reset` 只重置 JavaScript，不会刷新 MCP 进程的环境。
2. 从当前已配置 browser 服务对应的插件目录读取文档，确认存在 `scripts/browser-client.mjs`。插件根目录随版本变化，不能照搬旧版本路径。
3. 在 `node_repl` 使用官方导出的初始化函数。它返回 agent，不会自动把 agent 放入 globals：

```javascript
var { setupBrowserRuntime } = await import(browserClientPath);
var agent = await setupBrowserRuntime();
nodeRepl.write(await agent.browsers.list());
```

`browserClientPath` 必须是已核实的绝对路径。不要把原生 `@oai/sky` 初始化当作 browser 服务的前置条件；也不要在普通 node_repl 中直接照搬统一入口的 banner，它还要求 `CUA_REPL_ENABLED_SURFACES` 等专有启动环境。

## 选择、操作与验收

- Agent 自行完成浏览器发现、配置核对、修复和验证；遇到产品安全策略拒绝时按拒绝范围停止，不让用户代为排查，也不切换通道或协议绕过。
- 开始 Edge 实操前先检查当前可用的浏览器 MCP 与能力说明。若任务也要求 Windows 原生桌面验收，完成本次相关浏览器通道的检查后再进入桌面控制。选中实际返回列表中 `family: edge` 的浏览器后读取其 `documentation()`；保留浏览器句柄，单个标签页丢失时不重建整个浏览器连接。
- 用 `tabs.new()` 创建隔离的 `about:blank` 测试标签页。若任务没有指定安全的交互页面，使用当前 API 文档支持的方式在标签页内生成临时、纯本地交互内容，不写入磁盘。
- 必须通过浏览器 API 的真实点击操作验收页面交互：至少点击 8 次，覆盖至少 3 种控件/交互；每次点击后重新读取页面状态并确认可见或无障碍状态变化。可用计数按钮连续点击 3 次、两个标签按钮来回切换、打开并关闭对话框、切换复选框等组合。不能用读 DOM、`evaluate` 修改状态或仅创建空白页代替点击。
- 记录控件、点击次数和状态证据；点击能力不可用或变化不能确认时记为 `FAIL`。关闭测试标签页后，以最新 `listTabs()` 确认测试页已关闭。需要继续完成用户原任务时，从 `user.openTabs()` 的实际返回对象中选择并 `user.claimTab()`，使用 Playwright 或浏览器 AX API 操作。
- 每次写操作后读取页面状态核对结果。全页截图超时时，先刷新状态，再尝试普通视口截图；不要因截图失败重复提交表单。
- 用户中断、扩展停止或安全策略阻止时停止，不使用这个入口绕过中断或限制。

## 判定边界与 Windows 启动器故障

- Edge 验收以实际浏览器 API 点击交互为准：确认 `family: edge`，在隔离测试页完成至少 8 次、覆盖至少 3 种控件的点击，并逐次核对页面状态后关闭测试页。Native Host 诊断和 API 验收分别报告；API 操作通过不能证明 Native Host 注册已修复，诊断报缺失也不能代替实际 API 验收。
- 若官方 `open-chrome-window.js --browser edge` 报 `spawnSync cmd.exe ENOENT`，已验证只在该启动进程的 `PATH` 前置 `C:\Windows\System32` 可使官方启动器成功。此修正仅适用于该错误，不改写系统或用户的永久 `PATH`。
