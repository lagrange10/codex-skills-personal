---
name: gof-creational-patterns
description: |
  当对象类型、产品族、构建步骤、运行时配置、复制模板或实例数量会变化时，比较 Factory Method、 Abstract Factory、Builder、Prototype、Singleton 与直接构造的代价。不要用它处理既有接口兼容、 对象包装或请求/算法协作；没有独立创建变化时保持直接构造。
metadata:
  cangjie.generated-by: cangjie-tools v2.5.0
  cangjie.capability-id: cap.gof-design-patterns.creational-selection
  cangjie.capability-revision: 1
  cangjie.bundle-id: bundle.gof-design-patterns
  cangjie.source-title: 设计模式：可复用面向对象软件的基础
  cangjie.tags: creational, factory, construction
---
# 创建型模式选型

## R - 原文

> “创建型模式抽象了实例化过程。它们帮助一个系统独立于如何创建、组合和表示它的那些对象。”
>
> — 第 3 章“创建型模式”，PDF 65 页

## I - 方法论骨架

创建问题要先分辨变化的粒度。需要一组彼此一致的产品，用 Abstract Factory；同一构建过程要
得到不同表示，用 Builder；基类知道流程而子类决定某一种产品，用 Factory Method；运行时由
样板对象决定类型或需要复制已配置对象，用 Prototype；真正需要唯一受控访问点才考虑 Singleton。
它们都隔离具体类，但代价和适用性不同。没有产品变化、组装协议或唯一性约束时，直接构造最小。

## A1 - 书中的应用

### 迷宫的多种创建方式

- **问题**: 同一迷宫游戏需要普通、带魔法房间、带炸弹房间等不同组件组合。
- **方法论的使用**: 作者用 Factory Method、Abstract Factory、Builder 和 Prototype 分别配置迷宫。
- **结论**: 不应把“创建对象”一概叫工厂，取决于变化是产品族、构建协议、子类还是原型。
- **结果**: 客户依赖抽象组件，具体迷宫可替换。

### 绘图编辑器的 GraphicTool

- **问题**: 工具需要创建多种图元。
- **方法论的使用**: 作者比较 Factory Method、Abstract Factory、Prototype。
- **结论**: 仅为每个产品增加一个空子类会造成类数量膨胀；已有原型时复制更合适。
- **结果**: Prototype 可同时支持 Duplicate，不只服务创建。

## A2 - 触发场景

### 用户会在什么情境下需要这个 Skill？

1. 对象类型、产品族或运行时配置会变，客户不应直接 `new` 具体类。
2. 复杂对象有固定构建步骤但会产生多种表示。
3. 需要从模板/编辑状态复制对象，或确有全局唯一访问约束。

### 语言信号

- “这个对象以后会有多种实现/皮肤/平台版本。”
- “构建过程一样，但最终结构不同。”
- “该用 factory、builder、prototype 还是 singleton？”

### 与相邻 Skill 的区分

- 与结构型 Skill 不同：本 Skill 解决对象如何产生和配置，不解决已有接口如何包装或协同。
- 与行为型 Skill 不同：算法、状态和事件变化不是创建问题。

## E - 可执行步骤

1. **列出创建变化**：区分单产品、相关产品族、组装步骤、样板复制和唯一访问。
   - 完成标准：每项变化能对应一个具体客户或配置来源。
2. **建立直接构造基线**：说明直接构造会把哪些具体类或组装顺序扩散给客户。
   - 判停条件：没有变化或只有一个固定构造点，保留直接构造。
   - 回答要求：即使最终选择创建型模式，也明确写出“直接构造”作为最小基线，以及它为何不足。
3. **选择最小机制**：子类决定单产品选 Factory Method；产品族选 Abstract Factory；构造协议选 Builder；样板运行时可变选 Prototype；唯一性约束选 Singleton。
   - 完成标准：选择理由包含一个未选方案及其不适用原因。
4. **验证扩展成本**：新增产品、产品族或表示时只改预定扩展点；检查测试桩与生命周期。
   - 完成标准：新增一种目标变化不要求修改无关客户。

## B - 边界

- 不为单一、稳定的构造创建工厂层；这只转移复杂度。
- Singleton 不是“方便的全局变量”：它有初始化顺序、隐式依赖、测试隔离和多实例扩展风险。
- Abstract Factory 若产品族经常增加新产品类型，接口会僵化；Builder 也会增加协议与对象数。
- 若核心困难是接口不兼容、平台实现分离或职责叠加，改用结构型 Skill。

## 相关能力

- depends-on: `change-driven-selection`
- composes-with: `interface-composition`、`pattern-comparison`
- contrasts-with: `gof-structural-patterns`
