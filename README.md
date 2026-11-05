# 个人 Codex Skill 仓库

这是个人 Skill 的 Git 仓库。仓库内容是唯一事实来源；本机 Codex 发现目录只保留指向仓库的 Junction，不维护第二份可编辑副本。远端可以是 GitHub 公开或私有仓库。

仓库地址和本机路径都由 `nacos.config.json` 配置。

## 仓库目录

```text
<local-root>
├─ README.md                         仓库说明
├─ nacos.config.json                 仓库地址、分支和目录配置
├─ skill-links.json                  Skill 链接契约
├─ scripts/
│  ├─ bootstrap-skill-repo.ps1       新电脑初始化/克隆仓库
│  ├─ probe-github-repository.ps1    检测 GitHub 地址是否可达
│  ├─ rename-personal-skill.ps1      迁移 Skill 目录和 Junction
│  ├─ remove-personal-skill.ps1      备份并删除纳管 Skill 与本机入口
│  ├─ sync-personal-skills.ps1       按仓库内容建立或刷新 Junction
│  ├─ update-personal-skills.ps1     拉取 GitHub 后执行同步和校验
│  ├─ validate-skill-links.ps1       检查唯一信源、链接目标和遗留入口
│  └─ skill-config.ps1               读取 nacos.config.json 的配置
└─ skills/
   └─ personal/
      ├─ nacos-skill-in-one/         GitHub 媒介同步治理 Skill
      ├─ sync-acceptance-probe/      最小同步与发现验收 Skill
      └─ personal-computer-control-guide/
                                      Windows、浏览器和模拟器控制指南
```

公司专属 Skill 不放入这个个人仓库。公司适配层可以引用本机同步后的个人核心，但不能复制核心内容。

## 人物表达提炼包

[persona-style-kit](skills/personal/persona-style-kit/README.md) 是个人库中的一个子目录，包含顶层人物研究与提炼入口，以及 `profiles/vesna-style/` 下的薇斯纳表达候选。通过同一个受管目录维护，不使用独立分发仓库。整包和单独人物候选的安装路径见 [安装索引](skills/personal/persona-style-kit/assets/distribution/INSTALL.md)；本仓库为私有仓库，安装者须先取得对应 GitHub 访问权限。人物当前试用结论保留在包内，安装不代表已经充分还原角色。

## nacos-skill-in-one Skill

`nacos-skill-in-one` 是同步治理入口；当前实现不需要运行 Nacos 或购买 MSE，GitHub/Git 远端承担媒介和版本历史。

它覆盖首次初始化、上传、接入、目录迁移和删除纳管 Skill 五种动作：

- **上传方**：只在 `skills/personal/<skill-name>/` 编辑，检查敏感内容，校验 Skill，提交并推送 `main`，交付提交号和验证结果。
- **接入方**：在本机仓库执行 `git pull --ff-only`，运行更新脚本，检查 Junction 目标和接入提交号；不得直接编辑发现目录。
- **首次初始化**：Agent 先读取或生成 `nacos.config.json`，探测远端可达性，再用 `bootstrap-skill-repo.ps1` 克隆已有公开/私有仓库，或调用已登录的 `gh` 创建指定可见性的仓库。
- **网络不可达**：不覆盖本地目录；Agent 引导修复网络、改用镜像，或使用 `-Offline` 建立 `repository.status=pending` 的本地仓库，网络恢复后再绑定远端。
- **目录迁移**：用 `rename-personal-skill.ps1` 同步改名仓库目录、frontmatter 和本机 Junction，旧入口保留在备份目录。
- **删除**：用 `remove-personal-skill.ps1` 先备份仓库源目录，再移除本机入口并删除仓库源；删除默认只预览，确认后加 `-Apply`，随后提交推送 `main`。

可显式使用 `$nacos-skill-in-one bootstrap`、`upload`、`sync`、`rename` 或 `delete <skill>`；未带参数时，根据语境选择方向，意图不明确时先询问。

## 日常操作

上传方完成提交后，接入方执行：

```powershell
<local-root>\scripts\update-personal-skills.ps1
```

严格检查链接：

```powershell
<local-root>\scripts\validate-skill-links.ps1 -Strict
```

默认链接关系：

```text
<local-root>\skills\personal\<skill-name>
    ↓ Junction
%USERPROFILE%\.codex\skills\personal\<skill-name>
```

GitHub 认证由用户或 Git Credential Manager 完成；不要在 Skill 或脚本中保存密码、Token、验证码。
