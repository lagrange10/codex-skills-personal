---
name: nacos-skill-in-one
description: "管理个人 Skill 仓库、跨 Agent 共享规则与生命周期 Hooks 的跨设备同步治理（支持 Codex、Claude Code、Antigravity、WorkBuddy、Cursor 等）：支持本机多 Agent 联动链接、规则与 Hooks 非侵入合并/校验/移除、改名、删除，以及 Git 仓库的初始化、纳管、上传预检发布、同步维护 GitHub 仓库主描述和跨平台安全同步。"
---

# GitHub Skill Sync Workflow

这里的 `nacos-skill-in-one` 是同步治理入口；实际媒介是 GitHub/Git 仓库，不要求运行 Nacos 或购买 MSE。

## Authority

- Repository and shared contract: `<repo>/nacos.config.json`
- Machine-local multi-Agent config (gitignored): `<repo>/nacos.local.json`（记录本机启用的 Codex、Claude Code、Antigravity、WorkBuddy、Cursor 等发现目录，不随 Git 推送）
- Canonical content: `paths.sourceRoot` in the config
- Local Codex discovery: `paths.codexSkillsRoot/personal` in the config
- Link contract: `<repo>/skill-links.json`

每个 Skill 只有一个确定的可编辑源目录；同一台机器上的 Codex、Claude Code 等所有发现入口直接链接到该真实源目录，不从一个 Agent 的发现入口串接到另一个入口，也不复制 Skill 内容。已纳管的个人 Skill 以本机 `paths.sourceRoot` 中的仓库目录为源；项目 Skill 和未纳管的本地 Skill 保留各自明确选定的原始源，不擅自纳入个人仓库。

跨机器时 Git 远端是版本权威，每台机器需要自己的仓库工作树；Git 通过 push/pull 传播版本，不能把不同电脑上的工作树描述为同一个物理文件或实时共享。本机所有 Agent 仍链接到本机仓库中的同一个源；如要求多机实时共享同一物理文件，必须另行使用受支持的共享存储及链接或挂载机制。

## Link contract

仓库根目录的 `skill-links.json` 是事实来源清单：仓库 `skills/personal/` 下的每个 Skill 默认必须映射为本机发现目录下的 Junction。未进入仓库的本地 Skill 必须显式列入 `localOnlySkills`，否则视为未治理状态。

接入只允许目录链接：Windows 本地目录使用 Junction，其他平台使用受支持的目录符号链接；禁止将 Skill 复制到 Agent 发现目录，禁止使用旧脚本的 `-Copy` 参数。普通目录、同名不同源和错误链接均作为冲突报告，未经用户明确批准不得覆盖或移除。

## Mode parameters

Use an explicit mode when the user provides one:

| 参数 | 行为 |
| --- | --- |
| `bootstrap` | 在新电脑初始化或克隆 Skill 仓库，生成配置并准备本地发现目录。 |
| `upload` | 执行上传方流程；由 AI 预检并自动选择安全可行的上传媒介。 |
| `adopt <skill>` | 将本机现有的本地 Skill 纳入仓库治理，迁入唯一信源、建立 Junction，并默认提交推送到 GitHub。 |
| `sync` | 先检查本地与远端冲突，再同步可安全更新的 Skill，建立 Junction 并报告阻塞项。 |
| `rename <old> <new>` | 在仓库和本机发现目录同时迁移 Skill 目录；旧 Junction 移到可恢复备份目录。 |
| `delete <skill>` | 备份后删除纳管 Skill：移除各 Agent 的本机发现入口、删除仓库源目录、同步清单并提交推送。 |
| `migrate-agent` | 在同一台机器的 Agent 之间接入 Skill；默认预览，确认无冲突后建立发现入口，不上传 Git。 |

典型调用：`$nacos-skill-in-one upload`、`$nacos-skill-in-one adopt <skill>`、`$nacos-skill-in-one sync`、`$nacos-skill-in-one rename <old> <new>`、`$nacos-skill-in-one delete <skill>`。

未提供参数时按语境选择：

- 出现“上传、发布、提交、推送、把修改同步给其他电脑”等意图，选择 `upload`。
- 出现“纳入治理、加入仓库、接管本地 Skill、登记 Skill”等意图，选择 `adopt <skill>`。
- 出现“同步、拉取、更新、接入本机、从仓库恢复”等意图，选择 `sync`。
- 出现“改名、重命名目录、迁移 Skill 入口”等意图，选择 `rename`，并自动完成仓库目录与本机 Junction 迁移。
- 出现“删除、移除、下架、卸载某个 Skill”等意图，选择 `delete <skill>`。只有用户明确点名 Skill 且确认删除仓库源目录时执行；仅要求“去掉本机入口”时先澄清，不按语境自动删除。
- 出现“把 Skill 从一个 Agent 复制、迁移或接入另一个 Agent”等意图，选择 `migrate-agent`；实际 Agent 支持的发现目录和运行环境以当前文档与现场为准。
- 只有“修改 Skill”但没有发布或接入意图时，不执行外部变更；先询问用户要上传还是仅保留本地修改。
- 语境同时包含上传和接入两个方向时，按“先上传、再接入”的顺序执行，并在上传完成后重新确认接入目标。

显式参数优先于语境推断；参数与用户明确意图冲突时停止并说明冲突。

任何会改变仓库 Skill 集合或 Codex 受管发现入口的流程，都必须自动维护 `skill-links.json`；`upload`、`adopt`、`rename`、`delete` 和 `sync` 在结束前都要重新检查清单，不能只修改 Skill 文件而留下过期登记。其他 Agent 的本机入口不属于该清单的现有范围。

## 跨 Agent 接入：migrate-agent

此模式只为目标 Agent 建立本机发现入口，保留原 Skill 及其配套文件作为唯一信源；它不执行 `git pull`、上传、adopt、删除或覆盖，也不改变 `skill-links.json` 的 Codex 治理语义。

1. 根据用户指定的源 Agent、目标 Agent 和工作区确定范围。核对目标 Agent 当前文档支持的发现位置、名称、frontmatter 和符号链接行为；区分个人、项目和插件 Skill。插件或运行时绑定的 Skill 仅在目标 Agent 的对应能力已确认可用时接入，不能把 Codex 私有工具当成 Claude Code 能力。
2. 先确定并核验唯一真实源，再枚举实际源文件并识别同名 Skill。已纳管个人 Skill 必须选择本机仓库的 `paths.sourceRoot`，不得选择其他 Agent 的发现目录作为权威源；未纳管 Skill 如需跨机器发布，先经授权执行 `adopt`，只做本机接入时可使用已确认的原始源。项目 Skill 接入项目范围，个人 Skill 接入目标用户的个人范围；不要把公司项目 Skill 上传到个人仓库，也不要将项目专用 Skill 默默变成全局 Skill。对于 Windows，使用目录 Junction 直接指向原始 Skill，确保 `scripts/`、`references/` 等配套文件仍可访问。
3. 多 Agent 统一管理可直接通过 `scripts/manage.py agents`（底层调用 `scripts/migrate-agent-skills.py`）执行：先 `detect` 只读查看本机已安装的 Codex、Claude Code、Antigravity、WorkBuddy、Cursor 等目录状态，再用 `init` 生成未跟踪的本机配置 `nacos.local.json`，最后用 `link` 先预览再加 `--apply` 批量接入（支持 `--agent` 与 `--skill` 精确筛选）。脚本支持 `SKILL.md` frontmatter `metadata` 中可选的 `os` / `agents` 兼容过滤，并扫描 Skill 目录内所有 `.md` 文件的越界相对链接；冲突一律报告并保留原状，绝不覆盖普通目录。

```powershell
python -X utf8 <skill-dir>/scripts/manage.py agents detect --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py agents init --repo <repo> --agents codex,claude-code,antigravity,workbuddy,cursor,agents
python -X utf8 <skill-dir>/scripts/manage.py agents link --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py agents link --repo <repo> --apply
python -X utf8 <skill-dir>/scripts/manage.py validate --repo <repo> --all-agents
python -X utf8 <skill-dir>/scripts/manage.py rules sync --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py rules sync --repo <repo> --apply
python -X utf8 <skill-dir>/scripts/manage.py rules validate --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py rules validate --repo <repo> --strict
python -X utf8 <skill-dir>/scripts/manage.py rules diff --repo <repo> [--id <rule-id>]
python -X utf8 <skill-dir>/scripts/manage.py hooks list --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py hooks sync --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py hooks sync --repo <repo> --apply
python -X utf8 <skill-dir>/scripts/manage.py hooks validate --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py hooks remove <hook-id> --repo <repo> --apply
python -X utf8 <skill-dir>/scripts/manage.py profile export --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py profile export --repo <repo> --apply
python -X utf8 <skill-dir>/scripts/manage.py profile apply --repo <repo>
python -X utf8 <skill-dir>/scripts/manage.py profile apply --repo <repo> --apply --sync
```

`profile export` / `profile apply` 用于把 `nacos.local.json` 里安全、可跨设备复用的部分（仓库相对路径 `extraSkills` 如 `setup/easy-computer-use-setup`、仓库内 `sharedRules` 指针、脱敏后的 `managedHooks` 通用参数）导出为入 Git 跟踪的 **`<repo>/nacos.profile.json`**！外部本机路径默认跳过、盘符专属选项（如 `memoryRoot`）自动剥离；新电脑 `profile apply --apply --sync` 会无损合并进本机 `nacos.local.json`（不覆盖已有本机私密条目与盘符路径），并自动串跑 `agents link`、`rules sync` 与 `hooks sync`！

此外，未入 Git 的本机配置 `nacos.local.json` 还支持三项纯本机治理配置（绝不随公开仓库推送）：
- `extraSkills`：登记含公司/本机私密上下文、不宜上传公开仓库的本地 Skill（`name` + `source` + 可选 `agents`），由 `agents link` 和 `validate --all-agents` 与仓库 Skill 一起建 Junction 并校验。
- `sharedRules`：登记共享个人规则文件（`id`、`title`、`path`、`when`、`note`、可选 `agents`），由 `rules sync [--apply]` 以幂等受管区块写入各 harness 的全局规则入口（Codex `AGENTS.md`、Claude Code `CLAUDE.md`、Antigravity `GEMINI.md`、Cursor `~/.cursor/rules/nacos-shared-rules.md`），自动识别已有引用与 `@` include 防重复；同时自动对比仓库 `prompts/rules/*.md` 检测本地副本漂移（含行号与哈希），并告警入口文件里残留的同名旧副本路径！默认 `rules validate` 把漂移标为 `warnings` 不误伤刻意保留的本地新版，加 `--strict` 可把漂移升为失败；看差异直接跑只读 `rules diff [--id <rule-id>]`，先看清再决定留哪边，绝不自动覆盖！`update-personal-skills.py` 同步完成后也会顺手附带只读规则漂移提醒。
- `managedHooks`：登记启用的仓库 Hook 套件（信源位于 `<repo>/hooks/<id>/hook.json`，支持 `id`、`enabled`、`agents`、`options` 如 `memoryRoot` / `maxLines` / `summarizer`），由 `hooks sync [--apply]` 按各 Agent 配置格式非侵入式精准 upsert（自动备份原配置，100% 保留 `orca`、`persona` 等外部钩子），由 `hooks validate` 校验完整性与目录可写性，由 `hooks remove <id> --apply` 精准摘除。

也可直接调用底层 `scripts/migrate-agent-skills.py` 对任意自定义源和目标目录预览/应用（`--source`、`--canonical-root`、`--destination`、`--max-depth`、`--skill`、`--exclude`、`--agent-id`、`--apply`）。完成后再次预览以验证幂等性。

4. 检查每个入口的目标、`SKILL.md`、配套文件和跨 Skill 的相对引用；脚本的 `warnings` 列出在源目录有效、从入口路径直接访问无效的 Markdown 引用。让目标 Agent 先解析 Junction 的真实目标，再基于真实目录读取这些引用，并实际验证；不要仅凭添加说明就声称引用已可用。Claude Code 中个人同名 Skill 优先于项目 Skill，冲突必须明确处理，不能误报为已接入。按目标 Agent 文档重启或新建会话，核对该 Agent 的实际发现结果和至少一个涉及配套文件的 Skill。链接创建成功本身不代表目标 Agent 已加载，也不代表另一个 Agent 的工具、授权、Hook 或插件已迁移。
5. 记录来源、目标、已接入数量、同名冲突、无法兼容的工具以及验证结果。发现依赖绝对路径或 Agent 专属工具的 Skill，保留原文并报告限制；仅在用户授权修改该 Skill 时进行适配。

参考：[Claude Code Skill 发现范围与符号链接](https://code.claude.com/docs/en/skills)、[Codex Skills](https://developers.openai.com/codex/skills/)。

## 纳入治理：adopt

`adopt <skill>` 用于把当前 Codex 发现目录中的本地 Skill 接入仓库治理。它只处理指定 Skill，不扫描或迁移其他本地 Skill；默认完成本地接入、校验、有限范围的 Git 提交与 GitHub 推送。只有用户明确说“仅本地纳管”“不要上传”或等价指令时，才保留待上传变更而不推送。

1. 将 `<skill>` 解析为 Skill 名称或本地 Skill 目录。优先检查用户给出的路径，其次检查 `<paths.codexSkillsRoot>\personal\<skill>`；目录名必须符合小写字母、数字和连字符组成的 Skill 命名规则。
2. 如果目标已经位于 `<paths.sourceRoot>\<skill>`，先校验它已经是仓库信源；如果发现目录已是指向该路径的 Junction，报告“已纳入治理”并停止，不重复迁移。
3. 读取目标目录的 `SKILL.md` 并运行 `quick_validate.py`。缺少 `SKILL.md`、frontmatter 无效或目录不符合 Skill 结构时停止，不把不完整目录纳入治理。
4. 检查仓库工作区和目标路径。仓库中已存在同名 Skill 时停止，不覆盖现有信源；发现其他未提交改动时保留它们，只对本次目标建立明确的变更清单。
5. 一次性将本地 Skill 迁入 `<paths.sourceRoot>\<skill>`，逐文件校验内容与原目录一致。迁入后仓库目录是唯一可编辑信源；备份仅用于恢复，不得作为 Agent 发现入口或日常编辑源。
6. 将原发现目录或原 Junction 移到 `<paths.backupRoot>\<skill>-<timestamp>` 作为可恢复备份；不得删除原目录，也不得删除 Junction 指向的外部目标。跨卷移动时先复制并校验，再保留原位置的可恢复备份。
7. 在 `<paths.codexSkillsRoot>\personal\<skill>` 创建指向仓库源目录的 Junction，并用 `python <skill-dir>/scripts/manage.py validate --repo <repo>` 验证。
8. 从 `skill-links.json.localOnlySkills` 移除该 Skill（如果存在），再执行 `reconcile`；保留其他真实存在的 `localOnlySkills`，不得为了纳入一个 Skill 改写无关条目。
9. 运行 `git diff --check` 和目标 Skill 校验，只暂存新 Skill 目录及 `skill-links.json`；随后按“上传共同预检”和 Git 优先策略完成该目标的提交与推送。提交前说明目标仓库、分支、文件清单和选定媒介；远端已前进、认证失败、内容审查失败或推送被拒绝时停止，不把失败静默降级为本地完成。

`adopt` 是显式的本地迁移操作。若原目录存在未保存的编辑器内容、目标路径冲突、内容校验不一致或备份无法创建，停止并报告阻塞点，不强行覆盖或删除。

## 删除纳管 Skill：delete

`delete <skill>` 是破坏性操作，只在用户明确点名 Skill 且确认删除仓库源目录时执行。用户只说“去掉本机入口”“不再显示”时先澄清是移除入口还是删除纳管 Skill；本模式不根据语境自动推断为删除。

1. 将 `<skill>` 解析为仓库 `paths.sourceRoot` 下的目录名，名称必须符合小写字母、数字和连字符规则。未纳管目录、普通目录副本或仅存在于其他 Agent 发现目录的 Skill 不作为默认目标；确需删除本机未纳管 Skill 时，要求用户明确说明并加 `--allow-local-only`。
2. 预检仓库状态：`git status --short` 只允许目标 Skill 目录和 `skill-links.json`；目标目录存在未提交改动时，列出变更并确认它们会随删除一起提交，未确认则停止。远端分支已前进时先执行 `git pull --ff-only`，出现分叉或冲突时停止。
3. 先预览，不写盘：

```text
python <skill-dir>/scripts/manage.py delete <skill> --repo <repo>
```

预览必须列出备份路径、将移除的本机入口、将删除的仓库源目录和 `skill-links.json` 的变化。

4. 用户确认后追加 `--apply` 执行。脚本按顺序处理：
   - 将仓库源目录复制到 `paths.backupRoot\<skill>-<timestamp>`，校验备份文件数与源一致且包含 `SKILL.md`；备份失败时停止，不删除源。
   - 只移除解析目标等于该源目录的目录链接（含指向该源的悬空链接），自动覆盖本机 `nacos.local.json` 中已配置的全部 Agent 以及 Codex、`.claude/skills`、`.gemini/config/skills`（Antigravity）、`.workbuddy/skills`（WorkBuddy）、`.cursor/skills` 和 `.agents/skills` 中的同名入口。
   - 删除仓库源目录。
   - 从 `skill-links.json` 的 `localOnlySkills` 移除该名称（如果存在）。
5. 普通目录、同名不同源、错误链接或指向外部目标的入口一律报告冲突并保留，不删除。
6. 执行 `python <skill-dir>/scripts/manage.py validate --repo <repo>` 和 `git diff --check`，确认只剩目标 Skill 的删除与清单变化；出现新的缺失链接或未登记条目时停止，不提交。
7. 只暂存目标 Skill 路径和 `skill-links.json`，按“上传共同预检”和 Git 优先策略提交并推送。提交说明写明删除的 Skill 名称和备份位置。推送失败时保留本地删除并报告，不得声称远端已删除。
8. 交付 commit SHA、删除的文件数、备份路径、移除的本机入口清单和校验结果。

不要用 `sync` 的缺失修复逻辑恢复已删除的 Skill；需要恢复时从备份目录或 Git 历史取回。删除后其他 Agent 需重启或新建会话才能刷新发现结果。

## 自动维护 `skill-links.json`

Skill 内部自动执行清单对账，让 `skill-links.json` 与当前本机发现目录保持一致；该步骤不作为用户命令，不迁移 Skill、不删除文件、不自动推送远端。

1. 读取 `nacos.config.json`、`skill-links.json`、仓库 `paths.sourceRoot` 和发现目录 `<paths.codexSkillsRoot>\personal`。
2. 枚举仓库源目录下的个人 Skill，以及发现目录下的一级 Skill 目录；忽略 `legacyPaths` 指向的历史入口和仓库外无关目录。
3. 对每个仓库 Skill 校验发现目录是否为指向对应源目录的 Junction；缺失、普通副本或目标错误只报告问题，由 `adopt` 或 `sync` 修复，不在 `reconcile` 中强行覆盖。
4. 将“存在于发现目录、但不在仓库源目录”的 Skill 名称去重、排序后写入 `localOnlySkills`；已不存在的旧条目移除。保留 `schemaVersion`、路径、链接类型和 `legacyPaths` 等无关字段。
5. 清单内容没有变化时不写文件；有变化时只修改 `skill-links.json`，随后运行 Python `manage.py validate` 并报告新增、移除和未解决的链接问题。
6. `upload` 必须在检查待上传文件前自动执行清单对账；如果清单发生变化，将 `skill-links.json` 与本次 Skill 变更放入同一次提交。`adopt`、`rename` 和 `sync` 完成本地处理后也必须自动执行它。

清单对账只登记实际存在的本地额外 Skill，不把不存在的名称长期留在 `localOnlySkills`，也不把仓库 Skill 同时登记为 `localOnlySkills`。

## 首次使用

Agent 首次使用时先读取现有 `nacos.config.json`；缺失时只向用户询问仓库 URL（或 owner/name）和本机仓库目录，其余路径使用默认值并展示后再写入。

1. 先用 Git Credential Manager 或 `gh auth login` 完成 GitHub 登录，不把凭证写入配置。
2. 已有仓库时执行：`python <skill-dir>/scripts/manage.py bootstrap --url <url> --repo <local-root>`（克隆后默认自动初始化本机 `nacos.local.json` 并为本机探测到的已安装 Agent 建立目录链接；可用 `--agents codex,claude-code,antigravity,workbuddy` 指定范围，或加 `--no-link` 仅克隆）。公开仓库无需额外凭证。
3. 需要新建 GitHub 仓库时执行：`python <skill-dir>/scripts/manage.py bootstrap --repo <local-root> --github-name <owner/name> --visibility public|private --create`；默认 `private`，公开发布必须显式指定 `--visibility public`。
4. 脚本生成的 `nacos.config.json` 是该电脑的路径配置；跨电脑只需为每台电脑设置自己的 `LocalRoot`，仓库内的相对源目录保持不变。

GitHub 地址先用 `python <skill-dir>/scripts/manage.py probe --url <url>` 探测。不可达时不要反复等待或覆盖本地目录，向用户给出三项选择：修复 VPN/代理后重试、改用可达镜像 URL、或使用 `--offline` 先建立本地仓库并将 `repository.status` 标记为 `pending`，网络恢复后再绑定远端。

配置至少包含：`repository.url`、`repository.branch`、`repository.visibility`、`repository.status`、`paths.sourceRoot`、`paths.codexSkillsRoot`、`paths.backupRoot` 和 `linkType`。

## 上传内部策略

用户视角只有 `upload`。用户请求上传后，AI 先完成只读预检，再自动选择上传媒介；不要要求用户选择 `browser`、`gh` 或 `git`，也不要把内部媒介名当作命令参数暴露给用户。

| 方式 | 适用条件 | 行为和取舍 |
| --- | --- | --- |
| `git` | 本地仓库可访问，或可以在本机完成 Git 配置 | 首选；优先帮助用户确认 Git、PATH、仓库 remote 和凭证，再用标准 Git 提交流程。 |
| `gh` | Git 配置或 Git 上传无法完成，且 GitHub remote 的 `gh auth status` 通过 | 最后命令行兜底；使用 GitHub API 上传，不要求本地 Git checkout。 |
| `browser` | Git 与 `gh` 都无法完成，且已有登录的 GitHub 浏览器会话 | 最后兜底；通过网页查看 diff 并提交。 |

选择顺序固定为：先检查并配置 `git`，再使用 `git`；Git 配置或上传确实无法完成时，进入 `gh`；`gh` 仍无法完成时，最后进入 `browser`。每个候选最多处理一次明确的失败原因，不循环重试同一失败路径。最终交付中说明实际采用的媒介和失败候选，但不要求用户参与媒介决策。

## Git 优先配置流程

进入 `upload` 后，先检查 `git --version`、仓库根目录、当前分支、remote 和认证状态。

1. Git 命令不在 PATH 时，先查找本机已有安装并为当前流程补齐 PATH；如果确实未安装，优先引导或协助安装到用户指定的 E 盘位置，再重新检查。安装过程不得覆盖已有 Git 配置，也不得索取或记录密码、Token。
2. Git 可执行但仓库未初始化时，确认目标仓库和本地根目录后初始化或绑定 remote；已有仓库不得覆盖未提交改动。
3. remote 存在但认证失败时，优先使用 Git Credential Manager 或用户已配置的凭证完成 `git ls-remote` 验证；不要把凭证拼入命令参数。
4. Git 配置成功后，回到上传共同预检和 `git` 上传流程；只有安装受阻、用户拒绝配置、认证无法完成或远端明确拒绝时，才进入 `gh`。

Git 配置检查只对当前任务需要的仓库生效。不要因为一次上传失败修改全局 Git 用户身份、代理或其他无关配置；需要用户凭证或选择时暂停并说明具体阻塞点。

## 上传共同预检

无论使用哪种方式，都必须先执行：

1. 读取 `<repo>\nacos.config.json`，解析远端 URL、分支、`paths.sourceRoot` 和目标 Skill 相对路径；上传源只能是仓库信源目录，不能是 `.codex\skills` 发现目录的副本。
2. 先执行 `reconcile`；如果 `skill-links.json` 发生变化，将它纳入本次变更清单。
3. 确认目标文件清单：单目标上传只包含该 Skill 目录内的预期文件及必要的 `skill-links.json`；全量上传包含所有检测到变更的个人 Skill 目录及清单文件，除此之外不得混入其他文件。没有实际变更时停止上传。
4. 运行 `python <skill-dir>/scripts/manage.py upload-check --repo <repo>`（检查分支、远端前进、`git diff --check`、frontmatter 与常见密钥/私网泄露），并运行 `quick_validate.py`；若仓库没有该脚本，执行等价的 frontmatter、文件存在性和脚本语法校验，并明确记录替代校验。
5. 检查 diff 或待上传内容，不得包含公司代码、内部路径、凭证、Token 或不属于本 Skill 的文件。
6. 读取远端当前提交或目标文件版本，发现远端已前进且本地基于旧版本时停止，不覆盖远端改动。
7. 每次会推送 GitHub 的流程（包括 `upload`、`adopt`、`delete`、`rename`）均读取仓库主描述：优先执行 `python -X utf8 <skill-dir>/scripts/manage.py repo-description --repo <repo>`，或使用 `upload-check` 的 `githubRepo` / `githubDescription` 输出。对照仓库当前 Skill 列表和核心能力判断描述是否明显滞后；范围变化或描述过时则起草简洁准确的新描述。非 GitHub remote 跳过。
8. 在实际提交前向用户说明目标仓库、分支、文件清单、AI 选定的上传方式和拟更新的主描述；提交后记录 commit SHA、Skill 名称和验证结果。

### 上传目标解析

用户只提供 `upload` 而未指定 Skill 时，按以下顺序解析目标：

1. 使用用户消息、Skill mention、文件路径或最近明确上下文中指向的 Skill；编辑器截图只能作为线索，不能替代已保存的本地文件。
2. 没有明确目标时，优先用 `git status --short -- <paths.sourceRoot>` 和 `git diff` 识别仓库信源目录下发生变化的 Skill，忽略 `.codex\skills` 发现目录副本。
3. 只有一个 Skill 有变更时自动选定；多个 Skill 有变更时全部纳入本次上传，并在提交前列出 Skill 名称和文件清单作为审计记录，不询问用户是否缩小范围。
4. Git 尚未配置完成时，先完成 Git 优先配置流程；随后重新执行目标解析。若 Git 仍不可用，才用远端文件版本与本地信源对比作为降级检测。
5. 没有已保存变更时停止上传并报告“未发现可上传变更”。不得因为当前加载的是 `nacos-skill-in-one` 就默认把治理入口自身当作上传目标。

未保存的编辑器内容无法被 Git 或远端对比感知；发现编辑器有未保存标记时，提示用户保存后再继续。

## Browser 内部上传

AI 进入 `browser` 兜底路径时：

1. 使用已登录的 GitHub 浏览器会话打开目标仓库和目标分支；不要索取、读取或记录密码、Token、验证码。
2. 逐个查看目标文件的远端版本，使用网页编辑或新增文件功能写入本地信源内容；不要通过网页修改其他文件。
3. 在提交前查看网页 diff，确认文件路径、内容和行数正确；目标分支允许直接提交时提交配置分支，否则创建分支并发起 PR。
4. 提交成功后重新打开目标文件或提交详情，确认 commit SHA 和文件范围。

浏览器未登录、无法访问仓库或网页提交失败时，记录失败原因并停止，不重复点击或循环重试。

## gh 内部上传

AI 只有在 Git 配置或 Git 上传无法完成时才进入 `gh` 命令行路径：

1. 先执行 `gh auth status`，并根据 `repository.url` 确认 host、owner、repo 和目标分支；认证失败时停止，不读取认证信息。
2. 优先使用 GitHub Contents API：先读取目标文件当前 `sha`，再以 UTF-8 文件内容的 Base64 作为 `content`，调用 `PUT /repos/{owner}/{repo}/contents/{path}`；更新时必须带远端 `sha`，新增文件不得伪造 `sha`。
3. 多文件或需要分支/PR 时，使用 GitHub Git Database API 创建 blobs、tree、commit 和 ref，或明确改用 `git`；不得用多个独立提交掩盖一次 Skill 更新。
4. API 返回成功后重新读取目标文件和提交详情，确认目标分支、commit SHA、文件路径及文件数量；目标分支受保护时创建分支并发起 PR。

不要把 Token、完整认证配置或未经审查的本地目录内容拼入命令参数。API 返回冲突、权限不足、非 GitHub remote 或网络失败时记录原因并进入下一候选或报告阻塞。

## git 内部上传

AI 进入 `git` 首选路径时：

1. 确认 `git --version`、仓库 remote、当前分支和工作区状态；先用 `git diff --check` 检查空白错误。
2. 只对目标 Skill 文件及 `reconcile` 产生的 `skill-links.json` 执行 `git add -- <paths>`，再次检查 `git diff --cached --name-status` 和 staged diff，禁止混入其他工作区改动。
3. 远端分支有更新时先执行 `git pull --ff-only`；出现分叉、冲突或认证失败时停止，不使用 force push。
4. 创建清晰提交并推送配置中的目标分支；目标分支受保护或 push 被拒绝时，记录原因并进入 `gh`，必要时再进入 `browser` 创建分支和 PR。
5. 推送后读取远端 log 或 PR，确认 commit SHA、Skill 名称、文件清单和验证结果。

Git 配置、Git 上传和 `gh` 均不可用时，记录各自失败原因，最后检查 `browser` 是否适用；remote 不是 GitHub 时跳过 `gh`，直接检查 `browser` 是否适用。

## 目录迁移

用户要求更名时，`nacos-skill-in-one rename <old> <new>` 必须作为一次迁移完成：

1. 执行 `python <skill-dir>/scripts/manage.py rename <old> <new> --repo <repo>`。
2. 脚本将仓库目录和 frontmatter 一起改名，备份 Codex 旧 Junction 并同步迁移本机所有已配置及已知 Agent（Codex、Claude Code、Antigravity、WorkBuddy、Cursor、`.agents`）中指向旧源的链接，避免留下悬空死链。
3. 运行接入方流程并校验新路径、目标和提交号。

此流程不复制 Skill 内容；迁移后仓库新目录仍是唯一信源。

## 上传方：发布 Skill

上传方负责把变更写入唯一信源：

1. 只在仓库的 `skills/personal/<skill-name>/` 编辑。
2. 确认内容不包含公司代码、内部路径、凭证、Token 或公司专属流程。
3. 按“上传内部策略”和“上传共同预检”完成媒介选择与校验。
4. 确认目标仓库和文件清单后，按 AI 选定的方式提交；配置分支通常为 `main`，受保护时自动改走分支/PR流程。
5. 代码推送成功后，若主描述需要更新，执行 `python -X utf8 <skill-dir>/scripts/manage.py repo-description --repo <repo> --set "<description>"`，并再次读取确认。命令通过 `gh repo edit`（GitHub PATCH `/repos/{owner}/{repo}`）更新；没有 `gh` 时使用已登录的 GitHub 网页作为兜底。非 GitHub remote 跳过。更新或验证失败时明确报告原因，不得伪造成功。
6. 交付提交号、变更的 Skill 名称、实际上传方式、主描述核对及更新结果和验证结果。

## 接入方：获取 Skill

接入方负责把已发布版本接入本机：

1. 执行 `python -X utf8 <skill-dir>/scripts/update-personal-skills.py --repo <repo>`（配置了 `nacos.local.json` 或加 `--all-agents` 时会自动同步所有已启用 Agent 的链接）。底层 `safe-sync.py` 先 fetch 并对照本地暂存、未暂存、未跟踪文件和发现入口（同时兼容 `100644` 普通文件与跨平台 `100755` 可执行脚本）；历史分叉时停止。同一 Skill 有本地改动、发现入口冲突或远端删除时，保留整个 Skill 并列出原因；其他安全的 Skill 继续同步。完整同步时才快进 Git 分支。
2. 部分同步只更新安全 Skill 的工作区文件，不移动 HEAD 或暂存区；因此这些文件可能显示为本地变更，**不能声称仓库已完整同步，也不能把它们当作用户改动上传**。处理冲突后重新执行预检；若文件已与远端一致但仍阻止 Git 快进，报告具体路径，协助用户处理，不能假称重新运行一定完成。公共文件在部分同步时暂缓；远端删除涉及本地删除时，先取得用户明确批准。
3. 脚本对非阻塞 Skill 预览并创建 Codex Junction；普通目录、错误链接和同名不同源入口均保留并报告。其他 Agent 分别使用各自的发现目录重复执行，所有入口都直接指向本机仓库中的源目录。`<sourceRoot>` 使用本机配置的 `paths.sourceRoot`，不使用另一个 Agent 的发现目录作为源：

```powershell
python -X utf8 <skill-dir>/scripts/migrate-agent-skills.py --source <sourceRoot> --canonical-root <sourceRoot> --destination <codexSkillsRoot>/personal --max-depth 1
python -X utf8 <skill-dir>/scripts/migrate-agent-skills.py --source <sourceRoot> --canonical-root <sourceRoot> --destination <codexSkillsRoot>/personal --max-depth 1 --apply
```

发现冲突时保留现有内容并报告；不得使用旧同步脚本的 `-Copy` 或自动替换已有入口。新建链接后重新预览并检查目标。

4. 完整同步后运行严格校验，确认所有受管 Skill 均指向仓库；部分同步时分别报告已同步和被阻塞项，不把预期缺失的链接当作完成：

```text
python <skill-dir>/scripts/manage.py validate --repo <repo>
```

5. 读取目标 `SKILL.md` 的实际内容，报告完整或部分同步状态、远端提交号、已同步 Skill 和每个阻塞原因；退出码 0 为完整、2 为部分、1 为失败。

上传方改变 GitHub 内容，接入方拉取版本并建立链接；编辑时应打开链接解析后的唯一源目录，不能创建或维护发现目录的独立副本。

## Company adapter

公司 Skill 不进入个人仓库。公司适配层可以引用本地同步后的个人核心，例如：

```text
..\..\personal\<skill-name>\SKILL.md
```

适配层只增加公司上下文，不复制个人核心内容。

## Safety and evidence

- GitHub 认证由用户或 Git Credential Manager 完成；不要索取或记录密码、Token、验证码。
- 推送前确认目标仓库和待提交文件；发现公司内容时停止推送并拆分。
- 同步或迁移完成后检查 Junction 目标、Git 工作区状态和目标 Skill 的实际内容。
- 不要为了 Skill 同步创建云服务器、MSE 实例或 Nacos 服务。
