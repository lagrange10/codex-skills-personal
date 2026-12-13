---
name: ui-step-index
description: "手机（ADB）、桌面应用与浏览器多步 UI 操作的步骤索引化沉淀与直接复用点击工具：支持动手前检索本机步骤卡、按当前屏幕分辨率换算精确坐标与页面锚点快速复用、遇改版漂移自动回退刷新，并严格拦截高危步骤盲点与隐私泄露。适用于“记录操作步骤”“复用点击路径”“索引化操作”“手机/桌面重复操作提速”以及执行重复性 UI 导航前主动查索引提速省视觉 token。"
---

# UI Step Index（UI 操作步骤索引复用）

将手机（ADB）、Windows/macOS 桌面应用、浏览器及小程序中的多步导航路径沉淀为结构化步骤卡，实现“**查索引 -> 校验锚点 -> 按分辨率换算坐标直接点击 -> 遇漂移回退刷新**”的闭环，显著减少重复截图与逐屏试探，大幅提速并节省视觉 token。

## 核心四步闭环

执行任何重复性或跨屏的手机 / 桌面 / 浏览器 / 小程序 UI 操作时，严格遵循以下四步：

### 1. 动手前先查索引
开始多步点击前，先检索本机私有索引库（默认 `%USERPROFILE%\.ui-step-index\index.json`，可用 `--store` 覆盖）：

```powershell
python <skill-dir>/scripts/step_index.py lookup --query "<应用或任务关键词>" [--platform android-adb] [--app <应用名>]
```

- 命中候选卡片时，优先读取卡片详情，不要急于从首页盲目截全屏逐层摸索。
- 未命中时，按常规 UI 探索流程执行，完成后进入第 4 步沉淀。

### 2. 命中即快速复用
读取命中卡片并传入当前设备/窗口的实际宽高，自动换算精确整数坐标 `(scaled_x, scaled_y)`：

```powershell
python <skill-dir>/scripts/step_index.py show --id <card-id> --width <W> --height <H>
```

- **先验锚点再点击**：核对当前页面的标题或关键锚点文本（`anchor`）与步骤卡一致后，直接对 `safe_nav` / `input` 步骤执行换算后的坐标点击或控件定位，跳过冗余菜单试探。
- 仅在关键转场或锚点缺失时补做轻量确认，避免每一步都全屏重扫。

### 3. 遇漂移自动回退并刷新
如果出现广告弹窗、登录态过期、App 改版、页面锚点不匹配或点击后未进入预期页面：

1. **立即停止按旧坐标连点**，先可标记旧卡失效：
   ```powershell
   python <skill-dir>/scripts/step_index.py verify --id <card-id> --status stale --note "弹窗或改版导致第 N 步漂移"
   ```
2. 切回正常 UI 探索（查看页面树 / 截图定位）完成当前任务。
3. 路径跑通后，用最新坐标、锚点与分辨率执行 `upsert` 更新该卡，并用 `verify --status verified`（或直接 `upsert`）刷新 `last_verified`。

### 4. 探索完立即沉淀
任何**超过 2 步**且未来可能重复执行的手机 / 桌面 / 浏览器 / 小程序导航路径，任务完成后立即整理为符合 [templates/card-schema.md](templates/card-schema.md) 的 JSON 文件（写到系统临时目录，不要留在业务或 Skill 仓库中），然后入库：

```powershell
python <skill-dir>/scripts/step_index.py upsert --file <临时路径/card.json>
```

`upsert` 会自动校验 schema 与坐标范围、基于 `base_resolution` 自动计算并补全相对坐标 `rel_xy`，并原子更新 `cards/<id>.json` 与 `index.json`。

## 安全铁律（严禁盲点高危操作）

每一步骤必须显式标注 `risk` 字段，且仅允许以下三档枚举：

| `risk` 等级 | 适用范围 | 执行策略 |
| --- | --- | --- |
| `safe_nav` | 只读页面切换、打开菜单、展开列表、筛选查看等无副作用导航 | 校验页面锚点匹配后，可直接复用换算坐标点击 |
| `input` | 聚焦输入框、填写搜索词/表单项、选择选项等可逆输入操作 | 校验锚点与输入框状态后执行，填写后核对文本 |
| `confirm_required` | 取消、退号、删除、解绑、支付、转账、提交表单、对外发消息、权限授权等高危或不可逆操作 | **严禁盲点**；`show` 会显式打上 `[NO_BLIND_CLICK]` 警示 |

对任何标记为 `confirm_required` 的步骤：
1. **绝不允许**仅凭历史坐标直接盲点。
2. 必须实时读取当前屏幕文本/控件，核对核心要素（目标对象、金额、时间、收件人、删除项等）。
3. 按当前会话权限边界，**停在最终确认按钮前**向用户确认后再执行。

## 公私数据隔离

- **本机私有库（不入 Git）**：默认存储在 `%USERPROFILE%\.ui-step-index\`（也可通过环境变量 `UI_STEP_INDEX_STORE` 或 `--store` 指定），跨 Codex 与 Antigravity 共享。绝不要把该目录放入任何 Git 仓库。
- **脱敏共享导出**：需要将通用步骤卡导出给他人或纳入共享模板时，必须使用 `export-sanitized`：
  ```powershell
  python <skill-dir>/scripts/step_index.py export-sanitized --id <card-id> --out <导出路径.json>
  ```
- `export-sanitized` 会自动剔除本机私有字段并扫描疑似 11 位手机号、18 位身份证号、银行卡号及常见密钥/Token；一旦命中将直接拒绝导出并报错。
- 严禁把真实姓名、手机号、身份证号、银行卡号、账号密码或设备序列号写入 Skill 仓库或公共模板。

## CLI 常用命令速查

所有命令均使用纯 Python 标准库运行，支持 `--store <dir>` 覆盖索引库目录，支持 `--json` 输出机器可读 JSON：

```powershell
# 1. 初始化本机私有索引库（幂等）
python <skill-dir>/scripts/step_index.py init

# 2. 按关键词、平台、应用检索步骤卡
python <skill-dir>/scripts/step_index.py lookup --query "挂号" --platform android-adb --app wechat

# 3. 查看步骤并按当前屏幕分辨率换算坐标（高危步骤带 [NO_BLIND_CLICK] 警告）
python <skill-dir>/scripts/step_index.py show --id wechat-recent-miniprogram --width 1080 --height 2400

# 4. 新增或更新步骤卡（自动校验 schema 并补全 rel_xy）
python <skill-dir>/scripts/step_index.py upsert --file C:\Temp\card.json

# 5. 更新验证状态与验证时间
python <skill-dir>/scripts/step_index.py verify --id wechat-recent-miniprogram --status verified --note "实测通过"
python <skill-dir>/scripts/step_index.py verify --id wechat-recent-miniprogram --status stale --note "按钮上移需重采"

# 6. 隐私扫描并导出脱敏共享卡片
python <skill-dir>/scripts/step_index.py export-sanitized --id wechat-recent-miniprogram --out C:\Temp\shared-card.json
```

详细字段定义与脱敏示例见 [templates/card-schema.md](templates/card-schema.md)。
