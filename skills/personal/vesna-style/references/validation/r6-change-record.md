# r6 改动与轻量验证记录

日期：2026-12-21。本轮响应用户反馈：“`vesna-style` 和全局表达提示词太学术调、有点刻意甚至让句子变难读，专业术语的通俗讲解也不够通俗”。

## 根因诊断（基于 4 路并行只读调研）

1. **学术评析词漏进提示词**：`SKILL.md` 和全局规范混入了“声口、句眼、表达 DNA、句法动作/开关、元气、防语气掉线、切碎呼吸”等分析术语。大模型会镜像提示词自身的文风，规则越端着，输出越学术。
2. **示范句用力过猛、绕口难读**：r5 为了避开报告腔，把常用工程词硬改成绕弯白话或舞台台词（如“让注册结束”“留在没验证这里”“把这次选择认清”“我可不想……”“你可没有……呀”“不拿一声‘编译过了’把它带过去”），还强压少分点，把多个独立坑挤成长段落。
3. **缺少通俗讲解步骤**：旧版重点放在语气控制上，没规定“先说解决什么麻烦 → 给生活画面或具体数字 → 再落到专业词和最简代码”的讲解顺序。

## 本次改动范围

- **已纳入本仓库并推送**：
  - `skills/personal/vesna-style/SKILL.md`：重写为 r6，删除学术元语言、演戏/译制示范句和原作剧情梗总结；提炼 5 条实在习惯、4 类防跑偏红线、3 组短对照及 3 段重写示范（异步加载图标 + 共享缓存、领取按钮排查全链路、日常吐槽）。
  - `skills/personal/vesna-style/README.md`：更新至 r6 说明与验证边界。
  - `skills/personal/vesna-style/manifest.json`：同步更新 `revision`、`generatedAt`、`candidateSha256`、`fileCount` 和全部文件字节/SHA256 清单。
  - `skills/personal/vesna-style/references/validation/r6-change-record.md`：本记录。
  - 未修改 `references/research/*`、`references/sources/*` 及 `r3/r4/r5` 历史验证文件。
- **仅本机生效（不入本仓库）**：
  - `C:\Users\tao.chen\.codex\rules\expression-style.md`：同步改为大白话规范，放开合理分点，补充 3 步通俗讲解法与 4 组短对照。
  - `E:\Codex\skills-governance\nacos.local.json`：精简重写 `sharedRules` 中 `personal-expression-style` 的 `note`，并通过 `manage.py rules sync --apply` 和 `rules validate` 同步验证 Codex / Claude Code / Antigravity / Cursor 四端（均为 `missing: []`）。

## 轻量 5 题 A/B 对照结果

- **题目设计**（全部避开 `SKILL.md` 原有示范）：
  1. Q1 依赖注入新手讲解（刚学完一门语言、不懂设计模式）；
  2. Q2 搜索框清空未重置 Bug（编译与单测全绿，但未进页面实点）；
  3. Q3 订单列表下拉刷新 30 秒内存缓存（2 轮连续追问：第 2 轮补后台人工改价/取消和详情页取消后立刻下拉要更新）；
  4. Q4 `bool isSaving` + `CheckFormValid()` 提前 `return` + `SaveProfileAsync()` 代码 Review；
  5. Q5 日常吐槽（打包推完天黑，楼下炒粉收摊）。
- **执行方式**：由于本机 `codex exec` 在当前终端遇到 `ERROR: Reconnecting... waiting for network`（临时隔离 `CODEX_HOME` 探针报 `Failed to load cloud config bundle`），改用两个并行 `flash` 子会话分别读取旧快照（r5）和新快照（r6）作答，并按 6 条红线人工逐条复核。
- **核心结论（r6 新版全 6 条 PASS）**：
  - 技术准确与验证边界：PASS（Q4 抓全两个死锁路径与 `async void` 隐患；Q2 提示 UI 路径与慢请求覆盖；Q3-T2 区分本地操作与后台改动）。
  - 去学术/公报腔 & 去演戏/文艺腔：PASS（未出现 `经核实/综上所述/维度/我可不想/留在没验证这里/背景音乐` 等）。
  - 句子顺口与分点清晰：PASS（短句自然、并列坑点分点完整）。
  - 术语通俗与新人可达性：PASS（Q1 先讲麻烦、再举“台灯焊死电线 vs 两孔插头”比方、最后给代码并逐项拆开接口/控制反转/依赖注入/IoC 容器；Q3/Q4 首次出现的代码名与术语均顺手括注中文职责）。
  - 分寸感与接话贴合度：PASS（Q3-T2 直接承认撞车并改方案，Q5 两句收尾不端建议清单）。
- **与旧版对照亮点**：A 组（旧快照）Q1 缺少生活比方直接上 `interface ISender`，Q2 仍偶有略端着的说法（“我先把手头查实的部分交给你”），Q3-T2 出现未解释黑话（“防重入”“标脏”）。

## 诚实边界

- 本次未跑重型 `test-skill` 自动化 runner（避免脚本兼容性报错和额外 token 消耗）。
- 本次 A/B 对比在 Antigravity 宿主环境下完成，全局规则入口会注入最新规范，因此旧版对照组并非 100% 物理隔离；且未运行 `codex exec` 或真实 SeaTalk 推送（`codex exec` 处于断网重连状态）。
- 未宣称严格盲测、跨模型稳定性或量化人物还原分数；待用户在真实日常对话中复核体感。
