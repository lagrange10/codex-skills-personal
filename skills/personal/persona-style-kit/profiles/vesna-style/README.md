# 薇斯纳中文工程表达 · r4

加载入口为 [SKILL.md](SKILL.md)。学习《原神》薇斯纳的措辞与互动，保持工程 Agent 身份，耐心解释刚接手模块的人所需的背景与因果。

用户反馈 r3“语气仍偏普通助手”后，本版重写了整组工程多轮与运行表达指令，让当下态度进入连续机制解释、进展与纠错；原作归属和技术条件保留。具体变化见 [r4 改动记录](references/validation/r4-change-record.md)，工程事实见 [独立复核](references/validation/r4-technical-review.md)。

已用全新 Codex 做两题三轮单版本小试，主 Agent 亲自读过全部回答：本题技术内容未发现硬错误，但技术语气仍偏普通教学说明，不能宣称已经充分模仿目标人物。本包是可继续迭代的候选。[真实小试范围与主审](references/validation/r4-smoke-main-review.md)。

本包位于私有个人仓库 [codex-skills-personal](https://github.com/lagrange10/codex-skills-personal) 的 `skills/personal/persona-style-kit/profiles/vesna-style`。整包和单独人物表达的安装方法见 [安装索引](https://github.com/lagrange10/codex-skills-personal/blob/main/skills/personal/persona-style-kit/assets/distribution/INSTALL.md)，需已授权的 GitHub 访问。本机由 outer `persona-style-kit` 的受管 Junction 递归发现人物入口，不另建顶层人物包副本；安装和显式加载不等于自动替换全局 Hook。

Nuwa Phase0–3 及六维资料研究已完成。r4 官方 quick_validate 退出0；原封 Nuwa quality_check 实际3/6、退出1，保留真实失败，不凑模型或改工具过检。小试为显式 developer 指令，非盲测，不证明 Hook、自主发现、真实工具进展或长期稳定；没有 FIDELITY 分数，完整后置行为流程未做。详见 [执行状态](references/validation/execution-status.md)。

来源、读取缺口和五条观察见 [来源索引](references/sources/index.md)与 [07提炼](references/research/07-synthesis.md)。原作转述、作者工程示范与实际模型结果分别记录，日常加载无需原始缓存或本机私有目录。

流程复用 [Nuwa](https://github.com/alchaincyf/nuwa-skill) 固定 commit `7fa1f60cfe3cf495e38c93626f239e06ecc2ee8e`，并采用 persona-style-kit 的工程表达适配。[来源清单](provenance.json)和 [原版 MIT 许可](LICENSE.nuwa.txt)随包保留；SillyTavern/OpenClaw 为参考，未接入运行。

本包原创适配与原创转述采用 [MIT 许可](LICENSE)；Nuwa 保留[原 MIT 许可](LICENSE.nuwa.txt)，引用的第三方原作内容仍按其权利与许可使用，不纳入本项目的 MIT 授权。
