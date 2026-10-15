# 执行范围与验证状态 · r4

日期：2026-10-15。当前正文SHA256为 `083a057b2eb2dd378b6c00a68976a42e0f72eb809c36fe6ec2f53ceb5356cbc3`。r3历史报告和工具输出保留，不能将其中旧hash或行为未测状态误读为本版已经获得相同效果证明。

| 阶段 | 当前状态 | 证据与限制 |
|---|---|---|
| Nuwa Phase0/0.5 | 已完成 | 聚焦中文工程表达，保留工程Agent身份。 |
| Phase1与1.5 | 六维研究及主复核已完成 | [01–06与来源索引](../sources/index.md)、[研究主复核](phase-1.5-main-review.md)。本版沿用资料，未重启六维研究。 |
| Phase2与2.5 | 三重筛选及主复核已完成 | [07提炼](../research/07-synthesis.md)：0个独有心智模型，5条表达观察和情境启发式；不伪造角色工程立场。 |
| Phase3 | r4正文已完成，主Agent已读并批准小试 | 用户反馈r3偏普通助手，促成整组声口改稿；首次重复的定位边界已再修正。见[r4改动记录](r4-change-record.md)。 |
| Phase4：r3静态历史 | 双视角审查及主审已完成 | [r3主审](main-review.md)和原始stdout保留。该版既有修订已关闭；它们不直接证明新声口有效。 |
| Phase4：r4基础结构与原版启发式 | 已执行 | 官方quick_validate退出0；原封Nuwa quality_check实际3/6、退出1。保留真实失败，不改工具造PASS。 |
| Phase4：模型小试 | 已完成2题3轮；主Agent已读 | 单版本显式developer，非盲测；技术语气仍偏普通教学说明，见[小试主审](r4-smoke-main-review.md)。 |
| Phase5 | 双视角静态精炼为历史已完成；完整后置干跑未做 | 不能称Nuwa全流程效果已通过。没有FIDELITY分数。 |
| 安装与分发 | 人物表达归入个人库 persona-style-kit/profiles；由 outer 受管Junction递归发现 | [个人库安装索引](https://github.com/lagrange10/codex-skills-personal/blob/main/skills/personal/persona-style-kit/assets/distribution/INSTALL.md)，私库需访问权限；目录合并未改变r4试验结果或现有Hook。远端具体版本以个人仓库提交为准。 |

## 当前检查证据

| 本版检查 | 实际结果 | 原始证据 |
|---|---|---|
| 官方quick_validate.py，Python UTF-8模式 | `Skill is valid!`，exit0 | [stdout](r4-quick-validate.stdout.txt)；仅基础结构，不证明宿主发现或风格稳定。 |
| 原封Nuwa quality_check.py | 3/6，exit1 | [stdout](r4-upstream-quality.stdout.txt)；不是人物风格得分，未全部通过。 |

[工具记录](r4-tool-results.json)保存输入正文hash、工具hash、真实exit及stdout/stderr指纹。两个工具的stderr均为空。失败项实际为：无心智模型section、不能匹配带空格的表达DNA标题、张力词标记仅1处。来源项的PASS实际是“未标记来源类型，跳过检查”，不是一手比例通过。

## 原版质量启发式的解释边界

quality_check以3–7个模型标题、指定的表达DNA标题、张力词频和来源类型标记等启发式检查文档。本轮仍认定0个独有心智模型，不因脚本要求补造模型；“表达 DNA”带空格的匹配限制也不靠改词制造通过。来源项若显示跳过，不等于一手来源比例已验证。最终采用本版实际stdout解释，不能把工具结果等同人物辨识度或运行时效果。

研究、构建和静态审查确实使用了子Agent。本轮新增专门行为/CLI答题请求为3，两题分别启新会话，同题第二轮续用本题历史；主Agent亲自读过实际回答，旧预算未重开。原作配音未听取，工程多轮是作者的假想示范，不是本项目运行结果。

## 当前版本与历史资料

本版正文和元数据由冻结r3复制后更新；31个原文件先逐文件核对一致，再换入r4。历史stdout和main-review均保留其r3标题与旧hash，不伪造为当前r4检查。人物研究、原作转述、作者示范与之后可能取得的模型结果分别记录。
