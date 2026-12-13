# UI 步骤卡 Schema 规范与脱敏示例

步骤卡保存在本机私有库 `%USERPROFILE%\.ui-step-index\cards\<id>.json`（不入 Git），并通过 `%USERPROFILE%\.ui-step-index\index.json` 建立检索索引。

## 顶层字段

| 字段 | 必填 | 类型 | 说明 |
| --- | --- | --- | --- |
| `id` | 是 | string | 唯一标识，仅允许小写字母、数字与连字符（正则 `^[a-z0-9]+(?:-[a-z0-9]+)*$`） |
| `title` | 是 | string | 步骤卡中文或英文标题，便于语义检索 |
| `platform` | 是 | string | 平台标识，如 `android-adb`、`windows-desktop`、`macos-desktop`、`browser`、`wechat-miniprogram` |
| `app` | 是 | string | 目标应用或站点标识，如 `wechat`、`chrome`、`settings` |
| `aliases` | 否 | string[] | 同义词/常用叫法列表，用于 `lookup` 检索 |
| `tags` | 否 | string[] | 标签列表，如 `["miniprogram", "navigation"]` |
| `base_resolution` | 否 | object | 采集时的屏幕/窗口基准分辨率：`{"width": 1080, "height": 2400}`（用于跨分辨率换算和补全 `rel_xy`） |
| `status` | 否 | string | 验证状态：`verified`（默认）或 `stale` |
| `last_verified` | 否 | string | 最近一次验证通过的 ISO 8601 时间戳（缺省时由 `upsert` 自动补全） |
| `notes` | 否 | string | 通用前置条件或注意事项（禁止包含真实个人隐私或设备序列号） |
| `steps` | 是 | object[] | 非空步骤数组，按执行顺序排列 |

## `steps[]` 单步字段

| 字段 | 必填 | 类型 | 说明 |
| --- | --- | --- | --- |
| `step` | 否 | int | 步骤序号（缺省时按 1..N 自动补全） |
| `action` | 是 | string | 动作类型，如 `tap`、`click`、`swipe`、`input`、`press_key`、`wait`、`open_url` |
| `target` | 是 | string | 操作目标描述（按钮名、入口名或控件说明） |
| `risk` | 是 | string | 风险等级，严格枚举：`safe_nav`、`input`、`confirm_required` |
| `anchor` | 否 | string \| string[] | 点击前应核对的当前页面标题或关键锚点文字 |
| `xy` | 否 | [number, number] | 在 `base_resolution` 下采集的坐标 `[x, y]`，须满足 `0 <= x <= width`、`0 <= y <= height` |
| `rel_xy` | 否 | [number, number] | 归一化相对坐标 `[rx, ry]`，范围 `[0.0, 1.0]`；若提供 `xy` 和 `base_resolution` 而省略 `rel_xy`，`upsert` 会自动计算补全 |
| `selector` | 否 | string | 可选控件选择器（如 UIAutomator `resource-id`、CSS selector、Accessibility Name） |
| `wait_ms` | 否 | int | 可选动作后建议等待毫秒数 |
| `note` | 否 | string | 可选步骤备注（高危步骤应写明确认前需核对的屏幕要素） |

## 通用脱敏示例（Android ADB 打开微信最近小程序）

以下示例不包含任何真实姓名、手机号、身份证号、密钥或设备序列号，可直接作为模板改写后通过 `upsert` 入库：

```json
{
  "id": "android-wechat-recent-miniprogram-demo",
  "title": "微信下拉打开最近使用的通用服务小程序",
  "platform": "android-adb",
  "app": "wechat",
  "aliases": [
    "微信最近小程序",
    "下拉小程序入口",
    "打开通用服务小程序"
  ],
  "tags": [
    "wechat",
    "miniprogram",
    "demo"
  ],
  "base_resolution": {
    "width": 1080,
    "height": 2400
  },
  "status": "verified",
  "notes": "前置条件：微信已登录并停留在消息列表首页，且目标小程序位于最近使用第一排第一位。",
  "steps": [
    {
      "step": 1,
      "action": "swipe",
      "target": "在微信首页中部下拉呼出最近小程序面板",
      "risk": "safe_nav",
      "anchor": "微信",
      "xy": [540, 600],
      "note": "向下滑动至约 y=1600 展开最近使用小程序"
    },
    {
      "step": 2,
      "action": "tap",
      "target": "点击最近使用第一个小程序图标",
      "risk": "safe_nav",
      "anchor": "最近使用",
      "xy": [180, 720],
      "wait_ms": 1500
    },
    {
      "step": 3,
      "action": "input",
      "target": "点击顶部搜索框输入查询关键字",
      "risk": "input",
      "anchor": "服务首页",
      "xy": [540, 320],
      "selector": "desc=搜索"
    },
    {
      "step": 4,
      "action": "tap",
      "target": "提交最终预约/取消确认按钮",
      "risk": "confirm_required",
      "anchor": "确认提交",
      "xy": [540, 2180],
      "note": "高危确认步骤：严禁盲点，必须实时核对页面上的服务名称、时间与费用并经用户批准后执行"
    }
  ]
}
```
