---
name: orca-handoff
description: "将当前对话中的旁支琐事、待办、小尾巴、开单、排查或独立子任务一键转交给本机 Orca 助理（默认「主要助理」）异步处理，不打断当前 IDE 或终端里的主线工作。当用户说“甩给主要助理”“发给 Orca”“交给助理处理”“这个琐事让助理去做”“转交主要助理”，或需要从外部 Antigravity / Codex / Cursor / Claude Code 会话向本机 Orca Bot 派活时使用。"
---

# Orca Handoff — 外部会话甩活给本机 Orca 助理

在 IDE（VS Code / Cursor 插件）或独立终端里正专心啃主线呢，半路冒出一堆开单、拆 CL、整理提交、清小尾巴这种旁支闭环？别让它们把当前上下文搅乱！直接用这个 Skill **单向甩给本机跑着的 Orca Bot（默认「主要助理」）独立跑完闭环**——不需要回执，发完立刻回头接着聊主线！

## 核心机制（已实测）

- 外部终端有两个现成大坑：`orca.exe` 默认不在系统 `PATH` 里，也没有 `ORCA_TERMINAL_HANDLE`（直接敲 `orca orchestration send` 会直接报 `no_active_sender_terminal`！）。
- 所以别手拼命令了，直接跑 `scripts/send_to_orca_bot.ps1`！它会自动找本机 `orca.exe`，先查 `bot chats --bot <名称> --json` 拿到目标助理最新的 Home Chat ID，再走 `agent send` 丢进队列——发完就撤，完全不卡 IDE！

## 执行步骤

1. **整条闭环一次交出去，别把后半截截留给自己！**（核心目标：**让 Orca 助理接单后自己跑完收口，不再回头打扰 daplis！**）
   - **整链打包不拆半**：只要属于同一件旁支收口（例如“开 Jira → 写回 `state.md` → 拆 CL / 跑单测 / 整理描述与提交”），就整条链一次交给 Orca 助理办完，**不要只甩第一步“开个单”然后把后续整理提交留回 IDE**！交出写文件任务后，IDE 侧立刻切只读陪聊，别再抢着改同一批文件。
   - **把“尾巴”和已拍板参数一次性写死**：说清做到哪一步算彻底收尾（含是否写回 `state.md`、是否直接 `p4 submit` 或备好 CL 待确认、剩余改动怎么还原），把 IDE 里已聊定的类型（Bug/Story）、版本、负责人、备份 patch 路径、CL 号全部带上；可按常规走的细节直接定默认口径，减少中途追问。
   - **代码已审就明文锁保真**：如果交棒的是建单、拆 CL、跑单测、整理提交这类交付活（而非代码审查/重构），务必写死一句“**已人工核对，严禁按任何代码规范顺手重构、美化或改写业务逻辑，只做机械拆分与提交；编不过或测不过直接停报**”，防止下游 Agent 好心办坏事！
   - **工作区路径（`-Repo`）与涉及文件/线索（`-Files`）**：项目绝对路径、文件路径、行号、符号名、CL 号或任务单号。
   - **划清禁区 + 合理放权（`-Mode`）**：
     - **明确列出禁区**：当前 IDE 还在动哪些文件或 CL 不能碰；一旦整条链交给 Orca 助理，就别把助理要处理的文件标成禁区！
     - `execute`（无写冲突且已授权时优先用！）：放手让 Orca 助理一路干到收尾，只有缺凭据、缺接口或遇到破坏性高危操作时才找 daplis；
     - `triage`（兜底）：确实存在同文件并发编辑风险，或关键决策还没拍板、需要助理先只读出方案时再用。

2. **落盘多行正文并一键投递**（长文本优先写临时 UTF-8 文件传 `-BodyFile`，避免 PowerShell 引号转义出错）：

```powershell
# 短任务（单行）
powershell -NoProfile -ExecutionPolicy Bypass -File "<skill-dir>/scripts/send_to_orca_bot.ps1" `
  -Title "清理 ModelRoom 多余通知与空 case" `
  -Repo "E:\path\to\repo" `
  -Files "Assets/Scripts/ModelRoom.cs:1534, Assets/Scripts/RoomServiceClient.cs" `
  -Mode triage `
  -Body "1) 清理 ModelRoom.cs:1534 多余的 NotifyDataChanged；2) RoomServiceClient 补 Proto_DROPMATCH 空 case。"

# 长任务（推荐：先写临时 md/txt 再传 -BodyFile）
powershell -NoProfile -ExecutionPolicy Bypass -File "<skill-dir>/scripts/send_to_orca_bot.ps1" `
  -Title "开任务单并整理 CL 描述" `
  -Repo "E:\path\to\repo" `
  -Mode triage `
  -BodyFile "<temp-file-path>"
```

- 默认发送给 `主要助理`；可用 `-Bot "<助理名>"` 或环境变量 `ORCA_HANDOFF_BOT` 覆盖目标助理。
- 默认排队进入目标助理当前主对话；只有紧急打断时才加 `-Now`。
- 调试链路时可加 `-DryRun`，只解析 `orca.exe`、目标会话 ID 并预览完整消息，不真正投递。

3. **发完就闪，马上回主线！**
   - 看到 `HANDOFF_SENT: True` 就说明 Orca 已经稳稳入队了，千万别在原地轮询死等！
   - 用一句话汇报“已甩给 Orca「主要助理」（附标题 + `triage/execute` 模式）”，立刻接着推主线！

## 常见前置条件与排障

- **本机 Orca 得开着**：提示找不到 `orca.exe` 或连不上时，先确认 Orca 桌面端在跑，或配环境变量 `ORCA_CLI_COMMAND` 指向 `orca.exe`。
- **沙箱拦路**：如果受限沙箱不让连本机 Orca，放开沙箱或提权后重跑同一条命令就行。
- **防自己给自己发套娃**：检测到当前会话就是目标助理的同一个 `ORCA_AGENT_SESSION_ID` 时，脚本会直接急刹拦截！
