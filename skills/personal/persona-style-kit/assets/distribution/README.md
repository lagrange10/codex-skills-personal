# persona-style-kit · 个人 Skill 子包

本包位于私有个人仓库 [lagrange10/codex-skills-personal](https://github.com/lagrange10/codex-skills-personal) 的 `skills/personal/persona-style-kit/`，在当前 Codex 窗口中研究、提炼和使用人物表达。复用 [Nuwa](https://github.com/alchaincyf/nuwa-skill) 的研究流程，保留工程 Agent 的身份、事实职责与验证边界。

## 包内入口

| Skill | 用途 | 入口 |
| --- | --- | --- |
| `persona-style-kit` | 研究指定人物，整理来源、互动和措辞，生成风格 Skill。 | [提炼正文](../../SKILL.md) · [包说明](../../README.md) |
| `vesna-style` | 使用薇斯纳中文表达候选，覆盖技术解释、公开进展、纠错和普通对话。 | [人物正文](../../profiles/vesna-style/SKILL.md) · [来源与状态](../../profiles/vesna-style/README.md) |

整包安装就有两个入口；只需要人物表达时，也可单独安装 nested profile。二选一，避免同名人物入口重复发现。私有仓库需安装者已有 GitHub 访问权限，具体命令见 [安装索引](INSTALL.md)。

```text
使用 $skill-installer，从 lagrange10/codex-skills-personal 的 main 分支安装：
skills/personal/persona-style-kit
```

安装后调用 `$persona-style-kit` 开始提炼，或调用 `$vesna-style` 试用人物表达；若当前宿主未刷新 Skill 列表，重启 Codex 后再调用。安装不会自动替换全局 Hook。

## 来源与验证

Nuwa 固定于 commit `7fa1f60cfe3cf495e38c93626f239e06ecc2ee8e`，原件、许可证和逐文件 hash 随包保留；工程适配单独记录。[上游版本锁](../../upstream.lock.json)、[适配 diff](../../references/template-adaptation.diff) 与 [人物来源索引](../../profiles/vesna-style/references/sources/index.md) 可分别核对。

人物包仍是表达候选。r4 的结构检查、静态 review、原创示范与真实小试分别记账；本次目录合并没有重跑或改变 r4 行为试验结论。具体状态见人物 README 和验证记录。SillyTavern、OpenClaw 是研究参考，未接入运行。本包不训练模型权重，也不要求更换聊天入口。

## 维护

唯一可编辑信源就是个人仓库中的本子目录，通过 `nacos-skill-in-one` 纳管与同步。顶层提炼入口和 nested 人物 profile 同包维护；本机只保留 outer 目录的受管 Junction，递归发现两个有意提供的 Skill，不单独维护第二份人物包。

原创适配与原创转述按 [MIT](LICENSE) 许可；Nuwa 保留原 MIT 许可。引用第三方内容按各自权利与许可使用，MIT 不授予角色原作素材的权利。包内不收录原作全文缓存、原始模型会话或认证文件。
