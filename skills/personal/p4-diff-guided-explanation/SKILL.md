---
name: p4-diff-guided-explanation
description: 当用户要求“逐段讲解”“逐行讲解”“按认知顺序讲解”“我之前改了什么”“解释本地 CL / P4 diff”，或要求结合运行时日志解释时使用。支持纯静态讲解与结合动态证据的静态讲解。
---

# Guided Explanation

按调用方的认知顺序解释，而非按文件或提交时间罗列：入口、状态/载荷、解析/路由、校验、请求、展示与收口。

先由 agent 判断讲解模式：以用户想建立的理解为准，而不是机械地看是否提到日志、P4 或代码。用户可以用 `mode=static` 或 `mode=runtime` 提供偏好；这不是必填参数。若该偏好与问题目标不匹配，agent 应说明原因并选择更能回答问题的模式。无论用户是否提供偏好，都在首条进度说明最终模式及理由。

| 模式 | 触发条件 | 主要证据 | 是否准备 P4 Diff |
|---|---|---|---|
| `static` | 用户的核心问题是“代码改了什么、调用链如何组织、相对基线的行为改变” | 当前本地 diff 与 P4 latest | 必须 |
| `runtime` | 用户的核心问题是“真实运行时发生了什么、为何复现、时序/日志/结算结果如何解释” | 静态调用链为骨架，原始运行日志与运行态观察为验证 | 可选；仅在比较基线差异确有帮助时准备 |

决策准则：如果只用当前静态代码即可回答，选 `static`；如果结论依赖真实事件顺序、对象重绑、网络包到达、界面/结算结果，选 `runtime`。`runtime` 不是脱离代码的日志复述：它以静态调用链解释“为什么会发生”，再用运行时证据证明“实际发生了什么”。不得用静态推测替代已有日志；diff 只在比较基线差异确有帮助时作为可选索引。

## Runtime Trace Output

运行时模式不自动启动 P4 diff listener，不查询 changelist，也不把未运行的代码当作证据。先确认日志来自目标运行，再选一个稳定的业务身份作为叙事主角，例如 `owner + instance`，不要将可复用的 `UnitId` 误写成稳定身份。

按认知顺序分阶段输出。每个阶段固定使用下面顺序，缺少的项明确标注“无”，不要编造：

```markdown
### 阶段 N：一句话描述状态变化

代码入口：[FileName.cs](/absolute/path/FileName.cs:N)（此阶段的执行入口与职责）
日志原文：[debugger.log](/absolute/path/debugger.log:N)

```log
保留时间、线程、身份、字段值的原始日志；只摘录支撑当前结论的连续几行。
```

解释：输入状态 → 这段代码/消息造成的状态变化 → 可观察结果。

P4 diff：（可选；只有比较基线差异确有帮助时给出）[FileName#headRev.cs vs FileName.cs](HttpDiffUrl)（第 N 行：具体差异）
```

具体要求：

1. **代码入口索引优先。** 给可点击的本地文件定位链接，标明该入口在调用链中的职责；只链接当前阶段需要的入口、关键状态变更点和收口点。
2. **日志原文与索引必须紧随代码入口。** 使用可点击的日志行链接，并保留原始时间戳、字段名与值。解释探针的字段编码，例如 `formal/dirty/cache`，不可把 cache 值说成组件正式值。
3. **先稳定身份，后可复用载体。** 如 `UnitId` 会重绑，先用 `owner + instance` 跟踪同一业务对象，再说明它在各时刻承载于哪个 Unit。
4. **每一步只说明一个可验证迁移。** 例如“组件有值 → 重绑 reset → 缓存仍在但组件为空 → 结算过滤”。不要跳过中间状态。
5. **运行时结论须分级。** 明确区分日志直接证明、代码解释、以及尚未验证的推断。UI 观察若没有日志，标注为“运行时界面观察”，不可伪造日志链接。
6. **Diff 是可选的第三证据。** 用户没要求或问题不依赖基线比较时，不生成 diff；若给出，必须放在对应运行时阶段之后，不能抢在日志之前。

结束时用不超过三点收束：稳定事实、真正的信任边界、当前代码/修复是否已恢复或仍待验证。

## Static Diff Entry

静态模式遵循项目既有的 P4 取证规则，以当前本地 diff 为事实来源。

## Built-in Diff Entry

先根据目标文件绝对路径校验 P4 workspace。先梳理调用链和讲解阶段，但不要自动打开任何 diff。

先调用 `scripts/start-p4-have-diff-listener.ps1` 启动本机 diff 跳转器。只在即将讲解某个阶段的具体证据段前，调用 `scripts/open-p4-latest-diff.ps1 -NoOpen` 取得 `HttpDiffUrl`。将该 HTTP URL 渲染为正文中的可点击 diff 链接，由用户决定是否打开；用户点击后跳转器才生成 P4 latest 基线并唤起 VS Code diff。不要用循环批量准备文件，也不要因为文件在 CL 中就生成链接。纯批量改名或未被正文引用的文件无需生成链接。

该脚本查询 `headRev`、以 `p4 print depotFile#headRev` 写出临时基线，并通过 VS Code URI handler 执行 `vscode.diff`、传入指定行。它不启动监听器、不使用浏览器；扩展仅在 `vscode.diff` 命令成功返回后写入确认回执。不要依赖 `visibleTextEditors` 或 Tab API，VS Code 新版不保证暴露 Diff 的子编辑器或输入对象。

```powershell
pwsh -NoProfile -File scripts/start-p4-have-diff-listener.ps1 -WorkspaceRoot $workspaceRoot -P4Port $p4Port -P4User $p4User -P4Client $p4Client
pwsh -NoProfile -File scripts/open-p4-latest-diff.ps1 -LocalPath $localPath -P4Port $p4Port -P4User $p4User -P4Client $p4Client -Line $line -NoOpen
```

跳转器会在用户点击 `HttpDiffUrl` 后用 `{FileStem}#{headRev}{Extension}` 命名 P4 latest 基线，再唤起 VS Code diff；标签为 `{FileStem}#{headRev}{Extension} ↔ {FileName}`。`-NoOpen` 模式不等待确认回执，也绝不声称已打开。

每个调用链阶段必须以该阶段的可点击 diff 链接开头；用 P4 基线文件名和本地文件名作为单个链接标签，格式固定为：

```markdown
P4 diff：[FileName#headRev.ext vs FileName.ext](HttpDiffUrl)（第 N 行：本段意图）
```

不要在调用链开头罗列后续阶段的链接。读者跟随讲解进入下一阶段时，才给出下一条链接；不得自动打开任何链接。

`static-diff` 的每个阶段都输出：

1. 这一段解决什么问题；
2. 变更行的输入、判断、输出与后续影响；
3. 以相对工作区路径说明文件，并给出本阶段开头的 `FileName#headRev.ext vs FileName.ext` 可点击 diff 链接；
4. 它属于行为、展示、日志/重构还是无关改动。

## Static Diff Output

在打开每个 P4 diff 后，正文必须让用户脱离上下文也能知道已打开的内容。禁止使用“查看 diff”“点这里”“查看这一段”等泛化措辞。

对每个实际引用的代码段，按以下顺序输出：

```markdown
P4 diff：[FileName#headRev.cs vs FileName.cs](HttpDiffUrl)（第 N 行：具体改动意图）
文件：`Assets/.../FileName.cs`（文件在此调用链中的职责）
```

diff 链接必须包含：

1. P4 latest 基线的文件名与 `#headRev`；
2. 本地文件名；
3. 该链接对应的具体行为或判断与起始行号。

如果同一文件有多个不相邻的证据段，只有在正文确实需要分别证明两个结论时，才在进入第二段前单独准备并给出新的 diff 链接；不要把它们预先全部打开。需要并列 CL 前后逻辑时，先给出简短代码片段，再紧接当前阶段的 diff 链接。

最后用简短结论说明真正的信任边界、兼容逻辑与尚未接入的能力。
