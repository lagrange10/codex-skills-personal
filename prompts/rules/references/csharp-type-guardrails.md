# C# 9.0 无垫片防错护栏参考（Unity 2022.3 原生版）

本参考配套 [coding-style.md](../coding-style.md)，用于在 **Unity 2022.3 + C# 9.0 + `netstandard2.1`** 环境下，不引入 `IsExternalInit` 垫片（规避多 `.asmdef` 冲突及部分 IL 热修注入工具对 `modreq` 修饰符的兼容风险），直接用原生 C# 9.0 类型系统拦截 AI 与人类的四类高频失误：状态切换漏清理、派生缓存不同步、成对数据半清理/加字段漏改、同类型参数串台。

---

## 1. 载体三分法：管家、封条盒、橡皮筋

| 角色 | 原生 C# 9.0 载体 | 职责 | 边界 |
| :--- | :--- | :--- | :--- |
| 干活的管家 | 普通 `class`（Controller / Manager / Model） | 生命周期、事件入口、流程调度 | 不平铺相互牵扯的零散状态字段，把状态收口到单一 `State` 或共享 Model |
| 贴封条的数据盒 | `readonly struct`（优先）/ 只读 `sealed class` | 跨方法、跨类传递的快照、状态、配置、显示包 | 全参构造 + 只读 `get;` 属性；需要按值比相等或省 GC 时优先 `readonly struct : IEquatable<T>` |
| 临时橡皮筋 | 具名元组 `(bool canClaimAny, bool canDeleteAny)` | 临时打包多值 | **只准在方法内部或 `private` 辅助函数内使用，禁止跨类暴露**（元组按位置解构，跨文件写反不报错） |

---

## 2. 专用信封：互斥阶段 + 专属数据绑定

**适用门槛（防过度封装）**：
- 纯阶段且各阶段无专属数据 → 继续用普通 `enum`。
- 彼此独立的状态开关（如静音、震动）→ 继续用各自 `bool`。
- **互斥阶段且至少一个阶段持有专属数据或回调** → 拆成私有嵌套状态类，空状态使用静态单例（零 GC），读取集中在一个 `switch` 函数内：

```csharp
private abstract class MailViewState { }

private sealed class LoadingState : MailViewState
{
    public static readonly LoadingState Instance = new LoadingState();
    private LoadingState() { }
}

private sealed class EmptyState : MailViewState
{
    public static readonly EmptyState Instance = new EmptyState();
    private EmptyState() { }
}

private sealed class ContentState : MailViewState
{
    public ulong SelectedMailId { get; }
    public ContentState(ulong selectedMailId) { SelectedMailId = selectedMailId; }
}
```

读取与校验使用 C# 9.0 原生类型模式匹配：
- 集中展示：`switch (m_State) { case LoadingState _: ... case ContentState content: ... }`
- 前置门禁：`if (m_State is not ContentState content) return;`

---

## 3. 派生值现算 + 务实更新策略

1. **派生状态必须现算**：能从主状态/主列表直接推导的值（如按钮主动作 `Claim`/`Delete`、红点、批量按钮可用性），不存冗余缓存字段，用私有函数（需要返回多值时配具名元组）现算。
2. **状态切换整包换信封**：跨阶段切换直接替换整个状态实例，旧阶段数据与回调物理消失。
3. **同态局部更新不教条**：
   - 2~4 字段的小快照直接 `new` 新 `readonly struct` 替换；
   - 字段多的大业务列表与共享数据，继续走既有 **Model 原地更新 + `PropId` 通知 UI**，不手写一堆单行 `WithXxx()` 包装方法，也不为了形式整表深拷贝。

---

## 4. 唯一全参构造防半成品（顶替 `required` + `init`）

成对出现的数据、配置包、调度计划不要拆成散装字段，也不要用 `out` 参数串传；收进**只有全参构造 + 只读 `get;` 属性**的 `readonly struct`：

```csharp
internal readonly struct RemainingTimeDisplay : IEquatable<RemainingTimeDisplay>
{
    public string LocKey { get; }
    public long Value { get; }
    public long NextChangeDelaySeconds { get; }

    public RemainingTimeDisplay(string locKey, long value, long nextChangeDelaySeconds)
    {
        LocKey = locKey;
        Value = value;
        NextChangeDelaySeconds = nextChangeDelaySeconds;
    }

    public bool HasSameText(RemainingTimeDisplay other) =>
        LocKey == other.LocKey && Value == other.Value;

    public bool Equals(RemainingTimeDisplay other) =>
        LocKey == other.LocKey &&
        Value == other.Value &&
        NextChangeDelaySeconds == other.NextChangeDelaySeconds;
}
```

- 缺失态用可空值类型 `RemainingTimeDisplay?` 或 `long?` 表达，禁止用 `long.MaxValue` / `0` / 只清其中一个字段等魔法值约定。
- 后续新增字段加进唯一构造函数，全项目漏传调用点编译期自动爆红。

---

## 5. 高危多同类型参数接口的强类型包装（宁缺毋滥）

无 `readonly record struct` 语法糖时，手写 `readonly struct XxxId : IEquatable<XxxId>` 约需 15 行样板，因此提高门槛：
- **单处局部接口**：同类型基础参数超过 3 个且易混淆时，优先打包成全参 `readonly struct` 参数包，不为单个函数单独造 ID 壳子。
- **跨模块高频复用且反复并排的核心领域 ID**：值得定义共享 `readonly struct` 名牌。

---

## 6. 进阶两招（读写边界与入口洗菜）

1. **玻璃橱窗（Model 集合对外只读）**：
   - 共享 Model 的集合字段对外暴露 `IReadOnlyList<T>`，禁止直接暴露 `List<T>`，防止 UI 绕过 `PropId` 偷偷 `Sort` / `RemoveAll`。
   - 中低频 UI 可直接 `foreach`；高频热路径遍历 `IReadOnlyList<T>` 使用 `for (int i = 0; i < list.Count; i++)` 避免接口枚举器装箱 GC。
2. **厨房门口洗菜（入口归一化）**：
   - 协议回包和配置在 Model 入口一次性洗净（过滤无效项、空列表兜底为零分配的 `Array.Empty<T>()`、字符串/边界值归一化）；下游 UI 信任 Model 保证，不再层层重复判空。
   - **反过度封装底线**：不强迫把每个生成的 Protobuf 结构都复制成一套新的重复 DTO；优先在 Model 入口就地清洗，或通过 Model 只读查询入口统一保证非空。

---

## 7. 热路径豁免区

以下路径**不适用**不可变对象分配或集合重建，继续严格遵循原地修改、结构体、对象池与确定性规则：
- 每帧高频调用（`Update`、动画、渲染驱动）；
- 局内玩法、战斗、帧同步与热更逻辑层（遵守项目定点数、确定性随机数、不依赖 `Dictionary` 遍历顺序及对象池复用铁律）。
