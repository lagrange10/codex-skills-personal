---
name: gof-behavioral-patterns
description: |
  当请求路由、可替换算法、状态迁移、未知订阅者通知、遍历、撤销、对象协调或稳定结构上的新增操作需要独立演化时使用。 比较 Chain of Responsibility、Command、Interpreter、Iterator、Mediator、Memento、Observer、State、Strategy、 Template Method、Visitor；不要用它解决对象创建、接口兼容或纯线性一次性流程。
metadata:
  cangjie.generated-by: cangjie-tools v2.5.0
  cangjie.capability-id: cap.gof-design-patterns.behavioral-selection
  cangjie.capability-revision: 1
  cangjie.bundle-id: bundle.gof-design-patterns
  cangjie.source-title: 设计模式：可复用面向对象软件的基础
  cangjie.tags: behavioral, observer, strategy, state
---
# 行为型模式选型

## R - 原文

> “行为模式涉及到算法和对象间职责的分配……将你的注意力从控制流转移到对象间的联系方式上来。”
>
> — 第 5 章“行为型模式”，PDF 158 页

## I - 方法论骨架

行为模式不是统一的“事件系统”。请求要经过未知处理者选职责链；请求需要排队、记录、撤销或参数化选 Command；
算法可替换选 Strategy；对象行为随内部状态改变选 State；固定算法骨架只开放局部步骤选 Template Method；未知观察者
要同步选 Observer；复杂多方通信选 Mediator；遍历隐藏聚合表示选 Iterator；保存恢复状态选 Memento；稳定元素结构上
频繁新增操作选 Visitor。先说清变化的是请求、算法、状态、订阅、遍历、快照还是操作，再选最小结构。

## A1 - 书中的应用

### MVC 的模型通知与控制器

- **问题**: 模型变化需刷新未知视图；视图输入响应又可替换。
- **方法论的使用**: 模型使用 Observer 通知视图，View 将响应委托给 Controller（Strategy）。
- **结论**: “通知变化”与“算法可替换”是两个不同的行为变化。
- **结果**: 增加视图或改变输入方式无需改模型。

### 编辑器的撤销与对象操作

- **问题**: 用户操作需要记录、撤销并在对象结构上执行。
- **方法论的使用**: 作者用 Command 表示请求，必要时以 Memento 保留恢复状态。
- **结论**: 命令对象的价值在请求生命周期，不是把每个方法再包一次。
- **结果**: 操作可以排队、记录和撤销。

## A2 - 触发场景

### 用户会在什么情境下需要这个 Skill？

1. 算法、状态、请求、订阅者或对象协作关系需要独立变化。
2. 需要撤销/重做、请求排队、遍历隐藏集合、对象间协调或新增遍历操作。
3. 控制流已经分散在大量条件分支、回调或互相引用中。

### 语言信号

- “Strategy 和 State 怎么选？”
- “事件通知、命令撤销、观察者要怎么设计？”
- “这些对象互相调用太乱了。”

### 与相邻 Skill 的区分

- 与创建型 Skill 不同：不是对象如何创建或配置。
- 与结构型 Skill 不同：不是接口兼容、包装层、部分整体或访问边界。

## E - 可执行步骤

1. **标记可变控制流**：把问题归为请求、算法、状态、订阅、遍历、快照、协调或新增操作。
   - 完成标准：能说出何时变化、谁发起、谁受影响。
2. **建立直接流程基线**：标出 `switch`、双向引用、回调链或全局事件在何处造成扩散。
   - 判停条件：流程固定、只有单一调用者且无独立变化，保持直接调用。
3. **按主要意图选型**：请求生命周期选 Command/职责链；算法选 Strategy/Template Method；状态选 State；未知订阅选 Observer；其余按聚合、协调、恢复与结构稳定性选择。
   - 完成标准：同时说明一个相邻模式为何不适用。
4. **验证运行时边界**：测试顺序、重入、订阅释放、状态迁移、撤销快照、迭代期间修改和性能。
   - 完成标准：控制流可用对象图和测试复现，不依赖隐式约定。

## B - 边界

- Observer 不适合要求严格事务顺序、订阅集合不受控或跨线程一致性的场景；需要明确事件语义。
- State 与 Strategy 都用组合，但前者由内部状态迁移主导，后者由客户选择算法；不要混为一谈。
- Visitor 依赖元素结构稳定；元素类型频繁新增时会把修改扩散到全部访问者。
- Memento 高频快照会带来存储成本；Mediator 可能成为新的上帝对象；职责链可能无人处理请求。

## 相关能力

- depends-on: `change-driven-selection`、`runtime-structure`
- composes-with: `pattern-comparison`
- contrasts-with: `gof-creational-patterns`、`gof-structural-patterns`
