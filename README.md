# 个人 Codex Skill 仓库

这是个人 Skill 的 GitHub 私有仓库。仓库内容是唯一事实来源；本机 Codex 发现目录只保留指向仓库的 Junction，不维护第二份可编辑副本。

仓库地址：<https://github.com/lagrange10/codex-skills-personal>

## 仓库目录

```text
E:\Codex\skills-governance
├─ README.md                         仓库说明
├─ skill-links.json                  Skill 链接契约
├─ scripts/
│  ├─ sync-personal-skills.ps1       按仓库内容建立或刷新 Junction
│  ├─ update-personal-skills.ps1     拉取 GitHub 后执行同步和校验
│  └─ validate-skill-links.ps1       检查唯一信源、链接目标和遗留入口
└─ skills/
   └─ personal/
      ├─ nacos/                      nacos-skill-updater（保留物理目录以稳定 Junction）
      ├─ sync-acceptance-probe/      最小同步与发现验收 Skill
      ├─ unity-code-flow-core/       Unity/C# 通用代码流核心
      └─ personal-computer-control-guide/
                                      Windows、浏览器和模拟器控制指南
```

公司专属 Skill 不放入这个个人仓库。公司适配层可以引用本机同步后的个人核心，但不能复制核心内容。

## nacos-skill-updater Skill

`nacos-skill-updater` 是同步治理入口。物理目录暂保留为 `nacos`，以保持现有 Junction 稳定；当前实现不需要运行 Nacos 或购买 MSE，GitHub 私有仓库承担远端媒介和版本历史。

它定义两个方向：

- **上传方**：只在 `skills/personal/<skill-name>/` 编辑，检查敏感内容，校验 Skill，提交并推送 `main`，交付提交号和验证结果。
- **接入方**：在本机仓库执行 `git pull --ff-only`，运行更新脚本，检查 Junction 目标和接入提交号；不得直接编辑发现目录。

可显式使用 `$nacos-skill-updater upload` 或 `$nacos-skill-updater sync`；未带参数时，根据“发布/推送”或“拉取/接入”的语境选择方向，意图不明确时先询问。

## 日常操作

上传方完成提交后，接入方执行：

```powershell
E:\Codex\skills-governance\scripts\update-personal-skills.ps1
```

严格检查链接：

```powershell
E:\Codex\skills-governance\scripts\validate-skill-links.ps1 -Strict
```

默认链接关系：

```text
E:\Codex\skills-governance\skills\personal\<skill-name>
    ↓ Junction
%USERPROFILE%\.codex\skills\personal\<skill-name>
```

GitHub 认证由用户或 Git Credential Manager 完成；不要在 Skill 或脚本中保存密码、Token、验证码。
