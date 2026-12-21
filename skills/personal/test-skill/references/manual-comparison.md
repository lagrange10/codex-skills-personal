# 改动与回答对照页

双版本测试默认交付一个离线 HTML，让用户知道“本次提示词改了什么，以及同一个问题在修改前后怎么回答”。先解释变化，再提供完整提示词和逐行差异，最后并排展示原题与真实回答。左侧固定修改前，右侧固定修改后。报告供用户了解结果，不要求用户评分或记录偏好；不总结、改写或截断原始回答。

## 从已有 CLI 记录生成

```powershell
node '<skill-directory>/scripts/render-comparison.mjs' --run '<run-directory>' --output '<run-directory>/manual-comparison/index.html'
```

读取封存 spec、manifest、version-mapping、execution-promptfoo 和 pair-mapping，根据 jobId 对齐题目、版本、重复次数，再和原始 conversation.json 核对。页面固定按 before／after 排列，不改变独立评审的原始随机映射。改动正文来自实际使用的版本快照；Skill 包展示两版 SKILL.md 入口，其他包文件的变动另作说明。缺少答复标为“此侧尚无成功答复”，不推测或补写。早期失败且尚无执行汇总时不能凭空生成比较结果。

运行器在两版执行完成、映射封存后自动调用生成器，再进入独立评审。对照页保存在模型不可读的输出目录，不成为评审输入。原有运行记录也可独立生成，不调用模型、不触发权限初始化、不消耗重试预算。只改显示方式时重新生成 HTML，不能为了报告版式重跑对话。

## 页面操作

- 页首展示本次变化说明，可以展开完整两版提示词和红删绿增的逐行差异。没有快照就明示缺失，不猜测规则改动。
- 主 Agent 补充“从这批回答里看到的变化”，以原文具体细节为依据；区分提示词意图与实际效果，不把小样本的阅读判断说成统计结论。
- 默认先显示每题第 1 次样本；可切换第 2 次或全部，不删去其他真实重复。每轮共用题面，修改前／修改后并排；窄屏上下排列。
- 筛选题目与样本、搜索原题及完整回答，支持原始 Markdown。无版本隐藏、评分按钮或偏好表单。
- HTML 内嵌完整数据，可离线单独打开。原始答复链接仅在原机可用；报告包含被测提示词正文，分享前由用户按素材范围决定，不包含认证或私有会话目录。

此页是透明的改动说明与结果对照，不能声称属于访问隔离的独立盲评。页面注明自动评审是否完成，不把已有答复或主 Agent 的观察冒充盲评通过。

主 Agent 可用 --notes 传入仅用于报告的中文说明 JSON：title 为可选标题，takeaway 为简短的本批效果结论，changeSummary 为本次变化说明数组，observations 为基于实际回答的观察数组。说明不成为执行者或评审的输入，不替换原题、原文或快照：

```powershell
node '<skill-directory>/scripts/render-comparison.mjs' --run '<run-directory>' --notes '<report-notes.json>' --output '<run-directory>/manual-comparison/index.html'
```

## 其他后端或重新排版

可以传入同一数据格式的 UTF-8 JSON：

```powershell
node '<skill-directory>/scripts/render-comparison.mjs' --input '<comparison-data.json>' --output '<index.html>'
```

| 字段 | 内容 |
| --- | --- |
| `schemaVersion` | 当前为 1。 |
| `id`、`title` | 稳定实验 ID 与显示标题。 |
| `model`、`statusNote`、`judgingComplete` | 实际模型、有效结论说明、独立评分是否完成；没有评分证据时保持 false。 |
| `pairs` | 有序对照数组，每项包含唯一 id、caseId、title、repetition（从 1 开始）、questions 和两份 answers。 |
| `questions` | 按原顺序排列的原始用户消息数组。 |
| `answers` | 每侧 version 为 before 或 after，status 为 completed 或 missing；turns 保存逐轮原始答复，completed 时须与问题数量一致。可用 sourceHref 链接实际存在的本地原始文件。 |
| `prompts` | before／after 各有实际正文 text 和可选本地 sourceHref；diff 由生成器按正文重新计算。 |
| `changeSummary`、`observations` | 主 Agent 的变化说明与实际观察，字符串数组。明确标注阅读判断，不冒充自动评分。 |

JSON 和 HTML 都保留；后续改数据源再重建。原始答复必须来自执行记录，维护者负责来源证据。将输入文本作为数据处理，HTML 标签不执行，页面不请求外部资源。

## 交付检查

核对提示词原文、逐行差异、变化说明、显示组数、原题、左右版本与原始回答及重复次数；检查搜索与筛选、原始 Markdown、完整正文展开、数据下载和窄屏布局。已有评分与原始执行文件不得改变。浏览器视觉检查不等于新增模型能力测试。
