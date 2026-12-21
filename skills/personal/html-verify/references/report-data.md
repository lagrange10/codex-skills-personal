# 旧 JSON 验收报告的数据格式

仅在维护已有 JSON 报告时读取。新验收页使用原版 kit 和 [验收样式与阅读规范](acceptance.md)，不默认套用旧模板。

生成器读取UTF-8 JSON。相对文件路径以JSON所在目录为基准；代码路径可相对`projectRoot`。HTML可以输出到另一目录，生成器会换算本地链接。复制分享报告时，需要同时带上它引用的图片/文件；默认只生成本地报告，不上传。

## 顶层字段

| 字段 | 内容 |
|---|---|
| `title` | 报告标题 |
| `verifiedAt` | 实际验证日期/时间，不能用生成时间冒充 |
| `mode` | `dynamic`、`static`或`mixed`；混合模式逐项说明来源 |
| `outcome` | 一两句实际交付和当前结果 |
| `scope` | 本次验收范围及关键职责边界 |
| `projectRoot` | 可选；代码索引的绝对根目录 |
| `experiments` | 实验报告在开头展示的实验组；普通程序验收省略，验证目的简短写进 AC 的 `title` |
| `gaps` | 可选；当前仍有效缺口，`{title, reason, target}`，target为AC或图编号 |
| `checks` | 验收项列表 |
| `figures` | 可选；每张实际截图独立成一项，不能只给一组图片共用含糊标题 |
| `engineering` | 可选；直白中文的工程检查、交付及实际测试影响 |
| `sourceLinks` | 可选；原始记录链接，`{label, path}` |

## 实验组 `experiments`

仅用于实验报告，不计入 AC 通过数量。每组必填 `id`、`title`、`purpose`（为什么做）、`method`（如何验证）、`criterion`（通过标准）、`result`（实际结果）、`decision`（结果影响什么选择）；可选 `checkIds` 关联已有 AC。

先说明各组要回答的问题，再看对应证据。不同目的的功能实验不能仅凭耗时互相比快；真正的对照实验在 `method` 中说明候选差异、相同条件和样本量。字段来自实际设计与记录，不编造已预注册的假设。

## 验收项 `checks`

必填：`id`、`title`、`status`、`operationSummary`、`operationSteps`、`conclusion`、`proof`。

- `status`：`PASS`、`FAIL`、`WARN`、`DEFERRED`。
- `operationSummary`：默认显示的一句简洁版；细节写进`operationSteps`字符串数组。没执行时直接说“未运行，只检查代码”或“本轮暂缓”。
- `proof`：用人话注明真实运行、模拟条件、代码检查及其组合，放在步骤旁。
- `completed` / `remaining`：可选字符串数组，分别画实勾与空框。
- `codeRefs`：可选`[{path, line, label}]`，line是已核实的单个行号。
- `figureIds`：可选，关联图编号；编号必须存在。
- `deferReason`：暂缓项必填，记录用户推迟的依据，不能由生成器自行推迟。
- `staticOnly`：可选布尔值；本项只有代码证据时为true。静态PASS将明确显示“代码已检查，运行未验”。

## 截图项 `figures`

必填：`id`、`title`、`proof`、`operationSummary`、`operationSteps`、`operationStatus`、`visualStatus`。

- `title`：操作后的具体界面，例如“接收方接受申请后的好友列表”。图下显示“Fig编号+图名”，不能只写“本轮实际”。
- `image`：实际截图路径；未取得可留空，但此时不能把视觉记为PASS。
- `operationStatus` / `visualStatus`：`PASS`、`FAIL`、`WARN`、`DEFERRED`、`NA`。参考图不是实际操作。
- `checkIds`：可选；关联验收项。
- `observedAt` / `version`：可选；证据取得时间及对应版本。适用时填写，避免借用旧图证明新修改。
- `caption`：可选；具体观察到的画面和必要限制，别用另一段术语重复结论。
- `remaining`：可选；仍未覆盖部分。
- `reference`：可选`{image, title}`，与实际图并列。title注明什么界面的参考图，不编造参考图操作。

## 最小示例

```json
{
  "title": "好友功能验收",
  "verifiedAt": "2026-10-10",
  "mode": "dynamic",
  "outcome": "发送和接受主流程通过，昵称入口尚未完成。",
  "scope": "只验客户端入口与行为。",
  "checks": [{
    "id": "AC01", "title": "可以接受好友申请", "status": "PASS",
    "operationSummary": "发送申请→接收方接受→双方查看好友",
    "operationSteps": ["发送方在添加页发出申请。", "接收方打开申请列表并接受。", "核对双方好友列表出现对方，收到申请消失。"],
    "proof": "双方真实界面操作",
    "conclusion": "双方关系更新，申请移除。",
    "completed": ["实际接受与双方列表核对"], "remaining": [],
    "figureIds": ["FIG01"]
  }],
  "figures": [{
    "id": "FIG01", "title": "接收方接受申请后的好友列表",
    "image": "evidence/accepted.png", "proof": "真实运行",
    "operationSummary": "打开申请列表→接受→查看好友列表",
    "operationSteps": ["接收方点击接受。", "切换到好友页，查看新好友。"],
    "operationStatus": "PASS", "visualStatus": "PASS", "checkIds": ["AC01"]
  }],
  "engineering": ["编译通过，0个错误。"]
}
```

该JSON是结构示例，里面的PASS不能直接当新任务证据。生成前用真实记录替换步骤、结果和路径。`--check-only`只检查数据及链接，不证明业务结论。其他语言可用`--labels <翻译后的labels.json>`；结构参考`assets/labels.zh.json`，不改业务证据。

[style-example.json](../assets/style-example.json) 是不含项目数据和截图的可运行样式示例。可以用它生成HTML检查版式；其中的状态仅演示展示方式，不能复制成业务验收结果。
