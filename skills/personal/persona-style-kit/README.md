# persona-style-kit

在现有 Codex 窗口中复用 Nuwa 原版流程，研究指定人物的表达和互动方式，生成保持工程 Agent 身份的风格 Skill。本目录是个人 Skill 仓库中的一个完整包：顶层是提炼工作流，`profiles/` 保存已经提炼的人物表达候选。

信源为私有个人仓库 [lagrange10/codex-skills-personal](https://github.com/lagrange10/codex-skills-personal)，路径 `skills/personal/persona-style-kit`。整包安装即包含提炼入口和 [vesna-style 人物候选](profiles/vesna-style/README.md)，也可只安装该 nested profile；两种方式二选一。具体路径与访问要求见 [安装索引](assets/distribution/INSTALL.md)，人物效果以其随附验证记录为准。

## 使用

将整个 `persona-style-kit` 目录放进你的 Skill 来源仓库，通过现有 Skill 发现机制加载顶层 `SKILL.md`。调用示例：

> 使用 $persona-style-kit，研究薇斯纳的表达与互动方式。保留工程 Agent 身份，先沿用现有资料和当前授权，产物写入我指定的输出目录。

也可提供 `assets/request.example.json` 的等价参数。路径均相对包或本次调用工作目录，没有硬编码本机目录、账号或凭证。本包不自动安装全局 Hook、不推送 GitHub、不调用另一个模型运行器；调用 Agent 根据实际任务与授权执行 Nuwa 的相应阶段。

使用个人 Skill 同步治理时，本目录就是唯一信源；仓库根目录的本机路径、Junction 和登记由该仓库的治理工具维护，不能在发现目录另存可编辑副本。提交时可将本目录作为一个包，勿混入其他 Skill 的工作区变更。

## 复用范围

- **Nuwa**：固定 commit 的原版元 Skill、4 份 references、4 个辅助脚本、MIT LICENSE 及导航文档；逐文件记录 SHA256。
- **本包适配**：只调整聚焦方向、工程身份、事实职责、路径、用户可见表达与验证边界；模板差异单独保留。
- **SillyTavern/OpenClaw**：只有架构参考，未集成、未安装、没有运行依赖。选用它们的原版运行器需要新的聊天入口，不属于本次当前窗口方案。

Nuwa 原版入口改名为 `assets/upstream/nuwa/SKILL.upstream.md`，内容未改，避免递归发现未经适配的上游入口。本包有两个有意提供的 `SKILL.md`：顶层 `persona-style-kit` 提炼入口，以及 `profiles/vesna-style/SKILL.md` 人物表达入口。两者同属一个受管目录，不再建立单独的顶层人物包发现链接。原版 README 中链接到的全部示例/媒体不随包镜像。

## 依赖与验证

工作流依赖当前 Agent 的资料读取、搜索及必要的独立 Agent 能力。三个原版 Python 工具仅需 Python 3.9+ 标准库；可选字幕工具另外需要 Bash、yt-dlp 和 Unix 工具，本包不自动安装。字幕支路的已知静态限制见工程适配。

离线检查示例：核对 `upstream-nuwa-files.json` 的 hash；用 Codex 自带 `python -X utf8 quick_validate.py <本包目录>` 检查顶层 Skill；按需运行 `python -X utf8 assets/upstream/nuwa/scripts/quality_check.py <生成产物/SKILL.md>`。`-X utf8` 避免 Windows 默认编码误读中文，不修改系统配置。结构检查和评分不能互相替代，原版启发式脚本通过也不代表模型已经像目标角色。

## 文件

- [入口](SKILL.md)
- [人物表达候选](profiles/vesna-style/README.md)与[人物 Skill](profiles/vesna-style/SKILL.md)
- [工程适配](references/engineering-adapter.md)与[模板 diff](references/template-adaptation.diff)
- [输入/输出契约](references/output-contract.md)
- [采用方案与边界](references/integration-plan.md)
- [上游锁](upstream.lock.json)与[原件清单](upstream-nuwa-files.json)

Nuwa Copyright (c) 2026 Huashu (花叔)，原 MIT 许可保存在其目录。上游归属保留，本包没有训练模型权重。参考项目许可证保留在 `assets/upstream-licenses/`，不表示这些产品已经随包安装或运行。
