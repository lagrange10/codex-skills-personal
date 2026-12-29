# 个人 Skill 治理仓库

这是跨设备、多 Agent（Codex、Claude Code、Antigravity、WorkBuddy、Cursor）个人 Skill 的唯一信源仓库与同步治理工具，包含 Persona 部署配置。[GitHub 仓库](https://github.com/lagrange10/codex-skills-personal)为公开仓库。`nacos-skill-in-one` 使用 Git 仓库传播版本，不需要运行 Nacos 服务。

每台设备维护自己的仓库工作树；Git 负责跨设备传播版本。本机各 Agent 的发现入口直接链接到同一份仓库源目录，而不是相互串接或复制。Windows 使用 Junction，其他平台使用受支持的目录符号链接。`nacos.config.json` 定义仓库和共享路径，`skill-links.json` 登记 Codex 链接契约；被 Git 忽略的 `nacos.local.json` 保存本机多 Agent 配置，不随仓库发布。实际支持情况取决于各 Agent 的发现机制和运行环境。

## 目录与内容

```text
README.md                       本说明
nacos.config.json               仓库与路径配置
nacos.profile.json              跨设备共享的可移植配置模板（extraSkills / 仓库内 sharedRules / 脱敏 managedHooks）
skill-links.json                Codex 链接契约
skills/personal/                日常高频个人 Skill 唯一信源（默认挂进各 Agent）
setup/                          软件与设备环境配置包（配统一 README.md，按需调用）
hooks/                          跨 Agent 受管生命周期 Hook 套件（含 memorylog）
prompts/                        脱敏后的多 Agent 系统提示词与个人子规则
scripts/                        旧版 PowerShell 工具
```

以下是 Git 当前跟踪的内容，按用途分为日常 Skill、环境配置包和受管 Hook 套件；具体使用方式和限制见各自的 `SKILL.md` / `README.md`：

- 受管 Hook 套件：[`memorylog`](hooks/memorylog/README.md)（跨 Codex / Antigravity / Claude Code / Cursor 的“上稳下活”会话记忆闭环，支持配套 `save-memory` 趁热缓存写记忆、自定义存储目录、280 行软归档与压缩后单次无损回注）。
- 软件与设备环境配置：[`setup/`](setup/README.md)（`easy-computer-use-setup`、`ipad-agent-setup`、`net-guard-kit`、`persona-startup`——默认不占满各 Agent 菜单，换电脑或配环境时按表打开即可，也可按需登记到本机 `nacos.local.json` 的 `extraSkills`）。
- 日常治理与操作：`nacos-skill-in-one`、`orca-handoff`、`save-memory`、`ui-step-index`、`trigger-auto-task`、`windows-drive-space-audit`。
- 学习与研发：`code-coach`、`teach`、`test-skill`、`gof-design-patterns`（已收口创建/结构/行为全部三张能力卡）、`cangjie-skill`。
- 研究与表达：`bbk-research`、`compare-ecommerce-brands`、`html-verify`、`persona-style-kit`、`vesna-style`、`wechat-talk`。

Persona 部署与启动文件统一收录在 [setup/persona-startup/SKILL.md](setup/persona-startup/SKILL.md) 中；部署前阅读相应说明并自行配置本地凭据。

## Python 工作流

以下 `<skill-dir>` 指本仓库的 `skills/personal/nacos-skill-in-one`，`<repo>` 指本机仓库根目录。命令的完整参数和安全流程见 [Skill 指南](skills/personal/nacos-skill-in-one/SKILL.md)。

```powershell
# 初始化已有仓库并按需创建本机 Agent 链接
python -X utf8 <skill-dir>/scripts/manage.py bootstrap --url <url> --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py agents detect --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py agents init --repo <repo> --agents codex,claude-code,antigravity,workbuddy,cursor
python -X utf8 <skill-dir>/scripts/manage.py agents link --repo <repo>          # 预览
python -X utf8 <skill-dir>/scripts/manage.py agents link --repo <repo> --apply  # 应用
python -X utf8 <skill-dir>/scripts/manage.py validate --repo <repo> --all-agents
python -X utf8 <skill-dir>/scripts/manage.py reconcile --repo <repo>

# 跨 Agent 生命周期 Hooks 托管（非侵入式合并，自动备份原配置）
python -X utf8 <skill-dir>/scripts/manage.py hooks list --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py hooks sync --repo <repo>          # 预览
python -X utf8 <skill-dir>/scripts/manage.py hooks sync --repo <repo> --apply  # 应用
python -X utf8 <skill-dir>/scripts/manage.py hooks validate --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py hooks remove memorylog --repo <repo> --apply

# 迁移名称、预览删除及上传预检
python -X utf8 <skill-dir>/scripts/manage.py rename <old> <new> --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py delete <skill> --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py upload-check --repo <repo> --skill <skill>
python -X utf8 <skill-dir>/scripts/manage.py repo-description --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py repo-description --repo <repo> --set "<description>"

# 接入远端更新；或直接预览自定义 Agent 目录的链接迁移
python -X utf8 <skill-dir>/scripts/update-personal-skills.py --repo <repo>
python -X utf8 <skill-dir>/scripts/migrate-agent-skills.py --source <sourceRoot> --canonical-root <sourceRoot> --destination <agentSkillsRoot> --max-depth 1
```

删除默认只预览，确认目标和影响后才加 `--apply`。迁移链接默认只预览；确认无冲突后才加 `--apply`。同步遇到本地改动或链接冲突时保留相关内容并报告，不覆盖已有数据。根目录 `scripts/*.ps1` 为旧版 PowerShell 工作流，保留用于兼容；跨 Agent 治理优先使用上述 Python 命令。

每次上传推送 GitHub，包括 `upload`、`adopt`、`delete` 和 `rename` 等流程，都要核对仓库 About 主描述与当前 Skill 和核心能力是否一致；如需更新，提交前说明新文案，推送成功后更新并回读验证。`repo-description --offline` 跳过网络操作；非 GitHub remote 跳过描述操作。GitHub 认证交由现有登录机制处理，不在仓库保存凭据。
