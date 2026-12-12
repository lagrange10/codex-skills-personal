# Persona 家庭 Docker 部署

用官方 Compose 在个人设备上部署一个新的 Persona Hub。Hub 管理手机和电脑的连接，执行任务的电脑通过 Persona Link 接入，Codex 等 Agent 在该电脑上运行。本目录保存的模板基于历史验证过的 Persona v0.12.0，提供架构背景、扩展沙箱配置和安全的本机起步参考；**首次新装请先核验 Persona 官方最新稳定发行版及对应 Compose、镜像、Link 与手机端兼容性**，不要直接照搬固定旧标签。

本仓库在 Windows 上将 **首次本机部署**、**日常本机启动** 和 **按需手机远程接入** 分开管理：日常启动与按需手机接入操作以 [Windows 启动说明](../../skills/personal/persona-startup/extensions/windows-start/README.md) 为准，本文保留家庭部署的架构背景与独立 Linux/NAS 步骤。

## 1. 在家启动 Hub

建议用家中常开的 Linux 电脑或支持 Docker Compose 的 NAS。Windows 上的 WSL2 Ubuntu 也跑通过同一套服务，但 WSL 的 NAT 和退出行为需要额外照顾。只想在家保持 Hub 常驻时，先选 Linux 或 NAS。

在 GitHub 获取此目录，再复制到独立的运行目录，让版本控制和实际运行数据各自存放。下列命令从本目录执行，目标目录应当是新目录。

```sh
mkdir -p "$HOME/persona-home"
cp compose.yaml extension-seccomp.json .env.example .gitignore "$HOME/persona-home/"
cd "$HOME/persona-home"
cp .env.example .env
docker compose config --quiet
docker compose up -d
docker compose ps
curl -fsS http://127.0.0.1:18660/api/v1/health
```

看到健康接口返回 `ok: true` 后，可以在 Hub 主机打开 `http://127.0.0.1:18660`。安装中 PostgreSQL 会生成新的数据库密码，Hub 会生成自己的身份和密钥。默认两条端口仅向本机开放。Compose 使用 `edge`、`hub-blue`、`manager` 和 `postgres` 四项服务，部分服务没有 Docker 健康检查，验收以网页和健康接口为准。

## 2. 选手机到 Hub 的连接方式

### 家庭 Wi-Fi 直连

手机和 Hub 主机需要在可互通的家庭网络中。确定 Docker 主机的局域网地址，例如 `192.168.1.50`，把下面的值填入运行目录的 `.env`。示例地址必须替换为自己的地址。

```dotenv
PERSONA_PUBLIC_URL=https://192.168.1.50:18662
PERSONA_TLS_PORT=192.168.1.50:18662
```

保留 `PERSONA_PORT=127.0.0.1:18660`，再运行 `docker compose up -d`。用家里手机验证能连到 HTTPS 端口，然后按下文配对。访客 Wi-Fi 或设备隔离可能挡住这条路径。WSL2 默认 NAT 时，Windows 里的局域网 IP 通常不属于 WSL，不能原样填进这个绑定示例。请先验证 Windows 到 WSL 的连接，再选择适用的 Linux/NAS 部署或 Tailscale 方案。

### Tailscale 远程访问

手机远程访问属于可选的按需能力，不要求随本机日常启动默认开启。在家里的 Hub 主机和个人手机安装 Tailscale，分别登录并加入同一个 tailnet。WSL2 安装时按 Ubuntu 版本使用 Tailscale 官方软件源；Android 可从应用商店安装，若商店无法下载，可从 [Tailscale 官方软件包站](https://pkgs.tailscale.com/stable/#android)下载 APK 并按其 SHA-256 文件核对。

保持 Compose 的两个端口都绑定本机，使用 Tailscale Serve 把私有网络的 TCP 18662 转发到 Persona 的本机 TLS 端口（仅在 tailnet 内生效，**不要开启 Funnel 或公开互联网入口**）：

- **Windows + WSL2 主机（推荐统一入口）**：先完成日常本机启动确认 Hub 健康，再按需运行独立脚本 [`start_persona_remote.py`](../../skills/personal/persona-startup/extensions/windows-start/start_persona_remote.py)（说明见 [Windows 按需手机远程接入](../../skills/personal/persona-startup/extensions/windows-start/README.md#按需手机远程接入tailscale-serve)），自动核对 Hub 健康、Tailscale 登录与 Serve 冲突并保持幂等：

```powershell
python .\skills\personal\persona-startup\extensions\windows-start\start_persona_remote.py --config <配置路径> --check
python .\skills\personal\persona-startup\extensions\windows-start\start_persona_remote.py --config <配置路径>
```

- **独立 Linux / NAS 主机**：在 Hub 主机直接核对并建立相同的私网 TCP 转发（先检查现有 `tailscale serve status`，避免覆盖同端口已有规则）：

```sh
tailscale ip -4
tailscale serve status
sudo tailscale serve --bg --tcp=18662 tcp://127.0.0.1:18662
tailscale serve status
```

手机使用 `https://<Hub 的 Tailscale IPv4>:18662`。这是 raw TCP 转发，Persona 的 TLS 和配对指纹仍从 Hub 来，手机应核对指纹。若要让新配对链接包含此地址，将运行目录的 `PERSONA_PUBLIC_URL` 更新为这个 HTTPS 地址并运行 `docker compose up -d`。如果此前已配对，也可在 Persona App 的「设置 → 连接」把此地址加为候选地址。

验证手机远程访问时应**分层报告**：分别确认电脑端私网入口、手机网络端口连通、手机 App 配对以及手机 App 实际收发对话。若为移动数据验证关闭手机 Wi-Fi 并断开 USB 转发，先记录原始状态并在测试后恢复 Wi-Fi；仅测通移动数据端口不能等同于移动数据实际对话已通过。

### 获取配对码与 Android 端核对

在 Hub 主机的运行目录执行：

```sh
docker compose exec edge personad hub pair
```

排查或安装 Android 端时，不能仅凭包名包含 `persona` 判断：现场实测应用包名为 `com.chirpet.jarvis`，组件位于 `persona.android`；不同版本以实际设备为准。用 Persona App 扫码或打开配对链接前，先检查 App 当前是否已配对其他 Hub，核对目标地址和公钥指纹；若界面提示替换当前配对，先确认其对现有连接的影响后再操作。Docker 版从 `edge` 服务生成配对码；请勿将配对链接或令牌写入仓库或共享日志。新装 Android APK 与发布清单应优先从 [Persona 官方发布页](https://github.com/nwverse/persona/releases) 获取最新稳定版（历史验证版参考：[v0.12.0](https://github.com/nwverse/persona/releases/tag/v0.12.0)）。

## 3. 接入执行电脑和 Codex

1. 按 [Persona Link Windows 安装说明](https://github.com/nwverse/persona/blob/v0.12.0/docs/operations/windows.md#install-and-start-at-logon)安装官方连接端和执行节点，用 Hub 生成的电脑配对链接绑定，确认电脑在线。
2. 在该电脑安装独立的 Codex CLI，并核对 `codex --version` 和 `codex login status`。确认 Persona 执行节点能找到这份 CLI。
3. 在 Persona 的「模型配置 → 主对话」选择 Codex，先发一条简单测试消息。要让新建 Agent 也默认使用 Codex，在「模型配置 → Agents」单独设置，并验证新会话确实由 Codex 执行。
4. 用手机确认能收到回复。若要停止、审批或继续某条已有桌面聊天，单独核对那条聊天是否提供对应操作。

仅在 Windows 本机使用时，可以在浏览器里完成同样的收发。依次验证助手回复和 Agents 新建终端会话。 [本机网页和 Codex](RESEARCH.md#本机网页和-codex)

## 4. 排障和维护

| 现象 | 先验证什么 |
| --- | --- |
| 手机只能本机连通时使用 | 查 App 的当前连接地址。若手机指向 `127.0.0.1`，该地址代表手机自己。改为可达的家庭 LAN 或 tailnet 地址后，再测拔线。 |
| Wi-Fi 上手机到电脑超时 | 先用无数据的临时服务验证手机能否到达主机端口。跨网段、防火墙和设备隔离都可能导致超时。 |
| Hub 在线但助理没有回复 | 健康接口和 `ready=true` 只证明服务、配置存在，实际收发才能证明模型可用。默认 Claude Code 可能卡在首次引导。 |
| Windows 启动 Codex 时提示用户目录短路径不存在 | 核对执行节点进程的 `TEMP` 和 `TMP` 是否使用完整路径，以及 PATH 是否优先找到独立 Codex CLI。 |
| 切换 Codex 后旧主对话消息排队 | 用独立测试对话验证 Codex。若旧主对话仍绑定失效的运行会话，使用 Persona 的「新主对话」保留旧记录，再验证新主对话实际收发。 |
| 能看到桌面聊天，但无法发送或停止 | 历史读取和控制使用不同接口。没有可用的桌面 IPC 或 app-server 控制端点时，该聊天可能只读。新建由 Persona 管理的 Codex 对话可单独验证。 |
| Windows 本机网页能打开，配对或助理 API 失败 | 分别核对 Hub 的 HTTP 和 HTTPS 入口。本文的本机网页方案把浏览器请求转发到 Hub 的 TLS 端口，并校验上游证书。 [本机网页配置](RESEARCH.md#让浏览器访问-hub) |
| Agents 报 `The agent service (herdr) ... has stopped`，点 Restart 后失败 | Persona v0.12.0 的 Windows 节点无法代为启动 classic herdr。手动运行 Windows 原生版 `herdr.exe server` 后，先核对运行状态，再从 Agents 创建一条 Codex 测试会话。 [herdr 修复](RESEARCH.md#启动-agents-的-herdr-服务) |
| WSL 停止后手机离线 | Hub 依赖 WSL 运行。按需用前台 `docker compose up` 保持该会话，并用健康检查确认恢复。常驻部署可考虑家中的 Linux/NAS。 |

更新前备份个人部署的 `.env`、Compose 配置、`data/` 下的 Hub 身份和状态，并按 [Persona Docker 备份说明](https://github.com/nwverse/persona/blob/v0.12.0/docs/operations/docker.md)分别导出 Hub 和内置 Manager 的 PostgreSQL 数据库。Codex 的工作目录和聊天由执行电脑管理，需要单独备份。这个仓库只维护重建模板和说明，运行目录的配置、数据库和备份应独立保存。

## 来源与验证范围

部署包收录了上游的 `deploy/docker/compose.yaml` 和 `extension-seccomp.json`。 [Persona v0.12.0](https://github.com/nwverse/persona/tree/v0.12.0) · [许可证](LICENSE.persona)

实测覆盖 Windows + WSL2 + Docker、Windows Persona Link、浏览器助手、herdr 中的 Codex 会话、Android 配对和 Tailscale 移动数据访问。家庭局域网直连取决于目标设备之间的实际可达性。公司网络、数据留存实验和政策研究见 [Persona 探索与实测记录](RESEARCH.md)。
