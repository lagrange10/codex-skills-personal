---
name: gof-structural-patterns
description: |
  当既有接口不兼容、抽象和实现将独立演化、对象需要递归组合、动态加职责、划出子系统入口、共享细粒度对象或控制访问时使用。 按 Adapter、Bridge、Composite、Decorator、Facade、Flyweight、Proxy 的意图选型；不要把所有包装层叫 Proxy， 也不要处理对象创建或算法/状态变化。
metadata:
  cangjie.generated-by: cangjie-tools v2.5.0
  cangjie.capability-id: cap.gof-design-patterns.structural-selection
  cangjie.capability-revision: 1
  cangjie.bundle-id: bundle.gof-design-patterns
  cangjie.source-title: 设计模式：可复用面向对象软件的基础
  cangjie.tags: structural, adapter, decorator, proxy
---
# 结构型模式选型

## R - 原文

> “结构型模式涉及到如何组合类和对象以获得更大的结构。”
>
> — 第 4 章“结构型模式”，PDF 102 页

## I - 方法论骨架

先拒绝“再包一层”的模糊说法。事后让两个既有接口协同是 Adapter；预见抽象和实现各自演化是
Bridge；统一处理部分和整体是 Composite；动态追加职责是 Decorator；给子系统定义简化入口是
Facade；大量无上下文状态的小对象才是 Flyweight；控制、延迟、远程或保护访问是 Proxy。它们可能
都有转发关系，但必须按引入时机、稳定接口、是否改变职责和访问边界做选择。

## A1 - 书中的应用

### 文档格式转换与平台窗口

- **问题**: 已有类库接口不兼容，或窗口抽象需支持多个平台实现。
- **方法论的使用**: 作者以 Adapter 连接独立接口，以 Bridge 分离 Window 与 WindowImp。
- **结论**: 事后修补不兼容与设计前预留双轴演化不是同一问题。
- **结果**: 前者避免重写旧类，后者让抽象接口长期稳定。

### UI 组件与代理对象

- **问题**: 组件要组成树、附加滚动/边框，或延迟加载昂贵对象。
- **方法论的使用**: Composite 表示部分整体；Decorator 叠加职责；Proxy 控制访问。
- **结论**: 结构相似不代表意图相同。
- **结果**: 可递归组合、动态扩展或按需加载，且边界可解释。

## A2 - 触发场景

### 用户会在什么情境下需要这个 Skill？

1. 要让新旧或第三方接口协作，或对外隐藏一组复杂子系统。
2. 抽象与平台/后端实现可能独立演化。
3. 要组合对象树、动态添加职责、共享细粒度对象或受控访问昂贵资源。

### 语言信号

- “Adapter、Bridge、Facade、Proxy 哪个合适？”
- “给对象包一层以加日志/权限/延迟加载。”
- “部分和整体要用同一套接口处理。”

### 与相邻 Skill 的区分

- 与创建型 Skill 不同：本 Skill 不决定对象从哪种工厂/原型产生。
- 与行为型 Skill 不同：本 Skill 不把算法、状态或请求流作为主要变化对象。

## E - 可执行步骤

1. **描述结构性问题**：确定是接口不兼容、双轴演化、树形整体、职责叠加、子系统入口、共享还是访问控制。
   - 完成标准：只能选出一个主要意图，其他意图列为次要组合。
2. **检查引入时机和接口承诺**：事后协同选 Adapter；设计前双轴变化选 Bridge；Facade 定义新入口而非复用旧接口。
   - 完成标准：明确客户最终依赖的是新接口、旧接口还是同一接口。
3. **选择模式并说明反例**：Decorator 加职责、Proxy 控访问、Composite 表示整体、Flyweight 共享无上下文状态。
   - 完成标准：给出至少一个相似但不选的模式与原因。
4. **验证边界**：新增实现、职责、子对象或访问策略只影响预期位置；检查对象身份、顺序、资源和生命周期。
   - 完成标准：客户代码不需要知道被封装细节。

## B - 边界

- Adapter 不承诺未来双轴演化；不要把补丁式兼容误画成 Bridge。
- Decorator 不等于 Proxy：前者补功能，后者控制访问；Facade 也不是 Adapter。
- Flyweight 只适用于可抽出上下文状态的细粒度对象，错误共享会污染状态。
- 过深包装链会损害调试、性能与身份判断；Unity 对象生命周期和序列化需单独校验。

## 相关能力

- depends-on: `change-driven-selection`、`interface-composition`
- composes-with: `pattern-comparison`
- contrasts-with: `gof-creational-patterns`、`gof-behavioral-patterns`
