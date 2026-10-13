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

版本对比默认由主 Agent 协调并本人 review；子 Agent 1 测修改前基线，子 Agent 2 测修改后版本，两者均从无既有对话开始。先封存旧版、原创测试题与验收标准，再修改被测版本；两边执行相同题目。测试题不得复述被测提示词的示例、换词套用其情境，或直接提示预期风格与答案。执行 Agent 不接收评分标准、修改理由或另一边的结果。

Skill 效果测试优先依靠正常发现机制；AGENTS.md 等原地规则修改可先完成改前测试，再启动全新 Agent 做改后测试，保存实际加载版本证据。主 Agent 收集实际产物后 review，区分规则加载、任务效果与主观偏好。具体原创性检查、调度和隔离限制见 [Codex 适配差异](references/evaluation.md)；未实际运行时不声称已验证。
