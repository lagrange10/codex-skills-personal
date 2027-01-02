# Orca Bot 头像素材（setup/bot-avatars/）

这里原样收录了 3 个 Orca Bot 的 `512×512` PNG 头像，直接用中文 bot 名命名，方便换电脑或让远端 Agent 按路径直接拉取！它们只是静态图片素材、不是需要挂载的 Skill，所以独立放在 `setup/bot-avatars/` 里，不会挤占日常 Skill 菜单。

## 头像清单

| Bot 名称 | 文件名 | 格式与尺寸 | 字节数 | SHA-256 |
| --- | --- | --- | --- | --- |
| 防御龙经理 | `防御龙经理.png` | `512×512` PNG | `385,594` | `1181e7cd325f4bdbd3a935897734897fce483bcb36004d9c8c111ba9a61c5d6e` |
| 基米猫助理 | `基米猫助理.png` | `512×512` PNG | `433,236` | `138d3a9594b3f03b253c4411dfade5a33c35510a2905d88698cfbf2fa53e4c06` |
| 氦猫猫小助理 | `氦猫猫小助理.png` | `512×512` PNG | `512,645` | `8a1cf66e1d7d67c5de38c1da99df889ac12a9fb9d447876e31eb77f9c1d775a9` |

## 远端拉取方式

只需要这 3 张图时，用 `sparse-checkout`（稀疏检出，只拉指定目录）最省流量：

```bash
git clone --filter=blob:none --sparse https://github.com/lagrange10/codex-skills-personal.git
cd codex-skills-personal
git sparse-checkout set setup/bot-avatars
```

要拿整仓，直接普通克隆就行：

```bash
git clone https://github.com/lagrange10/codex-skills-personal.git
```

## 维护说明

- **保持原图字节一致**：更新头像时直接用导出的原版 PNG 覆盖，顺手重算字节数和 SHA-256 更新上表；别跑有损压缩或改名脚本。
- **不混入本机私有路径或凭据**：本仓库面向跨设备复用，这里只保留公开的 bot 名称、图片文件与校验信息。
