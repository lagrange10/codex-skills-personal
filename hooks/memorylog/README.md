# MemoryLog — 跨 Agent 自动化会话记忆闭环

一套零第三方依赖（纯 Python 3.10+ 标准库）的本地会话记忆 Hook 套件，覆盖 **Codex CLI**、**Antigravity (`agy`)**、**Claude Code** 和 **Cursor**。通过生命周期钩子实现“**自动建档 → 增量提纯与软归档 → 压缩后自动回读注入**”，避免长对话触发上下文压缩后模型失忆、重复踩已排雷的坑！

---

## 核心设计

### 1. “上稳下活”双区结构 + 程序化拼接

每个会话独立维护 3 份本地文件，集中存放在你指定的记忆根目录（默认 `~/.agent-memory`，支持改到任意盘符如 `E:/AgentMemory`），**彻底不污染项目工作区（Git / Perforce）**：

```text
<memoryRoot>/
├── hook_error.log                                  # 异常与降级日志（严格 fail-open）
└── <agent>/<project-slug>/<session_id>/
    ├── log_{session_id}.md                         # 主记忆文件（上稳下活）
    ├── archive_{session_id}.md                     # 超过警戒线后自动归档的冷记忆
    └── state_{session_id}.json                     # 增量游标、阶段计数与回注标记
```

主记忆文件 `log_{session_id}.md` 分为三部分：
1. **顶部优先级铁律（固定不变）**：任何冲突一律以底部 `【当前生效真相面板】` 为唯一事实基准。
2. **上半区 `【历史探索里程碑】`（只追加，稳前缀）**：每次仅在 `<!-- APPEND_MILESTONE_HERE -->` 前由脚本代码程序化追加 `### [阶段 N]` 因果胶囊（`[已采纳|已证伪|已搁置|待验证]`），**旧阶段区块字节级 100% 零改写**。
3. **下半区 `【当前生效真相面板】`（动态修剪）**：位于文件最末尾，每次直接覆盖修剪过时状态，只留当前目标、已锁定决策、已排雷禁区、关键路径与下一步待办。

当 `log_{session_id}.md` 超过 **280 行**（可配置）时，自动将最早的已结案阶段整块迁入 `archive_{session_id}.md`，并在主文件顶部保留归档索引。

### 2. 多 Agent 能力矩阵与 Antigravity 补齐策略

不同 Agent 原生 Hook 能力差异很大，本套件用**统一内核 + 分平台适配器**自动抹平差异：

| Agent | 配置文件 | 生命周期挂载方式 | 压缩后回注机制 |
| :--- | :--- | :--- | :--- |
| **Codex CLI** | `~/.codex/hooks.json` | `SessionStart` + `PreCompact` + `PostCompact` + `UserPromptSubmit` | `PostCompact` 无上下文注入字段；通过 `SessionStart(compact)` 或 `UserPromptSubmit` 检测 `pending_reinject` 单次回注并清零（普通回合 0 开销） |
| **Antigravity** | `~/.gemini/config/hooks.json` | `SessionStart` + `Stop` + `PreInvocation` | 原生无 `PreCompact` / `PostCompact`；通过 `Stop` 轻量增量落盘 + `PreInvocation` 快速扫描 `transcript.jsonl` 中的 `CHECKPOINT` 事件补提纯并单次注入 `injectSteps` |
| **Claude Code** | `~/.claude/settings.json` | `SessionStart(startup/compact)` + `PreCompact` + `PostCompact` | 原生 `SessionStart(matcher="compact")` 通过 `additionalContext` 回注 |
| **Cursor** | `~/.cursor/hooks.json` | `sessionStart` + `preCompact` | 建档 + 压缩前自动落盘留底 |

> **为什么 Antigravity 要这样设计？**
> 1. 实测 Antigravity 不提供 `PreCompact` / `PostCompact`，压缩发生时会在 `transcript.jsonl` 写入 `type == "CHECKPOINT"` 的系统步骤。
> 2. 为了避免每轮对话在 `Stop` 等待模型卡顿，`Stop` 默认走**毫秒级规则提纯**即时留底（可通过 `MEMORYLOG_STOP_SUMMARIZER=auto` 改为每次调模型）；平时 `PreInvocation` 只扫描 `transcript.jsonl` 新增字节是否含 `"CHECKPOINT"`，毫秒级放行、0 重复注入；只有抓到新 `CHECKPOINT` 时才补提纯尾巴并单次回注。

### 3. 三层提纯策略 + 严格 Fail-Open

支持 4 种 `--summarizer` / `MEMORYLOG_SUMMARIZER` 模式：
- `auto`（默认）：如果配置了 OpenAI 兼容端点优先用端点；否则自动调用当前 Agent 自身 CLI 非交互提纯（`codex exec --ephemeral` / `agy --print` / `claude -p`，自带 `MEMORYLOG_INTERNAL=1` 防套娃递归）；超时或失败时**自动降级为毫秒级规则提纯**并写 `hook_error.log`，**绝不阻塞主会话、也不丢本次增量**！
- `self-cli`：强制调用当前 Agent 自身 CLI 提纯（失败降级规则）。
- `openai`：调用任意 OpenAI 兼容 `/chat/completions` 接口（小模型/本地 Ollama/vLLM 均可，失败降级规则）。
- `rules`：纯本地毫秒级规则提纯，零网络请求、零 Token 消耗。

---

## 快速上手（3 分钟接入）

### 方式一：通过 `nacos-skill-in-one` 一键托管（推荐）

`nacos-skill-in-one` 的 `hooks` 子命令采用**非侵入式精准合并**，只管理自己的受管条目，**100% 保留你现有的其他钩子**（如 `orca`、`persona`、自定义 lint 等），写盘前还会自动备份原配置！

1. 在本机仓库根目录的 `nacos.local.json`（该文件已被 `.gitignore` 忽略，不会泄露个人路径）中添加 `managedHooks`：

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

> macOS / Linux 用户可以把 `memoryRoot` 设为 `"~/AgentMemory"` 或省略（默认 `~/.agent-memory`）。

2. 预览变更并应用：

```bash
# 查看仓库里可用的 Hook 套件
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py hooks list --repo .

# 预览将写入各 Agent 配置文件的受管钩子（不写盘）
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py hooks sync --repo .

# 确认无误后应用（自动备份原配置）
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py hooks sync --repo . --apply

# 校验接入完整性与目录可写性
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py hooks validate --repo .
```

> **Codex 特别提示**：首次在 `~/.codex/hooks.json` 新增钩子后，进入 Codex CLI 运行 `/hooks` 确认信任新增的命令钩子，即可生效。

3. 如需卸载（只精准摘除 MemoryLog 条目，不碰任何其他钩子）：

```bash
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py hooks remove memorylog --repo . --apply
```

### 方式二：手工单独接入（不依赖 `nacos-skill-in-one`）

直接把 `hooks/memorylog/` 目录放到本机任意位置，按 [hook.json](hook.json) 中的事件结构填入目标 Agent 的配置文件，将 `{python}`、`{script}`、`{memoryRoot}` 替换为本机实际路径即可。

---

## 可选自定义配置

除命令行参数外，还支持**环境变量**或 `<memoryRoot>/memorylog.config.json` 文件（优先级：`CLI 参数 > 环境变量 > memorylog.config.json > 默认值`）：

| 配置项 | 环境变量 | `memorylog.config.json` 键 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| 记忆根目录 | `MEMORYLOG_ROOT` | — | `~/.agent-memory` | 建议放独立数据盘（如 `E:/AgentMemory`） |
| 软归档行数阈值 | `MEMORYLOG_MAX_LINES` | `maxLines` | `280` | 超过后将最早阶段迁入 `archive_{session_id}.md` |
| 提纯模式 | `MEMORYLOG_SUMMARIZER` | `summarizer` | `auto` | `auto` / `self-cli` / `openai` / `rules` |
| Antigravity Stop 提纯模式 | `MEMORYLOG_STOP_SUMMARIZER` | `stopSummarizer` | `rules` | `Stop` 默认毫秒级规则留底；改 `auto` 则每轮调模型 |
| 自调用模型覆盖 | `MEMORYLOG_CLI_MODEL` | `cliModel` | 空（沿用默认） | 传给 `codex -m` / `agy --model` / `claude --model` |
| 模型超时（秒） | `MEMORYLOG_MODEL_TIMEOUT` | `modelTimeout` | `22` | 必须小于 Hook 自身超时，留足规则降级时间 |
| OpenAI 兼容端点 | `MEMORYLOG_API_BASE` | `apiBase` | 空 | 例如 `http://127.0.0.1:11434/v1`（Ollama） |
| OpenAI 兼容密钥 | `MEMORYLOG_API_KEY` | `apiKeyEnv`（仅存环境变量名） | 空 | 密钥只放环境变量，**不要明文写进配置文件** |
| OpenAI 兼容模型名 | `MEMORYLOG_MODEL` | `model` | 空 | 例如 `qwen2.5:7b` / `gpt-4o-mini` |

`<memoryRoot>/memorylog.config.json` 示例（不含任何密钥）：

```json
{
  "maxLines": 280,
  "summarizer": "auto",
  "stopSummarizer": "rules",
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

测试覆盖：自动建档、连续两次压缩前缀字节级零改写、超 280 行软归档与索引、模型失败 Fail-Open 写 `hook_error.log` 并规则降级、Codex 回注闭环、Antigravity `Stop + CHECKPOINT` 回注闭环，以及 `MEMORYLOG_INTERNAL=1` 防递归守卫。
