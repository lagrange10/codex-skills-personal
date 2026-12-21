---
name: test-skill
description: 测试、复测或评估 Skill 和 Agent 工作流规则的实际效果。用户说“Skill 更新后测试”“复测 Skill 效果”“验证工作流改动”“盲测”或“benchmark”时使用。
license: Apache-2.0
---

# Test Skill

本 Skill 是 [Anthropic skill-creator](https://github.com/anthropics/skills/blob/8a1541c4a3ffa5a20a5a91de0dcf3f0bab1d1ef4/skills/skill-creator/SKILL.md) 评测流程的 Codex 入口。上游原文保存在 references/upstream/，保持字节不变；版权与许可见 LICENSE.txt。本入口只负责评测，默认沿用上游的执行、查看结果、收集反馈和迭代流程。

## 阅读顺序

1. 阅读[上游原文](references/upstream/skill-creator-original.md)中的 Running and evaluating test cases、Improving the skill；需要严格盲比时再读 Advanced: Blind comparison。
2. 阅读 [Codex 必要适配与特殊说明](references/evaluation.md)。仅在列出的环境差异和用户约定处作调整，其余沿用上游。
3. 评分、分析或盲比时，按需读取上游 [grader](references/upstream/grader.md)、[analyzer](references/upstream/analyzer.md)、[comparator](references/upstream/comparator.md)；需要兼容上游 JSON 时再查 [schema](references/upstream/schemas.md)。

## 运行与交付约定

- 先确定真实任务、被测版本与必要素材。对比使用同一任务和等价起点，各组按自己的 Skill 执行；共享材料和必要能力由主 Agent 按特殊说明设计。
- 每个新批次、候选变体或重跑，在首次实际请求前展示相对上次的关键 prompt 改动和完整 diff 链接，说明两版身份与全局提示词是否修改。原样重跑写明“新增修改 0”；已有授权继续有效，不新增审批。
- 遵守用户指定的尝试次数；实际启动及预检失败计入，达到上限后停止并汇总，不自行重置预算。
- 保存实际任务、使用的版本、执行记录和原始产物。静态检查、规则注入、Skill 自主发现和真实任务完成分别按证据说明；未运行或受阻的部分如实标明。
- 两版已有真实输出后，默认交付离线 HTML，展示本次改动、完整两版提示词及逐行差异，以及同题原始结果；主 Agent 说明实际观察，不要求用户承担评分。已有生成工具与数据格式见[改动与回答对照页](references/manual-comparison.md)，需要时再读。用户明确要求检查时，完成已授权动作后在当前对话收集反馈。
