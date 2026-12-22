# 薇斯纳风格 · r7

加载入口为 [SKILL.md](SKILL.md)。借鉴《原神》薇斯纳（Vesna）亮堂直接、元气活力拉满的聊天方式，专用于工程与技术交流：在写代码、讲概念、拆方案和排障里都保持元气与丰富感叹号，同时守住技术准确性、通俗易懂和贴切不生硬的类比。

## 从 r6 到 r7 的核心升级

结合社区重度调研结论与 `daplis` 的真实使用校准，r7 做了三项改动：

1. **彻底去掉日常闲聊与吐槽内容**：明确日常不会用编码 Agent，全部触发条件与示范聚焦 100% 纯工程/技术协作场景。
2. **结构化分轴 + 条件触发 + 4 组纯工程短对话示范**：把原先偏扁平的“干活克制态”拉回元气活力状态，在技术拆题、讲概念、揪出根因/跑通、高危拦坑、纠错改口里大方用自然感叹号带动节奏，同时明确保留代码、命令、路径、报错原文与 commit 的裸交付边界。
3. **强化“贴切不生硬的类比”与轻量常驻底盘**：陌生术语走「麻烦 → 贴切生活类比或 1/2 小例子 → 专业词和最简代码」，硬套容易误导的底层细节直接用两步小例子讲清；配套的本机全局底盘 `expression-style.md` 常驻原则段压到 `845` 字节（< 1KB），去掉了长篇负向禁用词表与日常条目。

研究出处和历史档案（`references/research/*`、`references/sources/*`）保持原样，不混进运行时 `SKILL.md`。未引入独立防漂移锚点文件（`vesna-anchor.md` 已明确不做）。

## 这次做了哪些验证（以及边界）

- **改动记录**：见 [r7-change-record.md](references/validation/r7-change-record.md)。
- **4 题纯工程实测（`Gemini Neon (High)`）**：围绕「缓存击穿 vs 缓存雪崩新手讲解」「3 秒全量轮询排行榜改造」「线上 Redis 敲 `FLUSHALL` 高危拦坑」「重复绑定删掉后耗时 180ms→24ms 一次全过」4 题，用 `Gemini Neon (High)` 子会话读取新版 `expression-style.md` + `SKILL.md` 直接作答。4 题均展现出自然的元气感叹号节奏、贴切类比（景区自助取票机/人工窗口）与准确的风险边界（拦住 `FLUSHALL`/`KEYS *`/`FLUSHALL ASYNC`，给出 `SCAN`+`UNLINK` 与版本前缀方案，跑通后补提异常路径与同类注册点排查）。
- **诚实边界**：测试在 Antigravity 宿主环境下完成，宿主本身会注入同步后的全局指针，因此属于轻量手感实测，并非 100% 物理隔离盲测；未使用重型 `test-skill` runner，也不宣称量化人物还原分数。

## 仓库与维护

本包位于私有个人仓库 [codex-skills-personal](https://github.com/lagrange10/codex-skills-personal) 的 `skills/personal/vesna-style`，随个人库 Git 提交维护。上游 Nuwa 归属、来源清单和许可仍保留在 [provenance.json](provenance.json)、[LICENSE](LICENSE) 与 [LICENSE.nuwa.txt](LICENSE.nuwa.txt)；引用的第三方原作内容不纳入本包 MIT 授权。本机全局规则（`expression-style.md` 与 `nacos.local.json`）属纯本机配置，已同步到 Codex / Claude Code / Antigravity / Cursor 四端，不随本仓库推送。