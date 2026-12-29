---
name: personal-computer-control-guide
description: 控制 Windows 桌面应用、浏览器或 Android 模拟器时使用；优先应用原生接口，并按需选择官方 Computer Use 或 Windows-MCP 完成观测与交互。
---

# Personal Computer Control Guide

为 Windows 应用、浏览器和 Android 模拟器提供可复用的个人控制流程。只保留跨项目通用的方法；具体产品、公司工程和团队权限由调用方补充。

## 授权门禁与不能调用的情况

已有 MCP 的软件优先使用其原生 MCP 能力；仅在确认 MCP 不存在或不支持目标能力时，才将桌面控制作为 fallback。三个安装子方案（`cua-driver` / `sandbox-desktop2` / `freefall-windows-mcp`）允许用户按需只装其中任意部分；Agent 执行时**只从当前机器实际已安装且当前会话可用的子方案里选择**，未安装的子方案直接跳过，不要假设三个都已装齐。按用户常驻授权，原生桌面控制采用“平时后台、需要时智能升前台”的分级路由：

- **非侵入通道（直接自主执行，无需暂停审批，按实际已安装子集选用）**：
  - **只读观测（不抢焦点、不动鼠标键盘）**：应用 MCP 超时或无响应时，直接截屏或读取窗口状态确认是否被原生弹窗/界面阻塞。
  - **`cua-driver` 后台直驱（若已安装，宿主机首选，`mcp --allow-foreground`）**：直接在宿主机通过 UIA 控件模式和后台窗口消息操作已打开、已登录的目标应用，不动物理鼠标、不抢前台焦点，可自主直接执行（按需安装见上一级 `easy-computer-use-setup`）。
  - **`sandbox-desktop2` 隔离桌面 2（若已安装，Windows Sandbox + DeskDive TCP）**：需要放开完整真实键鼠权限、又不想对桌面 1 产生任何焦点干扰时，直接切换到该独立桌面窗口执行（按需安装见上一级 `easy-computer-use-setup`）。
  - **Freefall 后台替身（若已安装，`freefall-windows-mcp`）**：在已安装 Freefall 的机器上同样可作为窗口级后台替身自主执行（按需安装见上一级 `easy-computer-use-setup`）。
- **智能升前台（已获默认放权，按需触发）**：当 `cua-driver` 后台通道返回 `background_unavailable`，或 XAML/Electron/WPF/画布控件确实忽略后台消息时，Agent 可直接升级为 `delivery_mode:"foreground"`（必要时先 `bring_to_front`）完成该步操作，操作结束后尽量把焦点切回用户原有的前台窗口；不需要再为普通点击、切窗或输入逐次停下来确认。
- **始终保留的安全红线**：涉及删除文件、付款下单、发送对外消息、修改账号/安全设置或覆盖用户已有未保存内容等不可逆操作时，仍须先向用户确认；测试或新建内容前碰到 Win11 新版记事本等多标签应用时，必须先新建空白标签页，避免覆写用户正在打开的活动标签。

使用浏览器时，优先走浏览器控制（如 `edge-devtools` / `chrome-devtools` MCP），不得越级控制电脑本身。

## 应用操作路由与执行原则

操作应用开始前，先明确记录实际选择的应用、MCP、运行时手册和 fallback 条件，再按以下顺序选择能力并执行：

1. 识别目标应用和当前运行上下文，查询该应用是否存在可用 MCP 及是否支持目标能力；浏览器任务固定使用 Microsoft Edge 的浏览器 API，不先初始化原生桌面控制。
2. 查询并加载该应用对应的运行时手册或操作 Skill（若运行时手册已针对用户意图给出最优 UE 路径，直接按手册执行，无需额外做 MCP 探索）。
3. 优先使用应用原生 MCP、API、CLI、ADB 或其他已授权命令执行操作，并用同一权威通道验证结果。
4. 仅在确认 MCP 不存在或不支持目标能力时，才按上述分级规则从**本机实际已安装且可用的通道**中选择桌面控制作为 fallback：有 `cua-driver` 时宿主机已登录应用先走其后台通道（遇 `background_unavailable` 或控件拒绝后台输入时智能升到 `delivery_mode:"foreground"` 并尽量恢复原焦点）；需要完全不碰桌面 1 且已装 `sandbox-desktop2` 时切入隔离桌面 2；只有 `freefall-windows-mcp` 时就用 Freefall 后台替身；一个可用通道都没有时，再提示用户按需从 `easy-computer-use-setup` 选装对应子方案（不要强制全装）。即使进入桌面控制流程，中间可由 MCP 完成的步骤仍须使用 MCP。
5. 若 MCP 已存在，但返回当前状态不允许、参数错误、权限不足、操作失败或验证失败，禁止直接切换到桌面控制；应先按该应用运行时手册处理、重试或报告阻塞原因。
6. 每次桌面操作前读取当前窗口状态；操作后立即刷新状态，不复用过期的坐标或元素索引。
7. 只在 `workflows/` 中存在匹配且已验证的流程卡时直接复用；未命中时在已知边界内探索。
8. 探索得到稳定、可重复的操作后，记录为流程卡，并写清目标状态和成功检查。

## 网页表单状态与金额核对

- 提交额度或预算申请前，先确认金额字段表示“目标总额”还是“新增金额”，并与页面当前总额对照；不得把用户要求的金额静默改成页面最小值。
- 当截图、无障碍树和 DOM 字段值不一致时，重新读取当前页面，并检查可见字段的 `value`、单选项的 `checked` 和元素可见状态，再决定下一步。
- 定位器返回 `no_visible_match` 时，先确认表单是否仍打开、目标字段是否可见；不要重复使用旧定位器或旧索引。
- 网站的最小值、步长或周期规则阻止用户指定值时，不绕过校验；说明页面当前总额、字段含义和最小可提交值，只在用户确定新目标后继续提交。

## 桌面观测与控制路由

- 需要看窗口、定位目标、截图或判断多屏位置时，读取子 Skill [电脑观测](observation/SKILL.md)，按目标窗口和所需画面选择官方 Computer Use 或 Windows-MCP 的观测方案。
- Windows 原生桌面交互优先遵循官方 `computer-use` 手册。官方接口没有所需操作、参数或观测能力，或按手册排查后仍无法完成操作时，使用已接入的 Windows-MCP 补齐；例如需要指定拖拽时长时，使用其 `Move` 的 `drag`、`from_loc` 和 `duration`。
- 应用自身 MCP 能完成目标操作时优先使用应用 MCP；两种桌面通道都遵守上文桌面控制授权约定。使用 Windows-MCP 前确认其已接入并验证所需工具，缺失时报告能力缺口。
- 工具报错、权限不足、目标状态不对、`USER_CONTROL` 或用户接管时，先按对应手册诊断并处理；不以切换通道绕过用户中断或安全控制。

Unity 滚轮看似不动时，先通过 UnityMCP 读取目标 `ScrollRect` 的 `Scroll Sensitivity` 和 content 的 `RectTransform.anchoredPosition`，再用一次滚轮输入前后的坐标判断是否收到输入。2026-10-27 的 Windows CUA + Unity Editor 实测中，`Scroll Sensitivity=1` 时一次 `scroll(..., {pixels:1000})` 只移动 1 个 Unity 单位；连续输入可到达末尾。不要把单次画面几乎不变直接判为输入失败，也不要把该次映射推广到其他控件或平台。

## Computer Use 阻断

如果初始化出现 `Module not found`、`Trusted RPC service is not configured`、`apps` 为空或所需 surface 未启用，读取 [Computer Use Unblocker](references/computer-use-unblocker/SKILL.md)，按本次任务需要的通道排障和验收。Edge 能完成的操作继续通过浏览器 API 完成，不为验收浏览器而操作文件资源管理器或其他原生应用。只有用户要求修复原生通道时，才安排对应桌面实操。

统一入口初始化失败、但已有官方 browser 服务可用时，按 [Computer Use Unblocker](references/computer-use-unblocker/SKILL.md) 的 Edge 浏览器恢复指引验证浏览器 API；初始化故障与用户中断、安全策略阻止须分别处理，不能用另一入口绕过后两者。

## 流程卡格式

流程卡保存为 `workflows/<operation-id>.md`，只保留确定性信息：

```markdown
### 【操作名称】

- 别名：[可匹配的用户说法]
- 目标：[可观察的完成状态]
- 固定位置与对象：[路径、应用或设备]
- 命令通道：[可用的 CLI、ADB 或核验命令]
- 选择规则：[版本或目标的判定方式]
- 前置条件：[所需状态]
- 步骤：
  1. [确定性操作]
  2. [确定性操作]
- 成功检查：[如何证明已完成]
- 确认点：[无；或精确不可逆操作]
```

不要把通用常识、临时排错过程或未验证猜测写入流程卡。
