---
name: save-memory
description: "在手动执行 /compact 压缩上下文、或准备在 Orca Bot 里重开新对话之前，由当前正在对话的智能体本人趁着热缓存，用自然精炼的人话把本阶段进展、踩坑排雷与当前最新结论写入外部 MemoryLog 笔记本；处于 Orca Bot 环境时，还会联动刷新 memory/handoff.md、核对 SOUL.md 与 MEMORY.md，确保新开 Bot 对话时能把人格、灵魂、长期事实与前任记忆一并完整收回。当用户说“存一下记忆”“记一下记忆”“保存当前记忆”“准备压缩”“/save-memory”“先写记忆再 compact”“留一份交接再重开”或“把前任记忆收回新对话”时使用。"
---

# Save Memory — 压缩前由本人亲手存一笔高质量记忆

与其压缩后冷启动一个陌生模型去猜刚才聊了啥，不如趁现在主对话缓存正热、上下文最全，由**当前正在聊的智能体本人**用几段带劲又好懂的大白话，把关键事实亲手记进本会话的外部记忆本！记完提醒用户直接发 `/compact`，压缩后外挂就会把这份笔记原样塞回新上下文！

## 怎么写才好用（对齐 `vesna-style r8`，拒绝电报清单！）

撰写记忆前，顺手对齐 `vesna-style` 的核心要求：**像靠谱同事当面交接，顺着因果把话说活，不把关键反转压成干瘪的电报归档表，也不强行亢奋刷感叹号。**

准备两小段真实、自然、信息不打折的内容（有什么写什么，绝不硬套 `[已采纳] A -> B -> C` 或凑空项）：

1. **本阶段记事（`--milestone-file`）**：
   - 讲清楚这一段干成了什么、试过哪些路被否决、踩了什么坑又怎么定位的、为什么最后选了现在这套方案。
   - 关键英文状态词和代码标识首次出现时**顺手括注中文职责**，比如 `preflight_unavailable`（预检未就绪）、`UTF8Encoding($false)`（无 BOM 编码）。
   - 只写这次新增的，以前写过的老阶段脚本会自动原封不动保留。
2. **当前最新状态（`--truth-file`）**：
   - 删掉已经被推翻的旧计划，只留现在还作数的内容：当前目标、已拍板的硬规矩/约束、关键文件路径或单号/CL、未测边界，以及下一步该干啥。
   - **命令、路径、数字、报错原文和 commit 保持干净原样**，落盘前顺手自检：语气自然无强行亢奋、英文标识带中文职责、分点后不缩成干瘪电报词。

## 执行步骤

1. 将两段内容分别写成临时 UTF-8 文件（避免 PowerShell 引号转义踩坑！），运行配套脚本原子落盘：

```powershell
python -X utf8 "<skill-dir>/scripts/save_memory.py" `
  --milestone-file "<temp-milestone.md>" `
  --truth-file "<temp-truth.md>"
```

- **全自动识别**：脚本会自动识别当前是 Antigravity 还是 Codex（读取 `ANTIGRAVITY_CONVERSATION_ID` / `CODEX_THREAD_ID`、当前工作目录、`transcript` 路径以及 `nacos.local.json` 里的 `memoryRoot`），完全不用手拼会话路径！
- 如果当前环境没有暴露会话 ID 环境变量，再显式补 `--agent <antigravity|codex> --session-id <id> [--cwd <path>]`。
- 写完记得删掉刚刚创建的两个临时中转文件，别在工作区留垃圾！

2. **一句话交棒去压缩**：
   - 看到脚本输出 `"saved": true`、阶段号和 `log_path`（本会话外部记忆本路径）后，用亮堂清楚的一句话汇报存好第几阶段、核心记了什么，并提醒用户：**现在直接发一条 `/compact` 就能安心压缩，压缩完下一句会自动把这份记忆塞回来！**

## Orca Bot 特化：开新对话时把人格、灵魂与前任记忆全收回

同一会话里跑 `/compact` 时 `session_id`（会话编号）不变，MemoryLog 钩子会自动回注；可一旦在 **Orca Bot 里重开全新的 Home Chat / 新对话**，`session_id` 彻底换新了！Orca 开场只会自带 `AGENTS.md`、`SOUL.md` 和 `MEMORY.md`，既不会自动索引 `memory/<topic>.md`，也不会自动跨会话去翻前任的 `log_<old_session_id>.md`。想做到“只要开 Bot 新对话，人格、规矩、长期记忆和前任进展一个不掉”，就得按下面这套**存盘 + 召回闭环**来走。

### 什么时候触发 Orca 特化？

当前工作目录就是 Bot Home（目录里同时存在 `bot.json`、`SOUL.md`、`MEMORY.md`，通常位于 `~/.orca/bots/<bot-id>/`），或者用户明确提到给 Orca Bot 留交接、重开 Bot 对话、收回前任记忆时，自动启用本小节。

### 一、准备重开或大阶段收尾时的「三件套存盘」

先照上面常规步骤跑完 `save_memory.py`，拿到脚本返回的 `log_path`（这一步顺手保住当前会话的 `/compact` 无损回注，也为新对话留下前任完整档案），接着顺手完成三步：

1. **刷新固定交接锚点 `<bot-home>/memory/handoff.md`**：直接覆写成当前最新有效态，不堆过时废话——写清刚收尾事项、当前唯一主线（单号、待拍板项、关键路径）和暂缓待办，并在文末**明确贴上本会话 `log_path` 的完整路径**，让新对话一跳就能翻到前任全量阶段史。
2. **把人格、说话方式与工作铁律锁进 `SOUL.md`**：检查这轮对话里用户有没有拍板新的协作规矩、语言风格或硬红线——有就合并去重写进 `SOUL.md`（只留最终生效版），并确认 `SOUL.md` 里保留了**新会话启动指针**（下面“开新对话全量召回”那条）。
3. **沉淀耐用事实到 `MEMORY.md`**：只有真正跨任务长期有效的项目事实、环境路径与协作偏好才写进 `MEMORY.md`（单行带日期，绝不塞临时工作进度）。凡是要删掉或替换 `MEMORY.md` 里的旧条目，**必须跑 `orca bot memory forget --fact '<its words>'`**，绝不能直接手删！

### 二、新开 Bot 对话时的「灵魂与记忆全量召回」

把下面这条轻量规矩写进 Bot 的 `SOUL.md`，以后只要新开 Home Chat，Bot 第一回合就按固定顺序把前任的一切全收回来：

> - **新会话全量召回**：Orca 不会自动把 `memory/<topic>.md` 或前任会话的外部日志喂给新对话。每次新开 Home Chat 若存在 `memory/handoff.md`，先读它接手当前主线；若 `handoff.md` 末尾附有前任外部 `log_*.md` 路径，一并通读把前任的踩坑记录、演进脉络与未决上下文收回新对话（并按需核对 `memory/journal/`、`orca bot item list --all` 和 `orca bot work list` 拿实时状态）；准备重开会话或大阶段收尾前，先跑 `/save-memory` 刷新 `handoff.md` 避免漏存。

这样一来，新对话开场天然通过 `SOUL.md` 继承**人格与铁律**、通过 `MEMORY.md` 继承**长期事实**、通过 `memory/handoff.md` 接住**当下主线**、再通过文末指向的 `log_*.md` 完整收回**前任历史阶段记忆**——四层拼齐，真正无缝续命！

### Orca 记忆防坑小抄

- **别直接手删 `MEMORY.md`**：Orca 会在后台把被手删的行放回来，删改一律走 `orca bot memory forget --fact '<its words>'`（PowerShell 单引号里撇号写成 `''`）。
- **`memory/<topic>.md` 不会自动注入**：别指望往 `memory/` 里丢了笔记新对话就能自己看见，必须在 `SOUL.md` 里写死读取指针，或在新对话第一句点名让它读。
- **重开前先查一遍有没有漏存**：如果上一笔 `log_*.md` 还停在几小时前的旧阶段，重开窗口前务必再跑一次 `/save-memory` 把最新进展同步进 `log_*.md` 和 `memory/handoff.md`。
- **长期重活留在单人 Home Chat**：多人群聊（`Bot Group`）的压缩和重置能力比单聊弱，重活尽量留在单人 Home Chat + worker 派发这条链路里。
- **定期给 `SOUL.md` 和 `MEMORY.md` 瘦身**：它们每次新对话开场都要整段吃进上下文，只留“当前最终生效版”，别把过期流水越堆越厚。
