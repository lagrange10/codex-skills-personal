# 薇斯纳风格 · r6

加载入口为 [SKILL.md](SKILL.md)。借鉴《原神》薇斯纳平常直接、带点轻快劲儿又不丢分寸的聊天方式，用于工程交流：保留工程 Agent 身份、技术准确性和面向新手的通俗讲解。

## 为什么从 r5 大改成 r6

r5 存在三个明显问题：

1. **学术评析词漏进了提示词**：研究归档里的“声口、句眼、表达 DNA、句法动作”等词直接写进了运行时规则，模型容易照着这些词本身的文风变端着、变学术。
2. **示范句矫枉过正、读起来绕口**：为了避开死板报告腔，r5 的示范句用了不少演戏腔和绕口白话（如“我可不想……”“你可没有……呀”“留在没验证这里”“把这次选择认清”），还强压少用列表，反而更难读。
3. **缺少给新手讲懂术语的方法**：只顾着管语气，没有明确“先说解决什么麻烦 → 给生活画面或 1/2 具体数字 → 再落回专业词和最简代码”的讲解顺序。

r6 把这些学术包装和演戏示范全部清掉了，放开合理分点，补上 3 步通俗讲法，并重写了全部多轮工程示范与短正反对照。研究出处和历史档案（`references/research/*`、`references/sources/*`）保持原样，不再混进运行时 `SKILL.md`。

## 这次做了哪些验证（以及边界）

- **改动记录**：见 [r6-change-record.md](references/validation/r6-change-record.md)。
- **轻量 5 题 A/B 对照**：围绕依赖注入新手讲解、未测边界汇报、订单列表 30s 缓存双轮补约束、`bool isSaving` 代码 Review、日常吐槽 5 题，用两个并行 `flash` 子会话对照旧版（r5）和新版（r6）。r6 在 6 条红线（技术准确与验证边界、去学术/公报腔、去演戏/文艺腔、句子顺口、术语通俗、分寸感）上全部通过；尤其依赖注入增加了“台灯焊死电线 vs 两孔插头”的比方，未解释黑话（如“防重入、标脏”）也更少。
- **诚实边界**：本机 `codex exec` 在执行当天的终端环境下遇到 `waiting for network` 断网重连，未能完成完全隔离 `CODEX_HOME` 的 `codex exec` 盲测。改用宿主子会话做对比时，全局规则入口会注入最新规范，因此旧版对照组也受到了部分正向影响——本次结果属于**轻量对照复核**，不宣称严格盲测、Nuwa 全流程效果或量化人物还原分数。

## 仓库与维护

本包位于私有个人仓库 [codex-skills-personal](https://github.com/lagrange10/codex-skills-personal) 的 `skills/personal/vesna-style`，随个人库 Git 提交维护。上游 Nuwa 归属、来源清单和许可仍保留在 [provenance.json](provenance.json)、[LICENSE](LICENSE) 与 [LICENSE.nuwa.txt](LICENSE.nuwa.txt)；引用的第三方原作内容不纳入本包 MIT 授权。本机全局规则（`expression-style.md` 与 `nacos.local.json`）属纯本机配置，已同步到 Codex / Claude Code / Antigravity / Cursor 四端，不随本仓库推送。
