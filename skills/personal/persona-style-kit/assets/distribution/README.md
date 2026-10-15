# persona-style-kit

在当前 Codex 窗口里提炼、使用人物表达风格。复用 [Nuwa](https://github.com/alchaincyf/nuwa-skill) 的研究流程，保留工程 Agent 的身份、事实职责与验证边界。

## 选择要安装的包

| Skill | 用途 | 入口 |
| --- | --- | --- |
| `persona-style-kit` | 研究你指定的人物，整理来源、互动和措辞，生成新的风格 Skill。 | [正文](https://github.com/lagrange10/persona-style-kit/blob/main/skills/personal/persona-style-kit/SKILL.md) · [说明](https://github.com/lagrange10/persona-style-kit/blob/main/skills/personal/persona-style-kit/README.md) |
| `vesna-style` | 使用已经提炼的薇斯纳中文表达候选，覆盖技术解释、公开进展、纠错和普通对话。 | [正文](https://github.com/lagrange10/persona-style-kit/blob/main/skills/personal/vesna-style/SKILL.md) · [来源与状态](https://github.com/lagrange10/persona-style-kit/blob/main/skills/personal/vesna-style/README.md) |

想马上试语气，安装 `vesna-style`；想研究其他人物，安装 `persona-style-kit`。也可以一起安装。

## 安装

在 Codex 里发送：

```text
使用 $skill-installer，从 lagrange10/persona-style-kit 安装：
skills/personal/persona-style-kit
skills/personal/vesna-style
```

安装后从下一轮开始调用：

```text
使用 $vesna-style。请耐心解释接下来这个技术问题，默认我刚接手这个模块；公开进展和最后回复也沿用这套交流方式。
```

或者开始新的提炼：

```text
使用 $persona-style-kit，研究我指定人物的措辞和互动方式，生成保留工程 Agent 身份的风格 Skill。先说明资料范围、缺口和输出位置。
```

命令行安装、固定版本与个人同步仓库的接入方法见 [INSTALL.md](INSTALL.md)。安装不会自动替换全局 Hook；持续加载由你的 Codex 宿主与现有指令决定。

## 来源与验证

Nuwa 固定于 commit `7fa1f60cfe3cf495e38c93626f239e06ecc2ee8e`。原文件、许可证和逐文件 hash 随包保留；工程适配单独记录。[上游版本锁](https://github.com/lagrange10/persona-style-kit/blob/main/skills/personal/persona-style-kit/upstream.lock.json)、[适配 diff](https://github.com/lagrange10/persona-style-kit/blob/main/skills/personal/persona-style-kit/references/template-adaptation.diff) 和 [人物来源索引](https://github.com/lagrange10/persona-style-kit/blob/main/skills/personal/vesna-style/references/sources/index.md) 可以分别查看。

具体人物包仍是表达候选。结构检查、静态 review、原创示范与实际模型试用分别记账，不把脚本分数写成角色还原度，也不把少量试用写成广泛效果结论。当前执行边界见各包 README 和验证记录。

SillyTavern 与 OpenClaw 是方案研究的参考，未作为运行依赖接入。本仓库不训练模型权重，也不要求更换聊天入口。

## 维护方式

这是由受管 Skill 信源按明确文件清单导出的公开分发镜像；维护者通过 `nacos-skill-in-one` 治理信源，再以标准 Git 发布。本仓库不包含维护者的其他 Skill、机器配置、聊天缓存或认证文件。反馈可提交到本仓库 Issue；更新在信源完成后再导出，避免维护两份正文。

本项目原创适配与原创转述按 [MIT](LICENSE) 许可；Nuwa 保留原 MIT 许可。引用的第三方内容按各自权利与许可使用，MIT 不授予角色原作素材的权利。人物研究材料以来源链接、短摘和转述呈现，不分发原作全文缓存。
