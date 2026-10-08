---
name: personal-computer-control-guide
description: Use when operating Windows desktop applications, browsers, or Android emulators through a validated personal workflow. Initialize computer-use first, then follow a matching workflow card or explore within the observed app boundary. If Computer Use itself is blocked, route to the child unblocker skill.
---

# Personal Computer Control Guide

为 Windows 应用、浏览器和 Android 模拟器提供可复用的个人控制流程。只保留跨项目通用的方法；具体产品、公司工程和团队权限由调用方补充。

## 不能调用的情况


已有 MCP 的软件，除非卡住了，不然不要调用电脑控制干预。例如 UnityMCP 应优先使用其原生 MCP 能力。
如果是使用浏览器，应该优先用浏览器控制，不得越级控制电脑本身。

## 执行原则

1. 先初始化并使用 `computer-use` 观察目标应用，再决定是否需要图形界面操作。涉及浏览器时固定使用 Microsoft Edge；不得用其他浏览器替代。
2. 能通过应用原生 API、CLI、ADB 或其他已授权命令完成或核验时，优先使用命令。
3. 每次操作前读取当前窗口状态；操作后立即刷新状态，不复用过期的坐标或元素索引。
4. 只在 `workflows/` 中存在匹配且已验证的流程卡时直接复用；未命中时在已知边界内探索。
5. 探索得到稳定、可重复的操作后，记录为流程卡，并写清目标状态和成功检查。

## Computer Use 阻断

如果初始化出现 `Module not found`、`%40oai`、`apps` 为空或 `computer` surface 未启用，先读取并执行唯一的 [Computer Use Unblocker](../computer-use-unblocker/SKILL.md)。每次 unblocker 调用都要实际操作并验证 Edge 和 Windows 原生桌面两条通道；任一未通过都不能报告恢复，之后再回到正常流程。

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
