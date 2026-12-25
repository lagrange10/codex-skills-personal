---
name: save-memory
description: "在手动执行 /compact 压缩上下文之前，由当前正在对话的智能体本人趁着热缓存，用自然精炼的人话把本阶段进展、踩坑排雷与当前最新结论写入外部 MemoryLog 笔记本（E:/AgentMemory），让压缩后的下一轮对话自动无损回读。当用户说“存一下记忆”“记一下记忆”“保存当前记忆”“准备压缩”“/save-memory”或“先写记忆再 compact”时使用。"
---

# Save Memory — 压缩前由本人亲手存一笔高质量记忆

与其压缩后冷启动一个陌生模型去猜刚才聊了啥，不如趁现在主对话缓存正热、上下文最全，由**当前正在聊的你本人**用几行大白话把关键事实亲手记进本会话的外部记忆本！记完提醒 `daplis` 直接发 `/compact`，压缩后外挂就会把你刚写好的这份笔记原样塞回新上下文！

## 怎么写才好用（拒绝死板模板！）

直接根据当前真实上下文，准备两小段**自然、精炼、像靠谱同事当面交接一样好懂**的内容（有什么写什么，绝不硬套 `[已采纳] A -> B -> C` 或凑空项！）：

1. **本阶段记事（`--milestone-file`）**：
   - 这一段做了什么、试过哪些路子被否决/踩了什么坑、为什么最后选了现在的方案。
   - 只写这次新增的，以前写过的老阶段脚本会自动原封不动保留！
2. **当前最新状态（`--truth-file`）**：
   - 删掉已经被推翻的旧计划，只留现在还作数的内容：当前目标、已拍板的硬规矩/约束、关键文件路径或单号/CL、以及下一步该干啥。

## 执行步骤

1. 将两段内容分别写成临时 UTF-8 文件（避免 PowerShell 引号转义踩坑），运行配套脚本原子落盘：

```powershell
python -X utf8 "<skill-dir>/scripts/save_memory.py" `
  --milestone-file "<temp-milestone.md>" `
  --truth-file "<temp-truth.md>"
```

- **全自动识别**：脚本会自动识别当前是 Antigravity 还是 Codex（读取 `ANTIGRAVITY_CONVERSATION_ID` / `CODEX_THREAD_ID`、当前工作目录、`transcript` 路径以及 `nacos.local.json` 里的 `memoryRoot`），完全不用手拼会话路径！
- 若当前环境没有暴露会话 ID 环境变量，再显式补 `--agent <antigravity|codex> --session-id <id> [--cwd <path>]`。
- 写完记得删掉你刚创建的两个临时中转文件。

2. **一句话交棒去压缩**：
   - 看到脚本输出 `"saved": true`、阶段号和 `log_*.md` 路径后，用一句话清晰汇报已存好第几阶段、核心记了什么，并提醒 `daplis`：**现在直接发一条 `/compact` 就能安心压缩，压缩完下一句会自动把这份记忆塞回来！**
