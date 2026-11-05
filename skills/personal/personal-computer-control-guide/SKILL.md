---
name: personal-computer-control-guide
description: 控制 Windows 桌面应用、浏览器或 Android 模拟器时使用；优先应用原生接口，并按需选择官方 Computer Use 或 Windows-MCP 完成观测与交互。
---

# Personal Computer Control Guide

为 Windows 应用、浏览器和 Android 模拟器提供可复用的个人控制流程。只保留跨项目通用的方法；具体产品、公司工程和团队权限由调用方补充。

## 授权门禁与不能调用的情况


已有 MCP 的软件优先使用其原生 MCP 能力；卡住后可把电脑桌面控制作为可选恢复方式，先说明目标应用与拟操作内容并请求用户同意。任何原生桌面控制（含恢复验收）均须先获同意；只有用户在当前任务明确提到“无人驾驶”时，才可免去这次确认。浏览器 API 控制不受此确认要求影响。
如果是使用浏览器，应该优先用浏览器控制，不得越级控制电脑本身。

## 执行原则

1. 先识别目标应用与操作，优先使用应用原生 MCP、API、CLI 或 ADB。浏览器任务固定使用 Microsoft Edge 的浏览器 API，不先初始化原生桌面控制。
2. 能通过应用原生 API、CLI、ADB 或其他已授权命令完成或核验时，优先使用命令。
3. 每次操作前读取当前窗口状态；操作后立即刷新状态，不复用过期的坐标或元素索引。
4. 只在 `workflows/` 中存在匹配且已验证的流程卡时直接复用；未命中时在已知边界内探索。
5. 探索得到稳定、可重复的操作后，记录为流程卡，并写清目标状态和成功检查。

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
