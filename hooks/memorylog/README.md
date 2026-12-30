# MemoryLog — 跨 Agent 会话记忆闭环

一套零第三方依赖（纯 Python 3.10+ 标准库）的本地会话记忆 Hook 套件，覆盖 **Codex CLI**、**Antigravity (`agy`)**、**Claude Code** 和 **Cursor**。

它的核心目标很简单：**把长对话里已经跑通的结论、踩过的坑和当前最新状态，稳稳存进项目外部的本地笔记本；触发 `/compact` 压缩后，下一轮自动无损塞回上下文，彻底告别“一压缩就失忆、回头重踩老坑”！**

---

## 核心设计

### 1. “上稳下活”双区结构 + 外部独立存储

每个会话独立维护 3 份本地文件，统一放在你指定的记忆根目录（默认 `~/.agent-memory`，支持改到任意盘符如 `E:/AgentMemory`），**彻底不污染项目仓库（Git / Perforce）**：

```text
<memoryRoot>/
├── hook_error.log                                  # 异常与降级日志（严格 fail-open）
└── <agent>/<project-slug>/<session_id>/
    ├── log_{session_id}.md                         # 主记忆文件（上稳下活）
    ├── archive_{session_id}.md                     # 超过警戒线后自动归档的冷记忆
    └── state_{session_id}.json                     # 增量游标、阶段计数与防重回注标记
```

主记忆文件 `log_{session_id}.md` 像三明治一样分成三层：
1. **顶部优先级铁律（固定不变）**：如果旧记录和最新状态打架，一律以最底部的 `【当前生效真相面板】` 为唯一事实基准。
2. **上半区 `【历史探索里程碑】`（只追加，稳前缀）**：每次只在 `<!-- APPEND_MILESTONE_HERE -->` 前由脚本程序化追加新的 `### [阶段 N]` 自然语言进展与排雷记录，**旧阶段区块字节级 100% 零改写**，不碰旧前缀也就不会破坏缓存。
3. **下半区 `【当前生效真相面板】`（动态修剪）**：放在文件最末尾，每次直接覆写成当前最新有效态（目标、已拍板约束、关键路径/单号、下一步待办），旧计划过时就直接清掉，不套死板填空表，也不硬凑空项。

当 `log_{session_id}.md` 超过 **280 行**（可配置）时，脚本会自动把最早的旧阶段整块迁进 `archive_{session_id}.md`，只在主文件顶部留一行归档索引，保证回读体积永远轻盈！

---

### 2. 推荐日常用法：配合 `save-memory` 趁热缓存写记忆

后台新起一次模型总结虽然能自动兜底，但冷启动吃不到主对话的提示词缓存（实测单次冷启约 `10~11s`、`15k` tokens），总结质量也不如正在陪你干活的当前智能体本人！

因此推荐搭配本仓库的个人 Skill **[`save-memory`](../../skills/personal/save-memory/SKILL.md)** 走最省钱、质量最高的两步流：

1. **压缩前敲 `/save-memory`**（或直接说“存一下记忆”）：当前热缓存里的智能体本人，用自然精炼的人话把这一段干了什么、踩了什么坑、最新结论是什么，通过 `memorylog_hook.py --event ManualSave` 直接写进同一本 `log_{session_id}.md`，并把游标顺手推到当前聊天末尾。
2. **紧接着点 `/compact`**：压缩完你正常发下一句，MemoryLog 钩子自动把刚才本人亲手写的那份高质量记忆**单次无损注回上下文**，并立刻扣上防重锁（后续回合零重复注入、零额外开销）！

> 在 Codex / Claude Code 里先用 `/save-memory` 也有额外好处：因为游标已经推到最新位置，紧接着触发 `PreCompact` 时会直接跳过重复的后台冷启总结！
>
> **在 Orca Bot 里重开全新对话时**：新对话会切换全新的 `session_id`，钩子不会跨会话自动注入前任 `log_*.md`，Orca 也不会自动索引 `memory/<topic>.md`。按 [`save-memory`](../../skills/personal/save-memory/SKILL.md) 里的「Orca Bot 特化」小节走即可：存记时同步刷新 `<bot-home>/memory/handoff.md` 并贴上最新 `log_path`、核对 `SOUL.md` 与 `MEMORY.md`（删改只走 `orca bot memory forget`），再在 `SOUL.md` 里保留新对话启动指针，就能在开新 Bot 对话时把人格、规矩、长期事实与前任阶段记忆全部收回！

### 如果忘了 `/save-memory` 直接 `/compact` 会怎样？

不同平台的真实代价不一样，这里提前把账算清：

- **Codex CLI / Claude Code / Cursor**：只是**多花一点后台时间和 Token**，不会失忆！压缩前钩子（`PreCompact`）会自动把新增对话截出来交给后台提纯（实测 Codex 冷启约 `10~11s`、`~15k` tokens），失败也会降级本地规则保进度。
- **Antigravity (`agy`)**（无后台自动冷启，按存记状态分两种情况）：
  1. **本会话从未存过记忆（`stage == 0`）**：零代价、零副作用！钩子静默放行，会话直接走 Antigravity 原生压缩。
  2. **以前存过旧阶段，后来又聊了新内容但这次忘了存**：钩子在回注前会自动核对上次 `ManualSave` 到本次 `CHECKPOINT` 之间有没有新增用户对话（自动排除 `/compact` 本身）。一旦检测到有未保存的新对话，注入头会自动切为**防滞后护栏模式**——明文标注“外部记忆存在滞后、停留在阶段 N、中间新增了 X 轮未保存对话”，并明确告诉模型：**旧笔记只做背景和排雷参考，遇到更新的决策一律以较新的系统原生压缩摘要为准，切勿用旧真相面板覆盖新结论！**

---

### 3. 多 Agent 能力矩阵

不同 Agent 的原生生命周期事件不一样，套件用**统一内核 + 分平台适配器**按各家最顺手的方式接入：

| Agent | 配置文件 | 挂载事件 | 写入与压缩后回注机制 |
| :--- | :--- | :--- | :--- |
| **Antigravity (`agy`)** | `~/.gemini/config/hooks.json` | `SessionStart` + `PreInvocation` | **按需存记 + 无损回注**：平时零打扰（不挂每轮 `Stop` 钩子）。压缩前用 `/save-memory` 让当前 AI 本人落盘；`/compact` 后 `PreInvocation` 毫秒级扫到新 `CHECKPOINT`，仅当本会话存过记忆（`stage > 0`）时通过 `injectSteps` 单次回注；没存过则静默走原生压缩，**绝不冷启额外大模型** |
| **Codex CLI** | `~/.codex/hooks.json` | `SessionStart` + `PreCompact` + `PostCompact` + `UserPromptSubmit` | 支持 `/save-memory` 提前热写，也支持 `PreCompact` 自动提纯兜底；`PostCompact` 打上 `pending_reinject` 标记，下一轮由 `SessionStart(compact)` 或 `UserPromptSubmit` 通过 `additionalContext` 单次回注并清零（普通回合零开销） |
| **Claude Code** | `~/.claude/settings.json` | `SessionStart(startup/compact)` + `PreCompact` + `PostCompact` | 支持 `/save-memory` 与 `PreCompact` 自动提纯；压缩后由 `SessionStart(matcher="compact")` 通过 `additionalContext` 自动回注 |
| **Cursor** | `~/.cursor/hooks.json` | `sessionStart` + `preCompact` | 自动建档 + 压缩前自动落盘留底 |

---

### 4. 自动提纯策略与严格 Fail-Open

在需要由钩子自动提纯的事件（如 Codex / Claude Code / Cursor 的 `PreCompact`）里，支持 4 种 `--summarizer` / `MEMORYLOG_SUMMARIZER` 模式，且所有 AI 提纯提示词统一走自然同事交接风格（不再硬套固定标签表）：

- `auto`（默认）：配了 OpenAI 兼容端点就优先走端点；否则调用当前 Agent 自身 CLI 非交互提纯（`codex exec --ephemeral` / `agy --print` / `claude -p`，自带 `MEMORYLOG_INTERNAL=1` 防递归套娃）；超时或出错时**自动降级为毫秒级本地规则提纯**并写 `hook_error.log`，**绝不卡死主对话，也不丢进度**！
- `self-cli`：强制调用当前 Agent 自身 CLI 提纯（失败自动降级 `rules`）。
- `openai`：调用任意 OpenAI 兼容 `/chat/completions` 接口（本地 Ollama / vLLM / 轻量云模型均可，失败降级 `rules`）。
- `rules`：纯本地毫秒级规则提取，零网络请求、零 Token 消耗。

---

## 快速上手（3 分钟接入）

### 方式一：通过 `nacos-skill-in-one` 一键托管（推荐）

`nacos-skill-in-one` 的 `hooks` 子命令走**非侵入式精准合并**，只管自己的受管条目，**100% 保留你现有的其他钩子**（如 `orca`、`persona`、自定义 lint 等），写盘前还会自动备份原配置！

1. 在本机仓库根目录的 `nacos.local.json`（已被 `.gitignore` 忽略，不随仓库泄露个人路径）里加上 `managedHooks`：

```json
{
  "schemaVersion": 1,
  "managedHooks": [
    {
      "id": "memorylog",
      "enabled": true,
      "agents": ["codex", "antigravity"],
      "options": {
        "memoryRoot": "E:/AgentMemory",
        "maxLines": 280,
        "summarizer": "auto"
      }
    }
  ]
}
```

> macOS / Linux 用户可以把 `memoryRoot` 设为 `"~/AgentMemory"` 或直接省略（默认 `~/.agent-memory`）。

2. 预览、应用并校验：

```bash
# 查看仓库里可用的 Hook 套件
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py hooks list --repo .

# 预览将写入各 Agent 配置文件的受管钩子（不写盘）
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py hooks sync --repo .

# 确认无误后应用（自动备份原配置）
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py hooks sync --repo . --apply

# 校验接入完整性与记忆目录可写性
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py hooks validate --repo .
```

> **Codex 首次启用提醒**：往 `~/.codex/hooks.json` 写入新钩子后，进入一次交互式 Codex 会话运行 `/hooks` 确认信任新增的 4 条命令钩子，钩子才会正式生效！

3. 如需卸载（只精准摘除 MemoryLog 条目，不碰任何其他钩子）：

```bash
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py hooks remove memorylog --repo . --apply
```

### 方式二：手工单独接入（不依赖 `nacos-skill-in-one`）

把 `hooks/memorylog/` 目录放到本机任意位置，对照 [hook.json](hook.json) 的事件结构填入对应 Agent 配置文件，把 `{python}`、`{script}`、`{memoryRoot}` 替换成你本机的真实路径即可。

---

## 可选自定义配置

除了命令行参数，还支持**环境变量**或 `<memoryRoot>/memorylog.config.json`（优先级：`CLI 参数 > 环境变量 > memorylog.config.json > 默认值`）：

| 配置项 | 环境变量 | `memorylog.config.json` 键 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| 记忆根目录 | `MEMORYLOG_ROOT` | — | `~/.agent-memory` | 建议放到独立数据盘（如 `E:/AgentMemory`） |
| 软归档行数阈值 | `MEMORYLOG_MAX_LINES` | `maxLines` | `280` | 超过后将最早阶段迁入 `archive_{session_id}.md` |
| 自动提纯模式 | `MEMORYLOG_SUMMARIZER` | `summarizer` | `auto` | `auto` / `self-cli` / `openai` / `rules` |
| 自调用模型覆盖 | `MEMORYLOG_CLI_MODEL` | `cliModel` | 空（沿用默认） | 传给 `codex -m` / `agy --model` / `claude --model` |
| 模型超时（秒） | `MEMORYLOG_MODEL_TIMEOUT` | `modelTimeout` | `22` | 必须小于 Hook 自身超时，给规则降级留余量 |
| OpenAI 兼容端点 | `MEMORYLOG_API_BASE` | `apiBase` | 空 | 例如 `http://127.0.0.1:11434/v1`（Ollama） |
| OpenAI 兼容密钥 | `MEMORYLOG_API_KEY` | `apiKeyEnv`（仅存环境变量名） | 空 | 密钥只放环境变量，**不要明文写进配置文件** |
| OpenAI 兼容模型名 | `MEMORYLOG_MODEL` | `model` | 空 | 例如 `qwen2.5:7b` / `gpt-4o-mini` |

`<memoryRoot>/memorylog.config.json` 示例（不含任何密钥）：

```json
{
  "maxLines": 280,
  "summarizer": "auto",
  "modelTimeout": 22,
  "apiBase": "http://127.0.0.1:11434/v1",
  "apiKeyEnv": "MEMORYLOG_API_KEY",
  "model": "qwen2.5:7b"
}
```

---

## 运行自测

```bash
python -X utf8 -m unittest discover -s hooks/memorylog -p "test_*.py" -v
```

当前共 8 项测试，覆盖：
1. Codex 全生命周期：建档、连续两次压缩旧前缀字节级零改写、`PostCompact -> UserPromptSubmit` 单次回注与二次静默；
2. 超过 280 行自动软归档到 `archive_{session_id}.md` 并写入顶部索引；
3. 模型端点失败时严格 Fail-Open（写 `hook_error.log`、不阻塞、降级保进度）；
4. Antigravity 未存记时遇 `CHECKPOINT` 静默放行，不冷启后台大模型；
5. Antigravity 经 `ManualSave` 存记（两次写入旧前缀字节级零改写）+ 紧接 `/compact` 后 `PreInvocation` 新鲜单次回注（不误报滞后）与次轮静默；
6. Antigravity 存过旧阶段后又聊了新对话却忘了 `/save-memory` 再压缩时，自动触发防滞后护栏文案（申明以较新系统摘要为准）与次轮静默；
7. Codex 经 `ManualSave` 推进游标后，`PreCompact` 自动跳过重复提纯；
8. `MEMORYLOG_INTERNAL=1` 防递归守卫。
