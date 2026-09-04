---
name: nacos-skill-in-one
description: "Use to bootstrap, configure, rename, upload, and sync a personal Codex Skill repository on GitHub or another Git remote. The agent guides first-time setup, probes reachability, and offers an offline path when the remote is unavailable."
---

# GitHub Skill Sync Workflow

这里的 `nacos-skill-in-one` 是同步治理入口；实际媒介是 GitHub/Git 仓库，不要求运行 Nacos 或购买 MSE。

## Authority

- Repository and path values: `<repo>/nacos.config.json`
- Canonical content: `paths.sourceRoot` in the config
- Local Codex discovery: `paths.codexSkillsRoot/personal` in the config
- Link contract: `<repo>/skill-links.json`

仓库中的个人 Skill 是唯一信源。不要在本机发现目录维护第二份可编辑副本；优先使用 Junction 指向仓库文件。

## Link contract

仓库根目录的 `skill-links.json` 是事实来源清单：仓库 `skills/personal/` 下的每个 Skill 默认必须映射为本机发现目录下的 Junction。未进入仓库的本地 Skill 必须显式列入 `localOnlySkills`，否则视为未治理状态。

同步脚本默认建立 Junction；只有明确需要临时副本时才传入 `-Copy`。

## Mode parameters

Use an explicit mode when the user provides one:

| 参数 | 行为 |
| --- | --- |
| `bootstrap` | 在新电脑初始化或克隆 Skill 仓库，生成配置并准备本地发现目录。 |
| `upload` | 执行上传方流程；由 AI 预检并自动选择安全可行的上传媒介。 |
| `sync` | 执行接入方流程：拉取 GitHub、建立 Junction 并校验本地。 |
| `rename <old> <new>` | 在仓库和本机发现目录同时迁移 Skill 目录；旧 Junction 移到可恢复备份目录。 |

典型调用：`$nacos-skill-in-one upload`、`$nacos-skill-in-one sync`、`$nacos-skill-in-one rename <old> <new>`。

未提供参数时按语境选择：

- 出现“上传、发布、提交、推送、把修改同步给其他电脑”等意图，选择 `upload`。
- 出现“同步、拉取、更新、接入本机、从仓库恢复”等意图，选择 `sync`。
- 出现“改名、重命名目录、迁移 Skill 入口”等意图，选择 `rename`，并自动完成仓库目录与本机 Junction 迁移。
- 只有“修改 Skill”但没有发布或接入意图时，不执行外部变更；先询问用户要上传还是仅保留本地修改。
- 语境同时包含上传和接入两个方向时，按“先上传、再接入”的顺序执行，并在上传完成后重新确认接入目标。

显式参数优先于语境推断；参数与用户明确意图冲突时停止并说明冲突。

## 首次使用

Agent 首次使用时先读取现有 `nacos.config.json`；缺失时只向用户询问仓库 URL（或 owner/name）和本机仓库目录，其余路径使用默认值并展示后再写入。

1. 先用 Git Credential Manager 或 `gh auth login` 完成 GitHub 登录，不把凭证写入配置。
2. 已有仓库时执行：`scripts/bootstrap-skill-repo.ps1 -RepositoryUrl <url> -LocalRoot <local-root>`；公开仓库无需额外凭证。
3. 需要新建 GitHub 仓库时执行：`scripts/bootstrap-skill-repo.ps1 -LocalRoot <local-root> -GitHubName <owner/name> -Visibility public|private -CreateGitHubRepository`；默认 `private`，公开发布必须显式指定 `-Visibility public`。
4. 脚本生成的 `nacos.config.json` 是该电脑的路径配置；跨电脑只需为每台电脑设置自己的 `LocalRoot`，仓库内的相对源目录保持不变。

GitHub 地址先用 `scripts/probe-github-repository.ps1` 探测。不可达时不要反复等待或覆盖本地目录，向用户给出三项选择：修复 VPN/代理后重试、改用可达镜像 URL、或使用 `-Offline` 先建立本地仓库并将 `repository.status` 标记为 `pending`，网络恢复后再绑定远端。

配置至少包含：`repository.url`、`repository.branch`、`repository.visibility`、`repository.status`、`paths.sourceRoot`、`paths.codexSkillsRoot`、`paths.backupRoot` 和 `linkType`。

## 上传内部策略

用户视角只有 `upload`。用户请求上传后，AI 先完成只读预检，再自动选择上传媒介；不要要求用户选择 `browser`、`gh` 或 `git`，也不要把内部媒介名当作命令参数暴露给用户。

| 方式 | 适用条件 | 行为和取舍 |
| --- | --- | --- |
| `git` | 本地有仓库和 `git`，且 remote 认证可用 | 首选命令行方案；适合多文件提交和可审计的分支流程。 |
| `gh` | GitHub remote，且 `gh auth status` 通过 | 第二选择；可用 GitHub API 上传，不要求本地 Git checkout。 |
| `browser` | 已登录 GitHub 或企业 GitHub 的浏览器会话 | 最后兜底；通过网页查看 diff 并提交，不依赖本机命令行工具。 |

选择顺序固定为：先尝试 `git`，再尝试 `gh`，最后尝试 `browser`。只有当前候选不可用、认证失败、远端拒绝或无法安全完成时，才进入下一候选；不自动安装软件，不循环重试同一失败路径。最终交付中说明实际采用的媒介和失败候选，但不要求用户参与媒介决策。

## 上传共同预检

无论使用哪种方式，都必须先执行：

1. 读取 `<repo>\nacos.config.json`，解析远端 URL、分支、`paths.sourceRoot` 和目标 Skill 相对路径；上传源只能是仓库信源目录，不能是 `.codex\skills` 发现目录的副本。
2. 确认目标文件清单，只包含当前 Skill 目录内的预期文件；没有实际变更时停止上传。
3. 运行仓库提供的 `quick_validate.py`；若仓库没有该脚本，执行等价的 frontmatter、文件存在性和脚本语法校验，并明确记录替代校验。
4. 检查 diff 或待上传内容，不得包含公司代码、内部路径、凭证、Token 或不属于本 Skill 的文件。
5. 读取远端当前提交或目标文件版本，发现远端已前进且本地基于旧版本时停止，不覆盖远端改动。
6. 在实际提交前向用户说明目标仓库、分支、文件清单和 AI 选定的上传方式；提交后记录 commit SHA、Skill 名称和验证结果。

## Browser 内部上传

AI 进入 `browser` 兜底路径时：

1. 使用已登录的 GitHub 浏览器会话打开目标仓库和目标分支；不要索取、读取或记录密码、Token、验证码。
2. 逐个查看目标文件的远端版本，使用网页编辑或新增文件功能写入本地信源内容；不要通过网页修改其他文件。
3. 在提交前查看网页 diff，确认文件路径、内容和行数正确；目标分支允许直接提交时提交配置分支，否则创建分支并发起 PR。
4. 提交成功后重新打开目标文件或提交详情，确认 commit SHA 和文件范围。

浏览器未登录、无法访问仓库或网页提交失败时，记录失败原因并停止，不重复点击或循环重试。

## gh 内部上传

AI 进入 `gh` 命令行路径时：

1. 先执行 `gh auth status`，并根据 `repository.url` 确认 host、owner、repo 和目标分支；认证失败时停止，不读取认证信息。
2. 优先使用 GitHub Contents API：先读取目标文件当前 `sha`，再以 UTF-8 文件内容的 Base64 作为 `content`，调用 `PUT /repos/{owner}/{repo}/contents/{path}`；更新时必须带远端 `sha`，新增文件不得伪造 `sha`。
3. 多文件或需要分支/PR 时，使用 GitHub Git Database API 创建 blobs、tree、commit 和 ref，或明确改用 `git`；不得用多个独立提交掩盖一次 Skill 更新。
4. API 返回成功后重新读取目标文件和提交详情，确认目标分支、commit SHA、文件路径及文件数量；目标分支受保护时创建分支并发起 PR。

不要把 Token、完整认证配置或未经审查的本地目录内容拼入命令参数。API 返回冲突、权限不足、非 GitHub remote 或网络失败时记录原因并进入下一候选或报告阻塞。

## git 内部上传

AI 进入 `git` 首选路径时：

1. 确认 `git --version`、仓库 remote、当前分支和工作区状态；先用 `git diff --check` 检查空白错误。
2. 只对目标 Skill 文件执行 `git add -- <paths>`，再次检查 `git diff --cached --name-status` 和 staged diff，禁止混入其他工作区改动。
3. 远端分支有更新时先执行 `git pull --ff-only`；出现分叉、冲突或认证失败时停止，不使用 force push。
4. 创建清晰提交并推送配置中的目标分支；目标分支受保护或 push 被拒绝时，记录原因并进入 `gh`，必要时再进入 `browser` 创建分支和 PR。
5. 推送后读取远端 log 或 PR，确认 commit SHA、Skill 名称、文件清单和验证结果。

`git` 不可用或认证失败时，记录原因并进入 `gh`；remote 不是 GitHub 时跳过 `gh`，直接检查 `browser` 是否适用。

## 目录迁移

用户要求更名时，`nacos-skill-in-one rename <old> <new>` 必须作为一次迁移完成：

1. 执行 `<repo>\\scripts\\rename-personal-skill.ps1 <old> <new>`。
2. 脚本将仓库目录和 frontmatter 一起改名，将旧 Junction 移到 `%USERPROFILE%\\.codex\\skill-link-backups\\<old>`，再创建指向新目录的 Junction。
3. 运行接入方流程并校验新路径、目标和提交号。

此流程不复制 Skill 内容；迁移后仓库新目录仍是唯一信源。

## 上传方：发布 Skill

上传方负责把变更写入唯一信源：

1. 只在仓库的 `skills/personal/<skill-name>/` 编辑。
2. 确认内容不包含公司代码、内部路径、凭证、Token 或公司专属流程。
3. 按“上传内部策略”和“上传共同预检”完成媒介选择与校验。
4. 确认目标仓库和文件清单后，按 AI 选定的方式提交；配置分支通常为 `main`，受保护时自动改走分支/PR流程。
5. 交付提交号、变更的 Skill 名称、实际上传方式和验证结果。

## 接入方：获取 Skill

接入方负责把已发布版本接入本机：

1. 在本机仓库执行 `git pull --ff-only`；出现本地冲突时停止，不覆盖本地改动。
2. 运行同步脚本，默认建立或刷新本地 Junction：

```powershell
<repo>\scripts\update-personal-skills.ps1
```

3. 运行严格校验，确认所有受管 Skill 均指向仓库：

```powershell
<repo>\scripts\validate-skill-links.ps1 -Strict
```

4. 读取目标 `SKILL.md` 的实际内容，并记录接入的提交号。

上传方改变 GitHub 内容，接入方只拉取和验证；接入方不得直接编辑发现目录。

## Company adapter

公司 Skill 不进入个人仓库。公司适配层可以引用本地同步后的个人核心，例如：

```text
..\..\personal\unity-code-flow-core\SKILL.md
```

适配层只增加公司上下文，不复制个人核心内容。

## Safety and evidence

- GitHub 认证由用户或 Git Credential Manager 完成；不要索取或记录密码、Token、验证码。
- 推送前确认目标仓库和待提交文件；发现公司内容时停止推送并拆分。
- 同步或迁移完成后检查 Junction 目标、Git 工作区状态和目标 Skill 的实际内容。
- 不要为了 Skill 同步创建云服务器、MSE 实例或 Nacos 服务。
