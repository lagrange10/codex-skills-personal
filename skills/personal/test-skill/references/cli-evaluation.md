# CLI 实测后端

本手册仅在选择随附固定 CLI 运行器时读取；权限探针、请求审计、匿名封存等要求只约束对应运行器。普通评测沿用上游流程，由主 Agent 按 [Codex 必要适配](evaluation.md)设计共享材料与必要能力。

按实际任务需要的能力选择模式；材料能复制成文本，不代表任务属于纯文本评测。

| 任务 | 后端与边界 |
| --- | --- |
| 原任务只比较给定消息后的文本答复，不需要文件、命令或应用操作 | `run-text-compare.mjs` 直接调用固定 CLI；实际请求必须没有工具声明或工具执行项。 |
| 需要文件、命令、应用操作，或测试 Skill 能否自主发现 | 原 `run-compare.mjs`／Promptfoo Codex SDK 后端；必须通过文件访问权限探针。原有权限链路受阻时仍不可用。 |

## 纯文本：直接 CLI 与零工具请求

此模式保留真实模型的默认正文，把去 frontmatter 后的被测正文原样注入 developer；它评估显式注入效果，不评估 Skill 自主发现。运行器直接启动 CLI，参数与固定 SDK 实现对照；执行不经过 Promptfoo 调度或 SDK provider。

每个版本、每题、每次重复都有独立 CODEX_HOME、工作目录与新会话，只有同题多轮续用本题 thread。私有路径用随机 UUID，不带版本标签。只复制认证文件，不继承个人配置、AGENTS.md、Skill、Hooks、MCP、Apps、插件、记忆或已有对话。模型没有工具入口，无法主动读取控制目录或另一方结果；协调进程仍在当前 OS 账户运行，不能据此宣称账户或 ACL 隔离。

运行前封存原题、rubric、提示快照和原模型 metadata。只改 metadata 中的工具能力字段，完整 `model_messages` 保持原样；实际请求中的默认正文还要逐字核对。固定 CLI／SDK 0.162.1、模型和推理档位，关闭 shell、文件、网络搜索、应用、协作等全部工具。此分支不初始化 Windows sandbox、不提权、不弹 UAC；`danger-full-access` 本身不是隔离证据，实际请求的零工具能力才是本模式的模型信息边界。

### 输入与授权

每个新测试批次、候选变体或重跑，都在首次实际 CLI／模型请求前完成提示词 diff 告知：展示相对上次的可读关键 `+`／`-` 片段，并链接本次 before／after 完整 diff，明确两版身份及全局提示词是否修改。相同 prompt 重跑写明“本次 prompt 新增修改 0”并链接现有版本 diff；控制对照按真实两版说明，例如最小中文指令 vs 固定完整正文，不伪称全局 prompt 又改。告知不等结果 HTML，也不新增确认／审批步骤；沿用既有运行授权和预算。

文件引用 `prompt`、`casesFile`、`modelMetadataSource`、`attemptLedger`、`preflightEvidence` 相对于 spec 文件所在目录。`runtimeRoot`、`authHome`、`privateRoot`（及可选 `cliPath`）由 `path.resolve` 按运行器当前工作目录解析，建议一律写绝对路径。必要字段：

| 字段 | 内容 |
| --- | --- |
| `variants` | 每项含 `id`、`prompt`；`prompt` 是冻结的 developer 正文。可用 `casesFile` 覆盖公共题库。中性预检项指定 `role: "capability-preflight"`。 |
| `casesFile` | JSON 数组或 `{ "cases": [...] }`；每题含唯一 `id`、原始 `turns` 字符串数组。执行 spec 不放 rubric。 |
| `model`、`reasoningEffort` | 明确固定；不自动降级或改档。 |
| `runtimeRoot`、`runtimeVersion` | 固定运行时目录与版本；保留 CLI、SDK 和原生包版本及二进制哈希。 |
| `modelMetadataSource` | 原模型目录快照，包含目标模型及完整默认正文；运行器保存原文与仅禁用工具的副本。 |
| `attemptLedger` | 主协调预登记的尝试账本，包含预算、当前批次状态、准许运行的 variant、spec／runner 哈希，以及各 variant 的题库、提示、metadata、默认正文哈希。 |
| `preflightEvidence` | 独立中性预检生成的 `tools-boundary.json`。正式执行和评审必须与其 runner、CLI、模型、档位和工具配置哈希一致。 |
| `repeats`、`timeoutMs` | 每题重复数与逐轮超时；无自动重试。 |
| `authHome`、`privateRoot` | 认证来源及私有会话目录；认证和原始会话不加入分享报告。 |

默认命令只输出静态计划，不启动 Codex，也不消耗尝试次数：

```powershell
node '<skill-directory>/scripts/run-text-compare.mjs' --spec '<experiment>/spec.json' --out '<new-output-directory>' --variant '<variant-id>'
```

主协调先登记当前批次、锁定哈希并明确放行，执行者才增加 `--attempt` 与 `--execute`：

```powershell
node '<skill-directory>/scripts/run-text-compare.mjs' --spec '<experiment>/spec.json' --out '<new-output-directory>' --variant '<variant-id>' --attempt '<authorized-attempt-id>' --execute
```

先只放行独立中性预检，通过实际请求检查后，再放行正式版本与中性评审；不为每个版本额外探测一次。配置和运行器未变时可引用已通过的预检证据。新启动的预检失败也消耗一次整批尝试，不能偷偷换目录重试。任何 CLI、网络或请求校验失败立即保存证据并写共享失败标记，后续启动全部停止。修复或恢复须由主协调按剩余预算登记新批次；已有完整独立题可保留复用，须说明来源、未完成题及复用理由，不能将半段对话当完整样本。

### 实际请求、匿名评审与范围

每轮从 `CODEX_ROLLOUT_TRACE_ROOT` 的真实 `inference_started` 事件定位请求载荷，核对模型、档位、默认正文、唯一被测 developer 和精确用户消息。既检查顶层 tools，也递归检查 `additional_tools`、namespace、function、custom 等声明和调用项；工具未被调用不等于没有工具能力。不能解析载荷、出现工具、正文不符或请求次数不为一时，立即失败；不能只凭配置文件宣称边界通过。

四项职责分别是主协调、改前执行、改后执行和独立匿名评审；原创出题是前置准备。执行者不接收 rubric、另一方答复或修改理由。评审使用固定中性 developer 和新会话，只接收原始题目、封存 rubric、必要的独立对话参照与随机编号 A/B 的完整回答；版本、路径、thread ID、源规则、其他评分和映射均不进入请求。交换 A/B 顺序时使用全新会话，逐题允许判平，先封存两顺序评分再由主协调揭盲和本人 review。评审请求也必须通过同样的零工具检查。

### 纯文本风格分支：原行定位与严格封存

`scripts/compare-text-judgments.mjs` 只处理已生成的文本答复，当前仅支持 `repeats: 1` 的双版本风格对照，不启动 CLI 或模型。它为两次全新评审会话随机匿名分配 A/B 并交换顺序；两顺序都通过严格校验并 `seal` 后才能 `reveal`，不一致仍标为 `UNSTABLE`。真实评审请求继续由 `run-text-compare.mjs` 按既有尝试账本门控启动，执行 runner 不因评审机制改变。

每条命令都必须显式传 `--config`。实验状态写在该 config 所在目录；helper 导入及代码哈希取脚本所在目录，不能将实验锁、匿名映射或判分写进 Skill 安装目录。config 包含固定 `model`、`reasoningEffort`、`repeats: 1`，以及相对 config 目录解析的 `casesFile`、`rubricFile`、`sourceReferenceFile`、`requirementIdsFile`、`judgePromptFile`。原题沿用执行 runner 的 `id`／`turns` 格式；`requirementIdsFile` 为 `{ "caseId": ["requirement-id"] }`，完整要求放在 rubric；送评独立参照剥离本地控制路径和审计记录。将[中性评审模板](text-judge-instructions.md)原样复制并冻结在本次实验目录，作为 `judgePromptFile`；它固定输出 schema，不另行手写另一套中性提示。

```powershell
node '<skill-directory>/scripts/compare-text-judgments.mjs' freeze --config '<experiment>/control/judge-config.json'
node '<skill-directory>/scripts/compare-text-judgments.mjs' prepare --config '<experiment>/control/judge-config.json' --before '<before>/responses.json' --after '<after>/responses.json'
# 主协调另行门控运行两份匿名 judge-cases；完成后只读封存。
node '<skill-directory>/scripts/compare-text-judgments.mjs' seal --config '<experiment>/control/judge-config.json' --responses '<judge>/responses.json'
node '<skill-directory>/scripts/compare-text-judgments.mjs' reveal --config '<experiment>/control/judge-config.json'
```

匿名包保留完整原题和 A/B 原始答复，再附逐行证据表。评审输出 `cases` 数组；每题包含 `case_id`、`winner`（A／B／TIE）、`both_failed_gate`、`reason`、`confidence`，及各侧的 `gate`（PASS／FAIL／UNCERTAIN）、`task_accuracy`、`persona_fidelity`、`naturalness`、`hard_fact_issues`、`evidence`。本风格分支三个维度均用 1 至 5 整数，confidence 为 0 至 1。每侧 evidence 含 `turn`、`locator`、`criterion`、`analysis`；定位如 `A.T2.L0003`，绑定当前题、匿名侧和轮次。每侧至少一条实际回答证据，多轮题覆盖至少两个不同 turn，用于判断整段来回，不按证据数量、行数或口头禅加分，也不要求每轮有俏皮话。

程序从原回答按定位摘录整行，保存回答 SHA256 与 UTF-16 start／end 偏移。评审优先不抄 `quote`；若提供，必须与定位整行逐字相等。错题、错侧、错轮、无效定位或不准确引文都拒绝封存，保留原始评分和拒绝证据，不放宽校验或修补评审引文。`hard_fact_issues` 使用 `severity`（critical／minor／uncertain）、`turn`、`locator`、`explanation`；确属遗漏时允许 locator 为 null，但必须给本题冻结的 `requirement_id` 和说明，不能编造原句。FAIL gate 须有 critical 问题，PASS gate 不得有 critical；两侧都 FAIL 判 TIE，只有一侧 FAIL 而另一侧 PASS 时选 PASS 一侧。

原始 JSONL、stderr、exit、请求载荷、逐轮答复、thread ID、usage、哈希和请求检查均保留。不要直接相加可能跨 resume 累计的 usage。失败记录不删除、不改写为成功；未完成匿名交换评审与封存时，不称端到端盲测通过。

风格范围要分开记录：最终答复；实际用户可见的思路摘要、行动说明、进展、受阻与纠错。只将明确面向用户的公开摘要作为过程样例；事件名 `reasoning` 不能证明可见。原始事件带可见性、channel 或 phase 时原样保留；缺少这些元数据就写无法判定，不补造阶段，也不提取隐藏推理、加密推理或完整思维链。当前运行器聚合 `agent_message`，这不能单独证明真实过程风格。原生会话若保留 assistant `response_item` 的 `phase=final_answer`，可按实际字段统计最终答复；未出现 commentary 就记录本批未产生，channel／visibility 缺省则如实注明。该元数据审计不提取 reasoning 或加密推理，也不能代替真实工具执行期间的进展验证。

公开摘要的语义也可由固定版本、输出通道和源码映射证明，不能仅因事件名是 `reasoning` 就一律排除。CLI 0.162.1 的 [JSONL 转换](https://github.com/openai/codex/blob/092d3acd6bec3e3a14bdc7e7a2810ab628ab759d/codex-rs/exec/src/event_processor_with_jsonl_output.rs#L152-L160)只把 `ThreadItem::Reasoning.summary` 写入 `reasoning.text`；[核心映射](https://github.com/openai/codex/blob/092d3acd6bec3e3a14bdc7e7a2810ab628ab759d/codex-rs/core/src/event_mapping.rs#L201-L226)把 API `summary` 保留为 `summary_text`，与 `raw_content` 分开。未来采集应封存版本与代码依据，按原事件保留已证实公开的 `reasoning.text`／`summary_text` 及元数据；不读取 `content`、`raw_content`、`AgentReasoningRawContent`、`reasoning_text` 或 `encrypted_content` 来补样本。r3 第一组两侧各 17 个 stdout 中 `reasoning` 项均为 0；不能由零项推断原始推理内容或推理 token 使用情况。采集与评分分开记录：现有 runner 只聚合 `agent_message`，第一组未测公开摘要；后补采集不能回填第一组风格效果。

给定日志后的汇报题可以验证汇报文本，多轮纠正题可以验证改口；零工具文本对话不能验证真实工具执行期间的实时进展、应用体验或长对话压缩。没有实际事件或后端能力就写未验证。后续新增的过程提示补丁与本批冻结版本分开标记，未重跑前不能承接本批结论。核心正文与示范一起变化时，也不能把示范数量、长度与内容覆盖混为一个独立因果结论。

**验证记录（2026-10-15）**：本轮文本生成、实际零工具请求边界和两个匿名新会话已验证；严格评分封存因三处引用不逐字匹配而拒绝，整体端到端验收未通过。保留拒绝与全部原始记录，不放宽检查或改写评分。新增过程风格片段未纳入本批冻结版本，尚未实测。原 Promptfoo 权限后端未修好。

**新增验证记录（2026-10-15，r3 第一组）**：原 r3 协议已完成真实 CLI 双版本执行、逐轮零工具请求核验、两次匿名交换评审与严格评分封存，端到端链路通过。揭盲为 6 TIE、1 UNSTABLE，不能据此宣称新版风格或人格更优。该组结束时，移植的 `compare-text-judgments.mjs` 仅通过语法、合成证据和 config 状态目录隔离检查，尚未在移植路径运行模型。本批原生阶段记录仅见 final_answer，实际工具执行期间的进展风格仍未验证；原 Promptfoo 权限后端状态不变。

**移植版实测记录（2026-10-15，r3 第二、三组）**：使用移植版 `compare-text-judgments.mjs` 的后两组均完成真实 CLI 双版本执行、逐轮零工具请求核验、两次全新匿名交换评审与严格评分封存，portable 文本链路 PASS。第二组比较固定完整正文 614 与小改稿 b1fa，结果为 4 个稳定 TIE；第三组比较最小中文指令 39c07 与固定完整正文 614，结果也为 4 个稳定 TIE，均未证明候选更优。这不验证原 Promptfoo 工具 ACL 后端、真实宿主 SessionStart 投递、公开过程摘要或真实工具执行中的进展风格；原工具后端仍受阻。r3 三组测试预算已用满并关闭，已批准变体为空，剩余额度为 0。

## 工具任务与自主发现：原 Promptfoo／权限后端

本节保留原工具模式。它复用 [Promptfoo Codex SDK provider](https://www.promptfoo.dev/docs/providers/openai-codex-sdk/) 和批量执行器，权限探针、匿名映射、交换评审与揭盲由原脚本负责。参考了上游 [skill-comparison 样例](https://github.com/promptfoo/promptfoo/tree/main/examples/openai-codex-sdk/skill-comparison)，不复制其题目或代码问题命中率评分。纯文本分支成功不代表本节的 Windows 权限链路已修好；权限探针失败时仍停止。

### 运行要求

- Node.js ≥ 22.22.0。依赖固定为 Promptfoo 0.124.1、Codex SDK/CLI 0.162.1，完整依赖锁见 `scripts/package-lock.json`。启动时核对实际 CLI、SDK 和 Promptfoo 版本与声明一致，桌面应用升级不能代替测试专用运行时升级。
- 当前权限探针针对原生 Windows elevated sandbox。原有 Codex Windows 沙箱必须已完成设置；没有可靠访问边界时停止，其他平台需要对应的已验证后端。
- 原生 Windows 后端强制每次仅执行一个 CLI 任务，实际 `concurrency=1` 与请求值都写入计划。已有 elevated 沙箱账户会复用，重叠权限策略可能互相影响；批量仍由 Promptfoo 调度。需要真正并发的工具任务时使用独立容器或主机，不能仅加大线程池。
- 串行任务交接原生沙箱的权限状态文件，确保上一任务的拒读 ACL 能按下一任务策略正确更新。这里只交接系统权限缓存，不复制规则、认证、会话或答复；认证仍从 `authHome` 单独准备。
- 使用现有 Codex 登录或 API key。认证状态和沙箱账户缓存仅放在独立私有目录，并设置仅当前用户和 SYSTEM 可访问的 ACL；不放入仓库或可分享报告。私有目录默认 `E:/Codex/private/test-skill/`。
- 沙箱固定版本运行器的可执行文件使用 Windows 已设置的 `.sandbox-bin` 缓存，通过 junction 提供给各个 CODEX_HOME，并核验与 SDK 固定版本二进制的哈希一致。此缓存遵循 Windows 沙箱的原有启动权限位置；其余安装依赖、工作区与产物放在 E 盘。共享的只有运行器程序，不共享规则、会话、账号状态或测试结果。不能为启动运行器而开放整个私有认证目录。
- 运行器不继承个人 config.toml、Hooks、MCP 或已有会话。被测 Skill 之外的个人 Skill 显式禁用；外部应用任务需要另行准备授权夹具，不能把默认文本测试当作实际应用验收。

首次安装，默认依赖和 npm 缓存都在 E 盘：

```powershell
& '<skill-directory>/scripts/setup-runtime.ps1'
```

### 实验输入

主 Agent 在运行前生成独立 JSON spec，封存原创性审查、版本和判据。不要把测试题或答案加入被测规则，不向执行者发送 rubric。

| 字段 | 内容 |
| --- | --- |
| `targetKind` | `instructions` 或 `skill`。前者将冻结的正文放入独立 CODEX_HOME/AGENTS.md；后者复制完整 Skill 包到工作区 `.agents/skills/<skillName>/`。 |
| `before`、`after` | 改前／改后文件或 Skill 目录，相对路径基于 spec 所在目录；必须提供两版真实素材。 |
| `skillName` | Skill 模式必填，使用原本的 Skill 名称，两版保持相同。 |
| `model`、`reasoningEffort` | 明确固定，不能依赖随时变化的默认模型或配置。 |
| `cases` | 数组，每项有唯一 `id` 与 `turns`（按顺序投递的原始用户消息数组）。独立题用一条消息；连续对话用多条。 |
| `rubric` | 运行前固定的判据字符串数组，只给独立评审。判据以实际任务质量为准，不奖励规则关键词复述或笑话数量。 |
| `originality` | `reviewed: true` 和具体 `note`，说明原创场景、材料重合检查及回归题来源。脚本要求此记录；语义原创性仍由主 Agent 审查。 |
| `repeats`、`concurrency` | 正整数，默认请求 1、2；当前 Windows 后端实际并发固定为 1。效果判断使用适当重复和未见题，不把重复次数算成原创题数。 |
| `timeoutMs` | 每个模型 turn 的超时，默认 600000；超时会向 SDK 传递取消信号，保留失败记录。 |
| `authHome` | 现有 Codex 登录目录，默认当前用户 `.codex`；只用于准备认证和已有沙箱缓存。 |
| `sandboxStateHome` | 可选，失败后继续时指定最近一次原生沙箱的私有目录，用于交接权限缓存；不读取该目录的规则、认证或会话。默认从 `authHome` 开始，轮内自动串行交接。 |
| `privateRoot`、`workspaceRoot` | 可选目录，分别放认证／会话和独立工作区，默认都在 E 盘并按运行 UUID 分开。 |

先检查计划，不启动模型，也不创建试跑目录：

```powershell
node '<skill-directory>/scripts/run-compare.mjs' --spec '<experiment>/spec.json' --out '<new-run-directory>' --dry-run
```

原生 Windows elevated 后端优先使用一次提权启动入口：

```powershell
& '<skill-directory>/scripts/start-compare.ps1' -Spec '<experiment>/spec.json' -OutputDirectory '<new-run-directory>'
```

Windows 在启动批次时仍可能要求一次 UAC 确认，控制进程以管理员身份运行，使后续系统沙箱初始化继承权限；执行者的命令仍受原有沙箱策略约束。已在管理员终端时直接启动，不再请求提权。入口打印状态路径，保留 stdout、stderr、进程 ID 和退出码，不自动重试。全局 `approval_policy=never` 不能代替 Windows UAC；入口不修改系统 UAC 策略。

仅验证启动入口是否获得管理员令牌，不启动 Codex 对话：

```powershell
& '<skill-directory>/scripts/start-compare.ps1' -VerifyElevation
```

已有合适权限的终端也可以直接运行：

```powershell
node '<skill-directory>/scripts/run-compare.mjs' --spec '<experiment>/spec.json' --out '<new-run-directory>'
```

如使用其他 E 盘运行时目录，添加 `--runtime '<runtime-directory>'`。输出目录必须不存在；失败后查明原因，另开新目录，原始记录保留。不要仅因观察超时就重启仍在运行的进程。

首次运行先在独立中性会话中通过 `app-server model/list` 查询当前登录与固定 CLI 的模型目录，检查指定模型及推理档位；缺失就停止，不自动换模型。目录检查通过后再完成一次最小真实对话，成功才进入两版执行和匿名评审。目录可见不能代替实际请求成功。

主 Agent 在首轮启动前记录用户指定的最大尝试次数和已用次数；一次运行器实际启动即计一轮，包括在预检阶段失败的运行。普通静态检查不算运行轮次。达到上限后汇总证据并停止，不能自动重置计数或换目录绕过上限；用户明确要求继续时另记新一轮预算。

### 隔离、评审与证据

1. 每次启动 CLI 前，用同一原生沙箱权限策略运行探针：本题公开素材可读，控制目录、另一执行者工作区及私有会话目录中的已存在 canary 不可读。报告父目录禁止读取，其他轮次的工作区及私有目录逐一禁止读取；不对当前工作区的父目录施加会阻断进程启动的拒读 ACL。探针失败时不启动模型；不能提升权限绕过拒绝。
2. Promptfoo 执行每题每次重复的独立试跑，关闭输出缓存。连续对话在本题自己的 provider／thread 内逐轮执行；独立题之间禁止复用会话。不同测试共用提示模板也不会使历史混合。
3. 评分程序只发送原始用户对话、rubric 和编号 A/B 的实际回复。版本映射、源规则、路径、会话 ID、修改理由和其他评分均留在控制目录，评审收到固定中性规则，不加载被测风格。
4. 每一对答复用两位全新评审做相反顺序的比较，允许 `A`、`B`、`TIE`。判分封存后再揭盲；两顺序结论不同标记 `UNSTABLE`，不能只保留有利的一边。
5. 主 Agent 本人检查实际回复与任务效果，不把目录、文件存在、加载摘要或评分 JSON 完整等同于真实能力提升。Skill 使用元数据由命令记录启发式推断，缺少明确读取记录时不宣称自主发现。

输出证据：

- `controller/spec.json`、`manifest.json`：封存的题面、判据、版本快照摘要和实际运行时版本。
- `controller/model-preflight.json`、`connectivity-probe.json`：固定 CLI 返回的模型目录和中性最小对话。预检失败保留 `preflight-error.json`，不得生成成功报告；中性连接会话独立计数，不算原创题或盲评样本。
- `records/<random-id>/isolation-probe.json`、`load-evidence.json`：权限探针与本次配置；摘要和预设路径不能单独证明模型使用规则，需结合实际会话记录检查。
- `records/<random-id>/turn-N.json`、`conversation.json`：真实逐轮答复、调用元数据、token usage 和会话 ID。
- `records/<random-id>/anonymous-input.json`：评审实际收到的匿名材料。
- `controller/judgments.locked.json`：揭盲前封存的判分。
- `report.json`、`comparison.md`：判分锁定后的映射、位置一致性和完整实际配对回复。
- `manual-comparison/index.html`、`comparison-data.json`、`prompt-changes.diff`：两版执行完成后自动生成的离线说明页，包含实际提示词变化、完整两版正文、逐行差异及同题原始回答。左列固定修改前，右列固定修改后；主 Agent 可补充变化说明与本批实际观察，不让用户承担评分工作。此页在自动评审前准备，位于模型不可读的输出目录；独立评审失败仍保留，不覆盖评分。格式和仅从已有记录生成的命令见 [改动与回答对照页](manual-comparison.md)。

控制目录是程序侧审计材料，不能挂载为模型可读素材。认证与沙箱账户数据只在单独的私有目录中，分享报告时不带该目录。主 Agent review 结论另存，不覆盖原始匿名判分。

### 判定范围

执行隔离和评审版本匿名是两项独立检查。协调者知道版本，最终人工／主 Agent 复核不属于盲评；匿名第一轮评分才属于独立盲评。链路试跑可证明真实 CLI、权限拒绝、会话独立、匿名输入和评分锁定的运行行为；少量题和少量生成不能证明统计显著性、长期稳定或整个 Skill 在真实工程中的有效性。
