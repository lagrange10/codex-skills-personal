# 个人系统提示词与子规则（脱敏公开版）

这里收录了我日常在 Codex、Claude Code、Antigravity、Cursor 之间共用的全局系统提示词与各子规则文件。所有本机绝对路径、用户名、项目代号、内部工具名和个人身份标识均已脱敏为通用占位符，可直接参考结构或替换回自己的本地路径使用。

## 目录结构

```text
prompts/
├── AGENTS.md                           # Codex 全局入口（Claude Code 通过 @~/.codex/AGENTS.md 复用）
├── GEMINI.md                           # Antigravity 全局入口（仅保留共享规则指针）
├── CLAUDE.md                           # Claude Code 入口与 Junction 解析约定
└── rules/
    ├── expression-style.md             # 个人表达与技术说明规范（唯一信源，含句法开关与工程正反对照）
    ├── coding-style.md                 # 个人通用与 Unity C# 编码风格（唯一信源）
    ├── p4-workflow.md                  # Perforce 工作流与高风险操作审批
    ├── search-unity.md                 # Unity / P4 Client 的 ripgrep 搜索约定
    ├── unity-workflow-personal.md      # Unity 客户端个人工作流（由项目规则脱敏泛化）
    └── references/
        └── csharp-type-guardrails.md   # Unity 2022.3 + C# 9.0 无垫片防错护栏模板
```

## 占位符约定

- `~/.codex/...`：本机 Codex 配置目录（原为绝对用户路径）。
- `<skills-repo>/...`：个人 Skill 仓库根目录。
- `<project>` / `<im-mcp>` / `<hot-reload-tool>` / `@<owner>`：具体项目、内部通知 MCP、热重载工具和日志标识的脱敏占位。
