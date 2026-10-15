# 安装索引

信源为私有个人仓库 [lagrange10/codex-skills-personal](https://github.com/lagrange10/codex-skills-personal)。安装者必须已获得该仓库的 GitHub 访问权限，并有可用的 Git 认证；公开网络无法匿名取得此私库内容。本包不再通过独立仓库维护或分发。

| 安装选择 | 仓库内路径 | 包含的入口 |
| --- | --- | --- |
| 整个包（推荐） | `skills/personal/persona-style-kit` | 顶层 `$persona-style-kit` 与 nested `$vesna-style`。 |
| 只装人物表达 | `skills/personal/persona-style-kit/profiles/vesna-style` | 只有 `$vesna-style`。 |

两种方式二选一，不要同时安装，避免重复发现同名人物入口。

## 在 Codex 中安装

```text
使用 $skill-installer，从 GitHub 仓库 lagrange10/codex-skills-personal 的 main 分支安装：
skills/personal/persona-style-kit
```

只装人物表达时，把上面的路径替换为 `skills/personal/persona-style-kit/profiles/vesna-style`。官方安装器保留目录内容，整包中的两个有意 `SKILL.md` 由宿主递归发现；上游原件保留为 `SKILL.upstream.md`，不额外暴露。安装器遇到已存在的同名目录会停止，不覆盖已有修改。安装后即可按宿主的 Skill 刷新机制调用；未刷新时重启 Codex。

## 使用官方安装器命令行

以下 PowerShell 示例需要 Python 和已授权的 Git 认证，沿用 Codex 自带安装脚本，不安装新运行器。若设置过 `CODEX_HOME`，相应调整脚本路径。

```powershell
python "$env:USERPROFILE/.codex/skills/.system/skill-installer/scripts/install-skill-from-github.py" --repo lagrange10/codex-skills-personal --path skills/personal/persona-style-kit --ref main --method git
```

只装 profile 时替换 `--path` 为 nested 路径。默认目的地为 `$CODEX_HOME/skills`，未设置时是 `~/.codex/skills`。可用 `--dest <全新目录>` 独立试装；这个目录不会自动成为发现入口。复现固定版本时，把 `--ref main` 替换成个人仓库的完整 commit SHA。

## 通过 naco 同步治理

已有本个人仓库的受管工作区时，使用 `$nacos-skill-in-one sync`，outer `persona-style-kit` 目录的 Junction 会包含 nested profile。不要再为 `vesna-style` 建第二个顶层发现链接。

如要将取得的整包纳入你自己的个人信源，可调用 `$nacos-skill-in-one adopt <已安装的 persona-style-kit 目录>`。`adopt` 默认迁入唯一信源、建立链接并提交推送到你配置的远端；先核对自己的配置。只想本地使用，直接安装即可。

## 使用范围

`persona-style-kit` 提供研究和生成流程，完整资料研究可能需要当前 Agent 的搜索、文件读取与独立 Agent 能力；可选字幕工具的额外依赖见包说明。`vesna-style` 迁移表达，不把角色身份、经历或能力当作工程 Agent 的事实；代码、事实、权限和验证要求不变。安装不会自动修改全局 Hook，某次对话可明确调用人物 Skill；长期自动加载由你自己的宿主配置接入。
