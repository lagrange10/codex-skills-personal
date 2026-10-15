# 采用方案

已选边界：保留当前 Codex 窗口，直接加载 Skill。人物研究与提炼复用 Nuwa；SillyTavern/OpenClaw 不作为本包运行依赖，不安装新 UI，不接管当前会话。

| 职责 | 采用方式 | 本包新增部分 |
|---|---|---|
| 资料研究、提炼、生成、评分 | 实际读取并执行固定 Nuwa 原版工作流及 references | 精简入口与有限工程适配 |
| 人物表达正文 | 使用原版模板的工程表达派生版 | 可审查的完整模板 diff |
| 辅助工具 | 保留原版 Python/Shell 字节，按需调用 | 路径映射与依赖说明 |
| 模型请求、工具、进展通道 | 继续由当前 Codex 宿主管理 | 无自制代理或运行器 |
| Skill 分发 | 放在个人仓库唯一信源，使用已有治理流程 | 包内相对路径、上游版本锁、README |

## 为什么这里没有直接接入 SillyTavern/OpenClaw

SillyTavern 的实际 `prepareOpenAIMessages` 依赖其浏览器角色/设置/预算状态，不能将几段抽出的文本称为采用它的编排器。OpenClaw 官方 Codex adapter 的 relay 则属于它启动的 app-server，不会接管当前 Desktop 的其他对话。

原版产品的实际组合可以使用 `ST Custom → OpenClaw /v1/chat/completions → Codex plugin`，但要另起产品与会话；其 HTTP 网关还会将 system/developer 合并、历史转换，不能保证 ST 示例角色与位置原样保留。这与本次“保留当前窗口”不符，故不作为已集成能力。

固定来源：[ST 消息装配](https://github.com/SillyTavern/SillyTavern/blob/06bde939fb1e9c4c8d8641d810f0a916b5bce127/public/scripts/openai.js#L1542-L1623)、[OpenClaw 进程边界](https://github.com/openclaw/openclaw/blob/2d784098fcd5bbfa29cf7a76005390827c28a589/docs/plugins/codex-harness-reference/workspace-bootstrap-files.md#L82-L96)、[HTTP 转换](https://github.com/openclaw/openclaw/blob/2d784098fcd5bbfa29cf7a76005390827c28a589/src/gateway/openai-http.ts#L272-L361)。版本锁将二者标为参考，不能把它们算作安装或运行依赖。

## 原件与适配

Nuwa 固定 `7fa1f60cfe3cf495e38c93626f239e06ecc2ee8e`，包含 10 份执行闭包及 3 份导航文档原件。上游 `SKILL.md` 在包内只改文件名为 `SKILL.upstream.md`，字节不变，避免递归发现时独立暴露未经适配的第二个 Skill；references/scripts 的相对目录保留。原版 README 的整仓示例、图片等不是本包镜像内容。

Codex 固定源码会递归匹配精确文件名 `SKILL.md`，见 [发现实现](https://github.com/openai/codex/blob/092d3acd6bec3e3a14bdc7e7a2810ab628ab759d/codex-rs/ext/skills/src/loader/discovery.rs#L120-L162)。不依赖某个宿主“可能只看第一层”来规避重复发现。

角色身份默认与本目标冲突，因此外置适配是必要变化；其他部分保留 Nuwa 原版流程。不把继承的人物立场当工程事实，也不编造角色在陌生技术领域的观点。

## 本包交付的证据层级

原件 hash、引用闭包、包结构和离线工具可核验。它们只证明包完整可读及工具能处理对应格式。只有实际运行过人物研究，才能称已用 Nuwa 提炼；只有独立行为测试完成，才能讨论目标角色语气是否改善。当前打包工作本身不产生这两项结论。
