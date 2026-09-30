---
name: test-skill
description: 测试、复测或评估 Skill 和 Agent 工作流规则的实际效果。用户说“Skill 更新后测试”“复测 Skill 效果”“验证工作流改动”“盲测”或“benchmark”时使用。
license: Apache-2.0
---

# Test Skill

本 Skill 是 [Anthropic skill-creator](https://github.com/anthropics/skills/blob/8a1541c4a3ffa5a20a5a91de0dcf3f0bab1d1ef4/skills/skill-creator/SKILL.md) 评测流程的 Codex 入口。上游文件按固定 commit 原样保存在 references/upstream/，未改写；版权与许可见 LICENSE.txt。

## 读取顺序

1. 阅读 [上游 skill-creator 原文](references/upstream/skill-creator-original.md)中的 Running and evaluating test cases、Improving the skill、Advanced: Blind comparison。创建、打包 Skill 等其他章节仅在用户要求时读取。
2. 评分时阅读[上游 grader 原文](references/upstream/grader.md)；分析多轮结果时阅读[上游 analyzer 原文](references/upstream/analyzer.md)；比较两个版本时再阅读[上游 comparator 原文](references/upstream/comparator.md)。需要兼容上游 JSON 时参考[原始 schema](references/upstream/schemas.md)。
3. 阅读 [Codex 适配差异](references/evaluation.md)。仅在列出的冲突处以适配差异为准；其余沿用上游流程，不凭记忆重述上游步骤。

## 任务边界

先确定用户原始任务、被测 Skill 版本和必要素材。Skill 的触发、执行步骤、工具路由或输出行为变化时，按上游流程做全新执行；只有评分解释变化且原始证据完整时，才按适配差异重判旧证据。格式、引用或多平台一致性等静态检查不能代替行为评测。

主 Agent 为旧版和新版分别准备隔离工作区，同时派发同一真实任务给两个全新子 Agent。执行 Agent 只接收任务，依靠正常机制自行发现 Skill，也不能访问对方工作区或结果。两边结束后，主 Agent 才收集证据，分别评判 Skill 发现与任务效果。具体隔离和评分规则见 [Codex 适配差异](references/evaluation.md)；未实际运行时不声称已验证。
