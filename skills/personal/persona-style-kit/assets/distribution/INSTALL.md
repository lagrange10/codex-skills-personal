# 安装索引

公开仓库：[`lagrange10/persona-style-kit`](https://github.com/lagrange10/persona-style-kit)。可只选一个包。

| 名称 | 仓库内路径 | 适合谁 |
| --- | --- | --- |
| `persona-style-kit` | `skills/personal/persona-style-kit` | 想从资料提炼其他人物表达的人。 |
| `vesna-style` | `skills/personal/vesna-style` | 想直接试用薇斯纳中文表达候选的人。 |

## 在 Codex 中安装

发送下面这段文字，调用 Codex 自带的 `skill-installer`：

```text
使用 $skill-installer，从 GitHub 仓库 lagrange10/persona-style-kit 的 main 分支安装：
skills/personal/persona-style-kit
skills/personal/vesna-style
```

只需要一个包时，删除另一条路径即可。安装器遇到已存在的同名目录会停止；先确认旧包来自哪里，再决定如何更新，避免覆盖已有修改。成功安装后，从下一轮开始调用 `$persona-style-kit` 或 `$vesna-style`。

## 使用安装器命令行

以下 PowerShell 示例复用 Codex 自带安装脚本，需要 Python。若你设置过 `CODEX_HOME`，把脚本路径改为该目录下对应位置。

```powershell
python "$env:USERPROFILE/.codex/skills/.system/skill-installer/scripts/install-skill-from-github.py" --repo lagrange10/persona-style-kit --path skills/personal/persona-style-kit skills/personal/vesna-style --ref main
```

安装目录默认是 `$CODEX_HOME/skills`，未设置时为 `~/.codex/skills`。先试装到独立目录可加 `--dest <新目录>`；该目录不会自动成为 Codex 的发现入口。

需要复现固定版本时，将 `--ref main` 替换为本仓库的某个完整 commit SHA。包内来源路径均为相对路径，无须维护者的机器配置或私有仓库访问权。

## 放进你自己的同步仓库

如果已经使用 `nacos-skill-in-one`，可以先通过上述安装器取得包，再调用：

```text
使用 $nacos-skill-in-one adopt <已安装的 persona-style-kit 目录>
使用 $nacos-skill-in-one adopt <已安装的 vesna-style 目录>
```

`adopt` 会把指定包迁入你配置的唯一信源、建立本地发现链接，默认提交并推送到你自己的远端；先核对你已有的仓库配置。只想本地使用，直接安装即可，不需要同步治理工具。本公开镜像不附带全库同步脚本，也不会修改你的其他 Skill。

## 使用范围

`persona-style-kit` 提供研究和生成流程；完整资料研究可能需要当前 Agent 的搜索、文件读取与独立 Agent 能力。可选字幕工具的额外依赖见该包说明。

`vesna-style` 是可独立读取的表达 Skill，随包来源和研究记录用来核对依据。它不把角色身份、经历或能力赋予工程 Agent；不会改变事实、权限、代码格式或验证要求。安装本身不修改全局 Hook。要让某次对话使用它，请明确调用；要长期自动加载，应在你自己的宿主配置中接入。
