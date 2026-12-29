---
name: gof-design-patterns
description: |
  GoF 设计模式总表与路由入口。面对设计模式选型、复杂实现前的结构反思、重构目标或 框架协作分析时，先判定是否存在独立变化；再按对象创建、对象结构或对象行为路由。 不因代码行数或“看起来复杂”自动引入模式。
metadata:
  cangjie.generated-by: cangjie-tools v2.5.0
  cangjie.variant: router
  cangjie.bundle-id: bundle.gof-design-patterns
  cangjie.capability-count: 9
  cangjie.entrypoint-count: 1
---
# 设计模式：可复用面向对象软件的基础 — 来源路由入口（compact pack）

## 触发与不触发

**适用**：与本书能力域相关的咨询与任务（见下方路由表的意图列）。
**不适用**：
- 直接移植 C++ 或 Smalltalk 示例代码。
- 用模式替代领域建模、性能测量、并发模型或生命周期设计。

## 核心原则（常驻速览，概览类问题读到这里即可回答）

1. 先写清问题、解决结构和效果，再讨论模式名。
2. 只为可独立变化的部分建立抽象，保留无模式基线。
3. 用意图、适用性和代价区分相似结构，而不按类图相似度套用。
4. 同时检查编译时类关系和运行时对象协作。

## 能力路由（先读本表，按意图加载 1 张能力卡）

| 用户意图 | 先读 | 补读/备注 |
|---|---|---|
| 记录设计决策；审查模式方案；比较模式代价 | references/capabilities/decision-record.md | references/capabilities/change-driven-selection.md、references/capabilities/pattern-comparison.md、references/capabilities/refactoring-vocabulary.md |
| 选择设计模式；判断是否过度设计；评估复杂代码；制定重构目标 | references/capabilities/change-driven-selection.md | references/capabilities/decision-record.md、references/capabilities/interface-composition.md、references/capabilities/pattern-comparison.md |
| 选择继承或组合；设计可替换实现；降低耦合 | references/capabilities/interface-composition.md | references/capabilities/change-driven-selection.md、references/capabilities/runtime-structure.md、references/capabilities/gof-structural-patterns.md、references/capabilities/gof-behavioral-patterns.md |
| 分析运行时协作；排查通知问题；阅读遗留框架 | references/capabilities/runtime-structure.md | references/capabilities/interface-composition.md、references/capabilities/gof-behavioral-patterns.md、references/capabilities/refactoring-vocabulary.md |
| 选择工厂模式；设计对象创建；配置产品族；构建复杂对象 | references/capabilities/gof-creational-patterns.md | 已收口至本包（原独立顶层 Skill 已合并），直接读取本卡；可补读 references/capabilities/pattern-comparison.md |
| 选择适配器或桥接；设计对象组合；设计包装层；设计子系统边界 | references/capabilities/gof-structural-patterns.md | 已收口至本包（原独立顶层 Skill 已合并），直接读取本卡；可补读 references/capabilities/pattern-comparison.md |
| 选择策略或状态；设计事件通知；设计命令和撤销；解耦对象协作 | references/capabilities/gof-behavioral-patterns.md | 已收口至本包（原独立顶层 Skill 已合并），直接读取本卡；可补读 references/capabilities/pattern-comparison.md |
| 比较设计模式；区分适配器和桥接；区分装饰器和代理；区分策略和状态 | references/capabilities/pattern-comparison.md | references/capabilities/change-driven-selection.md、references/capabilities/gof-creational-patterns.md、references/capabilities/gof-structural-patterns.md、references/capabilities/gof-behavioral-patterns.md |
| 阅读遗留框架；制定重构计划；编写设计说明 | references/capabilities/refactoring-vocabulary.md | references/capabilities/decision-record.md、references/capabilities/change-driven-selection.md、references/capabilities/runtime-structure.md |

**非能力类查询**：
- 书名/作者/章节/整书概览 → references/overview.md
- 术语解释 → references/glossary.md
- 决策规则速查（不需要原文依据时） → references/cheatsheet.md
- 完整意图与关键词索引（本表未覆盖的意图先查这里） → references/capability-index.md

## 加载规则

- 每次任务先读本文件，再按路由表加载 **1** 张能力卡；任务明确跨域时最多加载 2 张。
- 概览/书名类问题不加载能力卡，用「核心原则」与 overview.md 回答。
- 路由表与 capability-index.md 都无法命中的意图，明确告知超出本书范围，不要硬套。

## 边界与判停

- 没有第二个独立变化或直接实现未产生级联修改。
- 语言、框架或现有库已经以更小机制表达相同意图。
