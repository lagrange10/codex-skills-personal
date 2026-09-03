---
name: nacos
description: Use when synchronizing personal Codex skills through a private GitHub repository as a low-cost Registry-style workflow. Keep one canonical source, preserve the personal/company boundary, and update local Codex discovery safely.
---

# GitHub Skill Sync Workflow

这里的 `nacos` 是同步治理入口；实际媒介是 GitHub 私有仓库，不要求运行 Nacos 或购买 MSE。

## Authority

- GitHub repository: `https://github.com/lagrange10/codex-skills-personal`
- Local clone: `E:\Codex\skills-governance`
- Canonical content: `E:\Codex\skills-governance\skills\personal\`
- Local Codex discovery: `%USERPROFILE%\.codex\skills\personal\`

仓库中的个人 Skill 是唯一信源。不要在本机发现目录维护第二份可编辑副本；优先使用 Junction 指向仓库文件。

## 上传方：发布 Skill

上传方负责把变更写入唯一信源：

1. 只在仓库的 `skills/personal/<skill-name>/` 编辑。
2. 确认内容不包含公司代码、内部路径、凭证、Token 或公司专属流程。
3. 使用 `quick_validate.py` 验证 Skill 结构，并检查实际 diff。
4. 确认目标仓库和文件清单后提交并推送到 `main`。
5. 交付提交号、变更的 Skill 名称和验证结果。

## 接入方：获取 Skill

接入方负责把已发布版本接入本机：

1. 在本机仓库执行 `git pull --ff-only`；出现本地冲突时停止，不覆盖本地改动。
2. 运行同步脚本，建立或刷新本地 Junction：

```powershell
E:\Codex\skills-governance\scripts\update-personal-skills.ps1 -UseJunction
```

3. 检查 `%USERPROFILE%\.codex\skills\personal\<skill-name>` 的 Junction 目标指向 E 盘仓库。
4. 读取目标 `SKILL.md` 的实际内容，并记录接入的提交号。

上传方改变 GitHub 内容，接入方只拉取和验证；接入方不得直接编辑发现目录。

## Company adapter

公司 Skill 不进入个人仓库。公司适配层可以引用本地同步后的个人核心，例如：

```text
..\..\personal\unity-code-flow-core\SKILL.md
```

适配层只增加公司上下文，不复制个人核心内容。

## Safety and evidence

- GitHub 认证由用户或 Git Credential Manager 完成；不要索取或记录密码、Token、验证码。
- 推送前确认目标仓库和待提交文件；发现公司内容时停止推送并拆分。
- 同步完成后检查 Junction 目标、Git 工作区状态和目标 Skill 的实际内容。
- 不要为了 Skill 同步创建云服务器、MSE 实例或 Nacos 服务。
