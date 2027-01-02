# 软件与设备环境配置（setup/）

换新电脑、重装某个软件或排查网络/外设环境时才用得上的部署工具，全收在这个目录里！它们**不再默认占满 `skills/personal/` 和各 Agent 的日常 Skill 菜单**——平时菜单里只留真正高频调用的 Skill，哪天要部署哪一套，直接翻下表点进对应子目录按说明开跑就行！

每个子目录本身依然保留了完整的 `SKILL.md` 和 `scripts/`：既可以自己照着命令跑，也可以在对话里直接把对应 `SKILL.md` 路径甩给 Agent 让它代劳。

## 已收编的环境配置包

| 目录 | 管什么软件 / 设备 | 典型使用时机 | 入口文档 |
| --- | --- | --- | --- |
| `easy-computer-use-setup/` | Windows 电脑控制三方案（`cua-driver`、`sandbox-desktop2`、`freefall-windows-mcp` 及 `scheduled-brief-adapter` 扩展）+ 日常控制路由说明书 `guide/` | 新 Windows 电脑选装桌面控制 MCP，或查多屏/后台通道排障 | [SKILL.md](easy-computer-use-setup/SKILL.md) |
| `ipad-agent-setup/` | Windows 上通过 USB 连接 iPad 的 `pymobiledevice3` 最小原型 | 换电脑后重搭 iPad 状态读取与截图链路 | [SKILL.md](ipad-agent-setup/SKILL.md) |
| `net-guard-kit/` | Windows 代理 / Clash TUN / IPv6 防“送中”体检、IP 纯净度评估与 DNS 自动修复工具包 | 新电脑配完代理后体检，或排查账号地区受限、IPv6 泄露、DNS `11 s` 卡顿 | [SKILL.md](net-guard-kit/SKILL.md) |
| `persona-startup/` | 个人 Persona 本机部署、启动恢复、Tailscale Serve 手机远程接入与 `extensions/` 扩展（含 `antigravity-proxy`、`home-docker`、`persona-ingress`、`proxy-lab`、`windows-start`） | 首次部署 Persona、日常启停排障，或用代理启动桌面应用 | [SKILL.md](persona-startup/SKILL.md) |

## 按需让 Agent 自动发现某个配置包

默认情况下，`nacos-skill-in-one` 只扫描 `skills/personal/` 的一级子目录，不会把 `setup/` 里的工具强行挂进所有 Agent。

如果某台电脑近期频繁用到其中一个（比如想让 Agent 随时直接看到 `easy-computer-use-setup` 里的 `guide/SKILL.md` 路由说明书），直接把它登记进本机未跟踪的 `nacos.local.json` 里的 `extraSkills`（本机额外挂载清单），再跑一次链接同步就能按需挂回：

```json
{
  "name": "easy-computer-use-setup",
  "source": "E:/Codex/skills-governance/setup/easy-computer-use-setup",
  "agents": ["codex", "antigravity"]
}
```

```powershell
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py agents link --repo . --apply
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py validate --repo . --all-agents
```

### 一键同步到其他电脑（`nacos.profile.json`）

在当前电脑登记好 `extraSkills`（直接写仓库相对路径 `setup/easy-computer-use-setup` 最省心！）后，跑这两条就能脱敏导出并推送给别的电脑复用：

```powershell
# 预览并导出仓库内可移植配置到 nacos.profile.json（自动跳过外部私密路径、剥离盘符专属选项）
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py profile export --repo . --apply

# 新电脑拉取仓库后，一条命令无损合并进本机 nacos.local.json 并挂好链接 / 规则 / Hooks
python -X utf8 skills/personal/nacos-skill-in-one/scripts/manage.py profile apply --repo . --apply --sync
```

## 静态资源

| 目录 | 内容 | 说明 | 入口文档 |
| --- | --- | --- | --- |
| `bot-avatars/` | 3 个 Orca Bot 的 `512×512` PNG 头像（`防御龙经理.png`、`基米猫助理.png`、`氦猫猫小助理.png`） | 静态素材备份，不是可挂载 Skill，方便跨设备或远端 Agent 直接拉取 | [README.md](bot-avatars/README.md) |

## 维护边界

- 以后新增“换电脑才装一次 / 绑死某个软件或设备”的工具包，直接往 `setup/<名称>/` 里放，并顺手补一行到本表！
- **别把本机凭证、token、真实地址或私有配置提交进仓库**；配置模板统一放 `*.example.*`，运行期私有文件留在本机忽略列表或仓库外。
