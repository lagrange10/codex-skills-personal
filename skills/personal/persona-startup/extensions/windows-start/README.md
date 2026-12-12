# Windows 启动与远程接入 Persona

本目录将 **首次本机部署**、**日常本机启动与恢复** 和 **按需手机远程接入** 分开管理：日常启动只恢复本机组件，不默认开启手机远程入口，也不要求手机在线。

## 首次本机部署

先安装 Python 3.10 及以上版本、PowerShell 7.4 及以上版本和 Caddy。准备可访问的 WSL Persona Hub，完成 Windows Persona Link 配对。需要终端 Agents 时再安装 Windows 原生版 herdr，需要 Antigravity companion 时再准备 Node.js 和 Antigravity CLI。架构背景与手动部署参考见 [家庭 Docker 部署](../../../../../deployments/persona-home-docker/README.md)。

首次部署先查询 Persona 官方最新稳定发行版和该版本的部署说明，使用该版本匹配的 Compose、镜像、Link 和节点，校验官方下载的摘要；不要直接照搬家庭部署模板中固定的历史版本。Caddy、herdr、Antigravity CLI 和 Tailscale 也分别查询官方最新稳定版和兼容要求，按官方发布清单校验后安装。用户指定版本时按指定版本操作；无法核实版本或兼容性时说明阻塞，不自动退回旧版。旧版文档中的版本号和实测记录仅供排障参考。

将 `persona.local.example.json` 复制成此目录的 `persona.local.json`（只保存在目标电脑，不要提交到仓库）。程序先读取填好的路径，空值使用 PATH 上的程序或系统默认位置。相对路径以 JSON 文件所在目录为基准，支持含空格的目录。也可用 `--config` 或环境变量 `PERSONA_CONFIG` 指向单独保存的 JSON。WSL 内的 `wsl_hub_dir` 填 Linux 绝对路径。**为兼容 `start_persona.py`，JSON 中所有配置值均保持字符串格式**（留空即使用默认值）。

| 配置 | 用途 |
| --- | --- |
| `wsl_distro`、`wsl_hub_dir` | 选择 WSL 发行版和运行官方 Compose 的目录。 |
| `pwsh_bin`、`caddy_bin`、`herdr_bin` | 选择本机可执行文件。 |
| `state_dir` | 保存证书副本和启动日志。默认为脚本旁的 `.state/`。 |
| `agy_bin`、`node_bin`、`agy_proxy` | 可选的 Antigravity companion 设置。代理地址只写进本机配置。 |
| `agy_profiles_dir` | 可选的 Antigravity 账号配置目录，默认为 Windows 用户的 `%LOCALAPPDATA%/PersonaExtensions/agy-accounts`。 |
| `remote_tcp_port`、`remote_target_port`、`remote_health_port` | 可选的按需手机远程接入端口（字符串，留空分别默认 `18662`、`18662`、`18660`）。不影响现有本机配置。 |

`agy_bin` 只供启动器使用，不会自动修改 Persona Link 或节点的 PATH。若找不到内置 companion，先分别确认 CLI 路径、节点进程可见的 PATH、Node.js 和节点日志；源码中的查找规则与当前实际运行版本要分别核验。可运行 `python .\start_persona.py --config <配置路径> --add-agy-to-user-path` 将 CLI 所在目录追加到当前用户 PATH；命令保留原条目并避免重复，不会重启服务。已运行的 Link 和节点不会自动继承新环境，应等任务空闲后按实际启动方式刷新环境并重启，再验证节点发现 CLI、companion 连接和真实会话。PATH 配置不等于代理出口验证。

在 Windows 上将 WSL 主数据放到指定盘时，分别核对发行版虚拟磁盘、Docker 数据及安装下载缓存的实际位置；`wsl --install --location` 指定发行版目录，不代表系统组件或下载临时文件完全不占 C 盘。2026-12-11 的一次安装中，指定非系统盘后 C 盘可用空间仍减少，具体来源未确认；改从官方源下载并校验根文件系统后导入，虚拟磁盘位于指定盘。不要据此推断每次安装都会产生相同占用。 [WSL 命令参考](https://learn.microsoft.com/en-us/windows/wsl/basic-commands)

## 日常本机启动与恢复

日常启动使用 `Open-Persona.cmd` 或 `start_persona.py`，负责恢复 WSL Hub、Windows Persona Link、本机 Caddy 网关、可选 herdr 和可选外部 Antigravity companion，**不会修改 Tailscale Serve 或要求手机在线**。

双击 `Open-Persona.cmd`，或把它添加到 uTools。启动器会从 `PERSONA_PYTHON`、Python Launcher 或 PATH 找到 Python。脚本启动后通过网页健康检查再继续启动 herdr，成功后打开 `http://127.0.0.1:18766/`。要检查服务而不打开网页，可以运行 `Open-Persona.cmd --check`。失败时查看 `startup.log`，Caddy 启动器的输出保存在同目录的 `gateway-startup.log`。

需要在 Windows 登录时启动，可运行 `python .\start_persona.py --install-autostart`。任务会按当前用户运行，并在启动失败时每隔一分钟重试，最多三次。已有同名任务时，先核对它指向的脚本和配置。搬动目录后也要更新 uTools 和 Windows 任务指向。

验收时先看到 `Persona ready`，再打开网页，从助手发一条测试消息。需要 Agents 时，从侧栏单独创建 Codex 会话并收一条回复。配置了 `agy_proxy` 或选择了 Antigravity 账号时，启动器会接入单独的 companion。代理配置传给该进程及其子进程。

有指定代理出口地区的要求时，在实际会话期间核对代理控制器中相关目标的活动连接及其节点链，并单独验证出口地区；代理环境变量、一次 IP 定位或 `ready` 日志本身不能证明全部请求始终走指定地区。检查节点重启、账号切换期间是否短暂启动内置 companion：2026-12-11 本机重启节点后，内置 companion 先启动，外部 companion 随后接管；前者的代理路由未验证。不得据此声称整个启动过程都符合指定地区要求，也不得为诊断违反用户禁止直连的约束。 [v0.15.0 节点源码](https://github.com/nwverse/persona/blob/v0.15.0/server/internal/node/agybridge.go)

## 按需手机远程接入（Tailscale Serve）

需要从手机访问本机 WSL 中的 Persona Hub 时，使用独立脚本 `start_persona_remote.py`。前提是 WSL 中的 Hub 已通过日常本机启动就绪，且 WSL 与手机均已手动安装并登录同一个 Tailnet。

```powershell
# 只读检查：不修改 Tailscale Serve 或任何服务
python .\start_persona_remote.py --config <配置路径> --check

# 按需建立或幂等核对私网 TCP 18662 转发
python .\start_persona_remote.py --config <配置路径>

# 可选：自定义端口或输出结构化 JSON（不含凭证或配对链接）
python .\start_persona_remote.py --config <配置路径> --port 18662 --json
```

脚本复用 `--config` / `PERSONA_CONFIG` 和 `wsl_distro` 约定；命令行 `--port`、`--target-port`、`--health-port`、`--wsl-distro` 会覆盖本机 JSON 中的对应项，默认兼容 `18662 -> 127.0.0.1:18662`（健康检查端口 `18660`）。

行为与安全边界：

- **只走私网 Tailnet**：使用 `tailscale serve --bg --tcp=<port> tcp://127.0.0.1:<target_port>`，始终保持 raw TCP 转发，由 Persona Hub 负责 TLS 与配对指纹；**不使用 Funnel 或任何公开互联网入口**。
- **幂等与冲突保护**：目标转发已存在且一致时直接验证通过，不重复写入；若同一端口已被其他转发目标、HTTP/HTTPS 处理器、TLS 终结或 Funnel 占用，立即报告冲突并停止，**不会覆盖或清空其他 Serve 规则**。
- **只读 `--check`**：仅查询 Hub 健康、Tailscale 守护进程与登录状态以及当前 Serve 规则，绝不修改 Serve 或启停服务。
- **明确报错、不越权**：缺少 WSL/Tailscale、`tailscaled` 未运行、未登录、Hub 不健康或权限不足（含 Tailnet 未启用 Serve）时明确报告并退出，**不自动安装软件、不登录或切换账号**。
- **输出脱敏**：只输出私网 Tailscale 地址、端口、登录状态和验证结果，**不输出配对链接、令牌、密码、AuthURL 或用户隐私信息**。

### 手机端发现、配对与分层验收

- **Android 应用发现**：排查或操作手机端时，不能仅凭包名包含 `persona` 判断。现场实测应用包名为 `com.chirpet.jarvis`，相关组件位于 `persona.android`；不同版本以实际设备查询结果为准。
- **配对前核对**：获取配对码仍在 WSL 的 Hub 运行目录按需执行 `docker compose exec edge personad hub pair`（不要把配对链接写入仓库或日志）。扫码/打开链接前，先核对手机中是否已有配对 Hub、目标地址与公钥指纹；若界面提示替换当前配对，先确认替换会覆盖已有连接配置再继续。
- **分层验收**：分开报告四项结果——（1）电脑端私网入口与 Serve 状态，（2）手机网络到服务端口连通性，（3）手机 App 配对与连接状态，（4）手机 App 实际发送并收到助理/Agent 回复。一次端口连通或电脑端 CLI 成功不证明手机 App 实际收发。若测试移动数据需要关闭手机 Wi-Fi，须先记录原状态并确保测试后恢复，且不得将“仅移动数据端口连通”表述为“移动数据对话已通过”。

更多家庭网络架构背景与独立 Linux/NAS 方案见 [家庭 Docker 部署](../../../../../deployments/persona-home-docker/README.md#tailscale-远程访问)。

## 切换 Antigravity 账号

`shared` 指 Windows 当前的 Antigravity 登录。给其他账号取本机别名，例如 `personal-2`。先用官方 CLI 打开 Google 登录，在浏览器完成授权，再切换。

```powershell
python .\start_persona.py --agy-action login --agy-profile personal-2
python .\start_persona.py --agy-action status --agy-profile personal-2
python .\start_persona.py --agy-action switch --agy-profile personal-2
python .\start_persona.py --agy-action switch --agy-profile shared
```

如果配置放在别处，每条命令加同一个 `--config <路径>`。命名账号使用独立配置目录和 CLI 的文件凭据模式。账号文件由官方 CLI 保存，放在本机用户目录。如果旧 companion 仍有 Antigravity 工作进程，等它空闲后再切换。

切换会重启本启动器管理的 Antigravity companion。启动器等它连上 Windows Node 后才记录选择，此后同一份配置会跟随最近的选择。到 Persona「资源 → 订阅额度 → 立即查询/复查」核对账号和更新时间，并新开 Antigravity 会话发一条测试消息。旧额度缓存有自己的更新时间，新会话的收发可以单独验收。

## 更新 Docker Hub

`update_persona.py` 用同一份本机配置定位 WSL 的 Compose 目录。WSL 中需要 Python 3.10、Docker Compose 和 tar。脚本默认读取 GitHub 的最新稳定版本并和 `.env` 的镜像标签比较，也可以传入指定的稳定版本。

```powershell
python .\update_persona.py
python .\update_persona.py --apply
python .\update_persona.py --apply --version 0.15.0
```

使用 `--apply` 时，脚本先准备目标镜像，把 PostgreSQL 的逻辑备份和部署文件保存在 WSL 的 `backups/update-*/`，再重建 Persona 的 Docker 服务。Edge、Hub 和 Manager 都要处于运行状态，Edge 和 Hub 还须报告目标版本。官方 Compose 的部分服务没有定义容器健康检查，因此脚本自行确认这些条件。当前适用的是未处于切换中的蓝槽部署。Windows Link、手机端和 PostgreSQL 镜像各自走自己的更新流程。

镜像拉取默认最多等待 30 分钟。慢速网络可以延长等待时间。如果 Windows 下载更快，可在那里下载官方镜像归档，按发布清单核对 SHA-256 后导入 WSL 的 Docker。把已验证的镜像摘要交给 `--local-image-digest`，脚本会核对当前标签对应的镜像再升级。导入单架构归档后与重新从注册表拉取后的摘要可能不同，应使用与 Docker 当前镜像标识或仓库摘要匹配、且已经验证的值。

```powershell
python .\update_persona.py --apply --pull-timeout 3600
python .\update_persona.py --apply --version 0.15.0 --local-image-digest $verifiedDigest
```

如果新版启动失败，脚本会恢复旧的镜像标签并尝试启动旧版。数据库如果已被新版迁移，旧版可能仍无法启动。这时用脚本输出的备份位置处理。 [官方 Docker 更新说明](https://github.com/nwverse/persona/blob/v0.14.0/docs/operations/docker.md#upgrading)
