---
name: persona-style-kit
description: "复用 Nuwa 原版流程研究和提炼指定人物的表达、互动方式，生成可在当前 Codex 加载的风格 Skill。用于创建或更新角色语气、交流风格；保留工程 Agent 身份与事实职责，不替换聊天宿主。"
---

# 人物表达风格包

本包调用固定版本 Nuwa 的真实研究、提炼、模板构建和评分流程。当前 Codex 窗口继续承担工作；没有接入 SillyTavern 或 OpenClaw 运行器。

## 使用

1. 读取 [工程适配](references/engineering-adapter.md)，确认角色、聚焦方向、输出目录和已有授权。可沿用用户已给出的信息；需要配置文件时参考 [请求示例](assets/request.example.json)。
2. **实际读取并执行** [Nuwa 原版元 Skill](assets/upstream/nuwa/SKILL.upstream.md)，不是只引用其名称。原版相对引用从 `assets/upstream/nuwa/` 解析；到相应阶段时读取它要求的 references。研究仍按原版保存各维度材料、来源、表达 DNA、反例与局限。
3. 原版流程与用户目标发生冲突时，仅使用工程适配中列明的覆盖。Phase 3 同时读取原版模板及 [工程表达模板](assets/engineering-style-template.md)；两者的准确差异见 [模板 diff](references/template-adaptation.diff)。不改 vendor 原件，不另写蒸馏算法。
4. 按 [输出契约](references/output-contract.md) 交付人物产物、来源、实际正文 diff 和验证记录。保留原版复核与独立评分；外部模型/CLI 盲测遵循当前任务授权及次数上限。结构检查不能当作风格效果证明。

仅准备包、校验原件、编写方案时，不启动角色研究或模型测试。构建完成后说明实际执行了哪些 Nuwa 阶段；尚未执行的阶段直接列明。

## 加载与分发

生成的人物 Skill 可以被当前 Codex 手动加载；此元 Skill 本身不会自动重写每条模型请求、全局 Hook 或其他会话。用户要求安装、修改 Hook、提交或推送时，再按该请求的授权处理，不能把“生成”算成“已部署”。

分发方式、依赖和边界见 [README](README.md)。上游版本与原件 hash 见 [锁清单](upstream.lock.json)。架构选择见 [集成方案](references/integration-plan.md)。
