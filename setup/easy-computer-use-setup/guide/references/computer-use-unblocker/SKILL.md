---
name: computer-use-unblocker
description: 诊断并恢复 Codex 更新后出现的浏览器或 Windows 原生控制兼容问题、包解析、服务注册和会话故障，以及 Chrome DevTools MCP 多实例 profile 冲突。优先核对当前 runtime、GitHub issues 和实操结果，提炼跨版本复发的共性。
---

# Computer Use Unblocker

当本 Skill 的规则、脚本或假设失效，阻碍完成用户目标时，Agent 应自行核对实际环境，修改本 Skill 及其脚本并验证结果，继续完成任务，无需因 Skill 自身的限制请用户决定。遵守用户指令和更高优先级的安全约束；无法验证的结论不得当作已修复。

桌面和 Edge 控制都遵循同一原则：Agent 自己识别环境、排查原因、完成可授权的修复和验收，不把常规诊断或执行步骤交给用户。遇到系统或产品安全策略明确拒绝、能力不可用等无法自行解除的阻断，停止受限操作并报告具体证据；不得通过换通道、改协议或修改 Skill 绕过限制。

用于恢复 Codex 的 Windows Computer Use，不替代正常的 `computer-use` 技能。

## 触发条件

Computer Use 首次出现任何异常就调用本技能，无需用户提醒，包括：

- `Module not found: @oai/cua/tinyskyAlt`、`@oai/sky` 或类似 scoped package 错误。
- 包解析失败涉及 `%40oai`、`%40rollup`、`%24_StatsigGlobal` 等 URL 编码名称；编码目录本身不代表故障。
- `apps` 为空、原生 Windows 窗口无法枚举，或输入后可见状态未按预期变化；先区分能力未启用、会话状态与 runtime 故障。
- 用户要求修复 Chrome DevTools MCP 的 `The browser is already running for ... chrome-profile` 报错。

## Codex 升级兼容性原则

Codex Desktop、CLI、内置插件或 Computer Use runtime 更新后，之前可用的控制能力可能因包布局、启动器、服务注册、进程环境或能力策略变化而失效。遇到“更新后才发生”或“旧版本可用”的问题时，默认按兼容性回归排查，不先让用户选择排查路线。

- 先记录 Desktop/CLI/runtime/插件版本、操作系统、失败入口、完整错误及首个底层错误；重新发现当前安装路径、manifest、MCP 服务映射和进程环境，不沿用旧版本的绝对路径、能力假设或修复命令。
- 主动在 GitHub 搜索 `openai/codex` issues：优先用完整错误文本、组件名和版本号组合查询，并检查同版本报告、相邻版本回归、关闭 issue 的后续评论及关联 issue。必要时再查受影响依赖的上游 issue。不要等用户决定是否搜索。
- Issue 中的修复只作为线索。核对系统、版本、触发条件和日志是否一致；区分症状与首个底层错误，不照搬其他操作系统的命令，也不应用有破坏性的 workaround。没有匹配 issue 时继续按当前安装布局和实际接口逐层验证，并保留“尚无公开报告”的结论。
- 经验按复用范围沉淀：跨多个版本反复出现的包解析、启动器/辅助进程落盘、MCP manifest 或服务注册、进程未加载新配置、native pipe 与策略门禁等归入稳定排查步骤；单次 build 的路径、哈希、错误文本和 workaround 放入带日期的验证记录，不提升为通用规则。新版本实测推翻旧结论时，立即更新对应步骤。

## 通道与能力判断

- Chrome DevTools MCP 的专用 profile 冲突先读 [多实例配置目录冲突](references/chrome-profile-isolation.md)，不套用 CUA 缺包修复流程。此分支只修复该 MCP，不代替 Edge 验收，也不允许绕过其他通道已明确拒绝的目标操作。
- 浏览器优先使用 `cua_repl`；统一入口初始化故障时，若已有官方 browser 服务已配置，可按 [Edge 浏览器恢复](references/edge-browser-recovery.md) 使用浏览器 API。Windows 原生任务才按 `computer-use` Skill 使用 `node_repl + @oai/sky`。
- 开始任何 Edge 实操前，先检查当前可用的浏览器 MCP 及其能力说明；需要走官方 browser 服务时，先读 [Edge 浏览器恢复](references/edge-browser-recovery.md)。若同一任务也要求原生桌面验收，逐一记录本次相关且可用的浏览器通道结果，全部检查后才进入原生桌面验收。
- 验收范围跟随用户任务。修复浏览器不要求操作原生桌面；Edge API 已能完成的事情不得转向桌面控制。用户要求修复两条通道时，才分别验收两条通道。
- 以当前工具说明为准。`cua.getState()` 的 `apps=[]` 可能只是该会话未启用原生 surface；它不能单独证明 `sky` 不可用。工具允许且提供标准 `node_repl` 原生能力时，在该通道独立验证；工具或策略明确禁止的能力不得通过其他接口绕过。
- 不再假定 CUA facade 的 app binding 仅实现 macOS。是否支持 Windows、是否提供 `cua.getApp({ windowId })`，以当前返回的文档和能力为准；出现旧版 `Native app bindings are unavailable for windows` 时，不循环调用该接口，按允许的标准 `computer-use` 通道验证。
- 用户请求修复或验收原生通道时，按标准 `computer-use` 确认规则执行必要的资源管理器验收；任何原生桌面控制都先取得用户同意，只有用户已在当前任务指定“无人驾驶”时才免确认。已有 MCP 的业务应用按项目路由优先使用该 MCP，不以修复任务绕过其明确拒绝。

## 标准流程
1. 不先重复调用 CUA，也不凭空判断桌面不可用。
2. 先核对运行进程、启动参数和模块目录，不得按缓存目录修改时间猜版本。CUA 由 `.mcp.json` 启动时，用 `scripts/ensure-computer-use.ps1 -ConfigPath "<已核对的 .mcp.json 绝对路径>" -DryRun`。若当前通道是 `config.toml` 配置的独立 `node_repl`，核对配置中的程序、模块目录与实际进程一致后，使用 `-NodeReplPath "<正在运行的 node_repl.exe 绝对路径>" -DryRun`；此分支仅处理程序同目录 `node_modules` 的缺失别名，不读取或改写 TOML。DryRun 不写入文件或创建链接。
3. 仅在确认缺项且能力允许时执行修复，只补缺失的 Junction/HardLink；确需启用原生 surface 时，保留已有 surface 并补充 `computer`。已有路径和完整配置不重复改写。DryRun 显示 `0` 个别名仅表示无需补别名，不代表两条通道已验收。
4. 分别恢复需要重建的通道：浏览器使用 `cua_repl.js_reset` 后重新观察；原生使用 `node_repl.js_reset` 后重新导入 `@oai/sky`，重新枚举、选择和绑定窗口。两者的 JavaScript 会话相互独立，重置一条不会清除另一条的旧绑定。
5. `Trusted RPC service is not configured: sky` 时，读取当前 runtime `.mcp.json` 的 `NODE_REPL_TRUSTED_SERVICES`：缺少 `"sky":"@oai/sky/service"` 则保留已有服务并补充该映射，随后重建 CUA MCP 进程；只执行 `js_reset` 不会重新加载此配置。
6. 模块和服务正常，但动作结果未确认时，先重新观察焦点、弹层和窗口绑定；按当前手册重新选择窗口。仍异常可重建对应 JavaScript 会话一次，并用最新窗口对象重新观察。未确认结果前不重复输入；不得将这种状态问题直接归因于缺包或服务未注册。
7. 仍失败时记录最新错误、runtime 路径和脚本输出，停止重复探测；不要循环调用同一失败接口。
8. 对真实 runtime 执行修复尝试后，按下文验收本次任务所需通道。浏览器任务只做 Edge 浏览器实操；原生任务才做桌面实操。所需通道无法执行时记为 `FAIL` 并写明阻断原因；无关通道记为“不在本次范围”，不因此扩大任务。仅维护技能、运行 DryRun 或隔离脚本测试，不代表真实通道恢复。

确认目标和缺项后，用同一目标参数去掉 `-DryRun` 执行。`-ConfigPath` 分支在原 surface 字符串上只补 `computer`，字段缺失时新增该字段；已有 surface、无关字段和服务保持不变。配置确需修改时，先在缓存外生成原文件备份，默认位于 `~/.codex/backups/computer-use/`；可用 `-BackupDirectory` 指定缓存和 runtime 目录之外的绝对路径；备份目录及其已有上级目录不得经过 Junction 等链接。配置已完整时不重写。配置只支持 UTF-8，并保留既有 BOM 和换行；遇到 UTF-16 等其他编码时无写入停止，不自动转码。已有别名只有确认指向预期目标才视为完成；冲突或目标无法核实时停止，不覆盖、不删除。脚本不负责补充 trusted-service 注册。

若 `sky` 返回 `Trusted RPC service is not configured: sky`，不要循环重试：`js_reset` 只重置 JavaScript kernel，不会让已运行的 CUA MCP 进程重新加载 env/config；重建 CUA MCP 会话后再初始化 `sky`。若返回 `Computer Use native pipe is unavailable`，检查 `SKY_CUA_NATIVE_PIPE_DIRECTORY` 指向的命名管道，并比较 Codex 宿主启动时间与配置修改时间；配置晚于宿主启动且管道不存在时，重启 Codex 宿主加载配置。不要直接启动 helper 或切换传输方式绕过管道问题。

若直接导入的 `@oai/sky` 调用报 native pipe 不可用，通用 `node_repl` 可能没有继承 CUA 原生管道环境。先检查当前会话实际使用的配置（可能是 `.mcp.json` 或 `config.toml`）是否注册 `"sky":"@oai/sky/service"`；若已注册，可通过 `nodeRepl.rpc("sky", {type:"setup"})` 初始化官方 trusted service，并且只有在返回目标和方法后，才通过 `nodeRepl.rpc("sky", {type:"execute", method, args})` 调用其公开方法。`args` 是参数数组，无参数时为 `[]`。这是已配置的标准服务路由，不是自建传输。映射不存在或初始化失败时，按配置与进程恢复流程处理；不得手工注入环境变量、构造命名管道客户端或改用非标准传输。模块导入或服务握手成功本身都不代表原生通道已通过，仍须完成实际 UI 操作和状态验证。

2026-10-29 的 VS Code 扩展会话中，`nodeRepl.requestMeta` 标识的宿主是扩展而非并行运行的 Desktop；两者共用同一 runtime 不代表共用原生管道。补齐编码别名后 `@oai/sky` 可导入、官方服务 setup 可返回 Windows 方法，但直接调用和服务调用均因命名管道不存在而失败；不得将 setup 判为通路通过。扩展日志另有 `cua_repl` 初始化连接关闭，不能由此断定就是原生管道的根因。[Codex issue #41453](https://github.com/openai/codex/issues/41453) 描述的是新管道已存在、旧客户端仍使用旧地址，与本次未发现任何原生管道的情况不同，不应直接套用其修复。

同日后续复查时，原配置指向的 Computer Use 管道重新出现，原因未确认；原有 VS Code `node_repl` 直接调用 `sky.list_apps()` 成功，无需重建宿主。使用新开的资源管理器窗口和测试标签，验证 Ctrl+T、地址栏点击与路径输入、Enter 导航、查看菜单、大图标和详细信息视图切换，逐步观察界面，最后关闭测试标签及测试窗口。原生通道验收通过；这一结果不证明管道消失的根因已经修复，也不代表浏览器通道通过。

2026-10-29 后续 Edge 检查：官方 browser 服务识别到 Edge 扩展并创建隔离标签，但本地 `data:` 交互页被 URL 策略拒绝；测试标签已关闭，网页点击验收未完成。不得把浏览器发现或标签创建判为通过，也不得通过换协议、页面或通道绕过该拒绝。

本机验证记录（2026-10-26，runtime `26.1021.31345`）：`ensure-computer-use.ps1` 首次 DryRun 列出 11 个缺失别名；修复后第二次 DryRun 为 0。直接调用 `sky.list_apps()` 报 native pipe 不可用，但已注册的 Sky trusted service 初始化成功，并通过其公开方法实际操作资源管理器；这验证了标准 RPC 路由，不代表 native pipe 本身已修复。Edge 本地 `data:` 交互页被 URL 策略拒绝并清理；之后按用户指示改用公开 HTTPS Selenium 演示页完成 8 次真实点击（复选框 4 次、单选按钮 2 次、站内导航 2 次），每次点击后核对状态，未提交表单或输入个人信息，Edge 验收通过。测试标签已关闭且无残留。Edge 通过后启动的资源管理器末次复验被用户 Escape 中断在服务初始化/窗口枚举阶段，没有继续 UI 操作；此前完成的资源管理器验收仍通过。

## 按任务范围实操验收

修复脚本成功、模块导入成功、窗口枚举成功或窗口激活成功都不能单独证明恢复。每轮真实 runtime 修复后，选择下面与用户任务对应的实操，观察动作结果并清理测试产物。隔离脚本测试不替代实际通道验收。

### 1. Edge 浏览器控制

- 确认所选浏览器是 Microsoft Edge，记录浏览器和测试标签页标识。
- 用 Edge 浏览器控制能力新建隔离的测试标签页。若任务没有指定安全的交互页面，按当前浏览器 API 文档在该标签页内生成临时、纯本地的交互页面；不新建或改写磁盘文件，不操作用户原有标签页。
- 必须通过浏览器 MCP 提供的真实点击操作验收网页交互，不能只检查 `about:blank`、读取 DOM、调用 `evaluate` 修改状态或枚举标签页。至少完成 8 次点击，覆盖至少 3 种控件/交互；每次点击后刷新页面状态并确认可见或无障碍状态符合预期。可用例子：计数按钮连续点击 3 次并逐次核对计数；两个标签按钮来回切换并检查活动内容；打开再关闭对话框；切换复选框并检查选中状态。
- 记录每种控件、点击次数及点击后的状态证据。无法创建安全的交互页面、点击 API 不可用或状态变化无法确认时记为 `FAIL`，不能用标签页创建成功替代点击验收。
- 若浏览器 URL 策略拒绝本地交互页，停止该交互测试；不得改用其他 URL 协议、外部页面、CDP 或其他浏览器通道来实现相同测试。清理本轮创建的临时标签，记录原始拒绝和未通过的验收项，不要求用户替 Agent 排查。
- 按浏览器运行时的清理规则关闭测试标签页，并用最新的 `listTabs()` 确认它已关闭；不关闭用户原有标签页。

兼容性记录（2026-10-21，CUA 26.1013.40934）：Edge 扩展通道调用 `cua.createBrowserTab(browserId, "about:blank", { visible: false })` 返回 `Capability is not available: visibility`；省略第三个参数后创建成功。关闭测试页后，一次 `cua.getState()` 仍列出旧标签，但 `cua.listTabs({ browser: browserId })` 已确认该标签不存在；清理验证优先看 `listTabs()` 的最新结果，不把单次旧列表认作关闭失败。此观察只覆盖本次 Edge 扩展运行时，证明的是标签页基础生命周期，不满足下文新增的多次网页点击验收。

不得用 Chrome、Chrome DevTools 或仅枚举/读取状态代替此项。

### 2. Windows 原生桌面操作（仅原生通道任务）

优先使用文件资源管理器，按 `computer-use` Skill 通过 `node_repl + @oai/sky` 操作。必须使用 `sky.click()` 完成至少 3 次真实鼠标点击，覆盖至少两种当前画面中可见的控件；每次点击后刷新窗口状态或截图，确认焦点、菜单或布局等可见反馈。不能用快捷键、`set_value()` 或 `perform_secondary_action()` 代替鼠标点击验收，也不能只枚举窗口、截图或激活窗口。另需验证键盘快捷键、文本输入和对应的可见状态变化。

1. 用 `sky.list_apps()` 或 `sky.list_windows()` 选择唯一的资源管理器窗口，记录窗口标识、原有标签页、当前目录和显示方式。窗口最小化时先 `sky.activate_window()`，再通过 `sky.get_window()` 刷新窗口对象并读取状态；没有窗口时按手册启动资源管理器并重新选择。
2. 用 `Ctrl+T` 新建测试标签页，刷新状态确认新标签页出现。
3. 用 `sky.click()` 点击新标签页的地址栏，刷新并确认输入焦点；输入当前工作目录或一个已确认存在的本地目录，刷新确认地址栏文本与目标路径一致，再用 `sky.press_key({ window, key: "Enter" })` 提交。当前 Windows 实测此写法成功；其他键名是否等价按实际结果验证，不凭返回成功判断。
4. 读取新状态和截图，确认已进入目标目录、面包屑和目录内容正确。仅地址栏中出现路径不算导航成功。
5. 用 `sky.click()` 点击画面中的“查看”菜单及显示方式选项，例如“详细信息 → 大图标”，每次点击后读取状态，确认菜单打开和布局变化；再用鼠标恢复原显示方式并确认恢复。
6. 关闭本次创建的测试标签页，刷新确认原有标签页仍在、原目录和显示方式恢复。若本次新开了资源管理器窗口，仅关闭本次创建的窗口。

每次输入动作前必须有对应的新观察，动作后立即刷新；截图与控件树处于不同过渡状态时，重新观察后再决策。不得盲目重试输入或复用旧控件索引。此验收不创建、修改、移动、重命名或删除文件，不通过终端命令模拟桌面动作。

- `sky.get_window_state()` 可能返回多个截图区域，包括桌面背景、目标窗口和菜单。按实际画面、`originX/originY` 与尺寸识别目标区域，不能默认使用 `screenshots[0]`；坐标操作必须关联该区域最新的 `screenshotId`。
- 资源管理器控件树可能保留非活动标签页或隐藏地址框的值。焦点、输入文本、可见面包屑和目录内容必须结合判断；状态不一致时重新观察，仍不一致则按标准流程恢复会话一次。
- 目标窗口被屏幕边界裁切时，不把控件树中存在的按钮视为可见可点击。布局切换优先使用画面内的“查看”菜单并逐步刷新。快捷键可能被其他应用全局拦截，尤其 `Alt+Space`；先确认实际打开的浮层，不继续发送菜单字符。

资源管理器确实不可用时，可选一个非 Edge、且符合 `computer-use` 安全边界的原生应用完成等价测试：同样用 `sky.click()` 对至少两种可见控件完成至少 3 次点击，并逐次确认反馈；再输入无敏感信息的测试文本、使用快捷键产生可见变化，并恢复测试前状态。记录替代应用、动作和恢复结果；不得只做窗口激活就判定通过。

### 3. 记录与判定

- 记录本次所需通道的 `PASS`/`FAIL`、目标标识、实际动作、可见证据和清理结果；无关通道标明“不在本次范围”。失败时记录原始错误与阻断原因。
- 只报告已实际验收的能力。例如官方 browser 服务的 Edge 操作通过，不代表仍报初始化错误的 `cua_repl` 入口也已恢复。无法操作、结果无法确认或清理未完成时，说明具体未通过项。
- 本轮所需操作、最后状态确认和测试产物清理完成后，立即结束 Computer Use 控制，不再追加 UI 观察或输入，也不留后台自动化继续运行。当前 `sky` API 未提供独立的 release/cancel 方法；不要自造接口、重置会话或关闭用户应用来模拟释放，直接停止后续控制调用即可。
- 用户以 Escape、工具停止提示或其他明确方式打断 Computer Use 时，立即停止本轮全部 Computer Use 操作；不得重新观察、重试、清理测试产物或继续其他 UI 自动化。仅在用户后续消息明确恢复后续作。被打断时结果未知的动作记为“未验证”，恢复后先观察再处理。系统要求停止或安全策略阻止时同样立即停止，不绕过限制。

## 验收通过后的技能维护

- 根据已验证事实更新本技能过时的能力判断、调用方式和恢复步骤；保留安全边界及按任务范围验收的要求。不能只回复“已恢复”而留下已证伪的说明。
- 将本次观察与根因区分开：某次按键或点击未生效，不足以认定所有同名 API 都存在缺陷。更新结论只覆盖实测范围，未确认的窗口状态恢复仍明确标注。
- 编辑实际源文件；安装目录若是 Junction，修改源目录后核对两条路径内容一致，不创建重复副本。文档修订后运行技能校验；仅维护技能且未变更真实 runtime 时，记录文档校验或隔离测试结果，无需干扰桌面。既往实操证据须注明日期，不能当作本轮恢复结果。

最近验证：2026-10-26，runtime `26.1021.31345`。Edge 通过官方浏览器 API 在公开 HTTPS 演示页完成 8 次真实点击，覆盖复选框、单选按钮和页面导航；状态逐次核对，未提交表单，并确认测试标签已关闭。Windows 原生资源管理器此前通过已注册的 Sky trusted service 完成点击、路径输入、目录导航、视图切换与恢复，并关闭测试标签及本次启动的窗口。Edge 验收后的末次桌面复验被用户 Escape 中断于初始化/枚举阶段，没有产生新的桌面操作。直接导入 `@oai/sky` 的 native-pipe 调用仍报错；快捷键是否生效一律以操作后的实际界面判断。

## 永久修复：scoped package 的编码目录

已验证的 Windows runtime 曾将 scoped package 放在字面目录 `%40oai`，通过兼容 Junction 映射到 `@oai`。升级后先检查实际布局，不将编码目录视为永久不变的安装结构。标准 trusted-service 配置使用包导出名 `@oai/sky/service`；不要把某台机器的绝对安装路径写进启动脚本。

如果 `@oai` Junction 缺失，先用本技能的 `ensure-computer-use.ps1` 只补缺失别名，再核对当前会话启动配置是否把 `sky` 注册为 `@oai/sky/service`。CUA 的 `.mcp.json` 若只注册了 browser，可在保留其他服务的前提下补上 sky。修改启动配置后必须重新创建对应 MCP 进程，不能只依赖 `js_reset`。独立 `node_repl` 的 TOML 当前仅检查、不由脚本改写。

服务注册修复后，按当前运行时手册完成标准初始化；仅当手册提供 `nodeRepl.rpc("sky", {type: "setup"})` 时才用它辅助确认服务。服务握手不能替代“每次修复后的必做验收”。

不要再使用 native-pipe 临时桥接来掩盖 trusted-service 注册问题；失败时保留具体错误并回到 runtime 配置检查。

## 安全边界

- 修复范围限于 Codex 用户插件缓存和 Computer Use runtime；不得删除任何文件、目录或链接，也不以整理技能为由删除重复副本。
- 不下载软件，不运行未知程序。只允许补充缺失的兼容 Junction/HardLink；已有路径不覆盖，目标冲突时停止。
- 配置修改是明确例外：CUA 分支只修改已核对并显式指定的单个 runtime `.mcp.json`；Chrome DevTools 分支只修改已核实配置中的对应 MCP 段。修改前把原文件完整备份到缓存外，保留无关配置和已注册服务。恢复时使用输出的备份路径；不批量改写其他版本或启动脚本。
- 修复完成后使用标准 `computer-use` API，遵循先观察、再操作、操作后刷新。

## GitHub 升级回归案例

以下公开 issue 仅用于说明升级故障可能分布在不同兼容层，不能直接套用其中的 workaround：

- [Codex Desktop 升级后 `codex_app` transport / native pipe 回归 #56677](https://github.com/openai/codex/issues/56677)
- [Windows Desktop 更新后本地执行辅助程序缺失 #41088](https://github.com/openai/codex/issues/41088)
- [Windows 更新后新 Work 会话首条消息无法发送 #51594](https://github.com/openai/codex/issues/51594)
