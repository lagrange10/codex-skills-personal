# Persona 从本机助理到无线接入

截至 2026 年 12 月 9 日，Windows 上已验证两种用法。在本机网页的「助手」发消息，WSL 中的 Persona Hub 会把任务交给 Windows 上的 Codex CLI。左侧「Agents」也已能通过 `herdr` 启动新的 Codex 终端会话并收到回复。Android 已通过 USB 完成隔离 Hub 的往返测试。公司 VPN 也能连入，手机无线直连正式 Hub 仍待验证。

研究的业务目标是让一批可预测的开发任务在上班前就开始跑。最先交付的是本机操作。下一步能做到哪里，取决于两件事：手机是否有一条获准的访问路径，以及这条路径会把哪些数据带到手机或家庭服务器上。

```mermaid
flowchart LR
    Web["Windows 本机浏览器"] -->|"通过回环地址访问网页和 API"| Hub["WSL 中的 Persona Hub"]
    Phone["获准的 Android 手机"] -.->|"无线方案待验收：经获准入口发送 HTTPS / WSS"| Hub
    Node["Windows Persona Link 和执行节点"] <-->|"Link 主动连 Hub，接收任务并回传状态"| Hub
    Node -->|"启动 Codex CLI"| CLI["Windows 上的 Codex"]
    Node -->|"为 Agents 创建交互终端"| Herdr["Windows 上的 herdr"]
    Herdr -->|"在终端中运行 Codex"| CLI
```

## 本机网页和 Codex

Hub 运行在 WSL2 Ubuntu 的 Docker Compose 里，Windows 上的 Persona Link 和执行节点负责接任务。HTTPS 健康接口返回 `ok: true` 说明 Hub 在线。助理就绪检查显示 `ready=true` 时，还需要发一条消息来验证模型、登录和运行环境。最初选用的 Claude Code 停在首次引导。切换到已经登录的独立 Codex CLI 后，才收到了回复。

切换前在 **Persona Link 实际启动执行节点的环境** 中核对 `codex --version` 和 `codex login status`。本次 Windows 曾优先找到桌面附带的 Codex，且临时目录使用了短路径。让执行节点的 `PATH` 优先找到独立 CLI，并将该进程的 `TEMP`、`TMP` 设成完整路径后，探针通过。若旧主对话出现会话 ID 无法解析或消息排队，可先从独立测试聊天验证，再用 Persona 的「新主对话」保留旧记录并建立新会话。 [Windows 接入文档](https://github.com/nwverse/persona/blob/v0.12.0/docs/operations/windows.md) · [模型配置](https://github.com/nwverse/persona/blob/v0.12.0/docs/assistant/model-config.md)

### 让浏览器访问 Hub

本次 `18660` 能加载网页，普通 HTTP API 调用受部署设置限制。我们在 Windows 上加了一个只监听 `127.0.0.1:18766` 的 Caddy 入口。浏览器访问回环地址，Caddy 把网页、API 请求和 WebSocket 转到 `127.0.0.1:18662`，并核验 Hub 证书和证书中的 DNS 名称。原 Compose 端口也保持回环绑定，适用于 Windows 能从回环地址访问 WSL 映射端口的部署。

在 WSL 的 Compose 运行目录用 `openssl x509 -in ./data/tls/hub.crt -noout -ext subjectAltName` 查看证书里的 `DNS:` 值，将公开证书 `hub.crt` 复制到 Windows 本机可读位置。下面是本机示例 `Caddyfile`。

```caddyfile
{
	admin off
}

http://127.0.0.1:18766 {
	bind 127.0.0.1

	@crossSiteAPI {
		path /api/*
		header Sec-Fetch-Site cross-site
	}
	handle @crossSiteAPI {
		respond 403
	}

	handle {
		reverse_proxy https://127.0.0.1:18662 {
			transport http {
				tls_server_name {$PERSONA_HUB_TLS_NAME}
				tls_trust_pool file "{$PERSONA_HUB_CERT_PATH}"
			}
		}
	}
}
```

在 Windows PowerShell 中替换下面的证书路径和 DNS 名称，再运行 Caddy。TLS 信任范围只包括此 Hub 的上游证书。

```powershell
$env:PERSONA_HUB_CERT_PATH = 'C:/path/to/hub.crt'
$env:PERSONA_HUB_TLS_NAME = 'hub.example.invalid'
caddy validate --config .\Caddyfile --adapter caddyfile
caddy run --config .\Caddyfile --adapter caddyfile
```

在另一个窗口运行 `curl.exe -fsS http://127.0.0.1:18766/api/v1/health`。在同一台电脑的浏览器打开 `http://127.0.0.1:18766/`，按页面提示使用当前 Hub 的一次性配对码。进入「助手」后新建一条测试聊天，要求 Codex 只回复 `LOCAL-PERSONA-OK`。本次网页确实收到这条回复，在 Windows 的 Codex JSONL 会话记录中也找到了同一条助手消息。

### 启动 Agents 的 herdr 服务

助手测试通过时，侧栏仍报 `The agent service (herdr) ... has stopped`，点击 `Restart` 返回失败。两个界面调用的执行方式不同。助手可直接调用 Codex CLI，Agents 创建交互终端时需要 Windows 上的 classic `herdr`。Persona v0.12.0 的 Windows 代码明确返回 `starting herdr is not supported on Windows`。同版本网页调用的自动安装器也只提供 Linux 和 macOS 包。 [Windows 启动源码](https://github.com/nwverse/persona/blob/v0.12.0/server/internal/node/herdrstart_windows.go#L11-L13) · [自动安装源码](https://github.com/nwverse/persona/blob/v0.12.0/server/internal/node/herdrinstall.go)

1. 从 herdr 官方发布页获取原生 Windows 构建，按发布页校验归档。本次使用 `herdr 0.9.5` 的 x86_64 ZIP，将 `herdr.exe` 与随包的 ConPTY 文件一起解压。 [herdr v0.9.5 发布页](https://github.com/herdrdev/herdr/releases/tag/v0.9.5)
2. 在 Windows 用 `Get-Command pwsh` 找到 PowerShell 7。在 `%APPDATA%\herdr\config.toml` 的 `[terminal]` 节中将 `default_shell` 设成该可执行文件的绝对路径。例如 `default_shell = "C:/Program Files/PowerShell/7/pwsh.exe"`。 [Persona Windows 的 herdr 指南](https://github.com/nwverse/persona/blob/v0.12.0/docs/operations/windows.md#herdr)
3. 在运行 Persona Link 的同一个 Windows 用户的桌面会话中执行 `.\herdr.exe server`。另开一个 PowerShell 运行 `.\herdr.exe status server`，看到 `status: running` 和 `endpoint_compatible: yes` 后，再看网页红字是否消失。
4. 在网页选择 **Agents → New agent**，指定 Windows 电脑和 Codex，用一条无业务数据的消息验证。左侧显示 `Codex · herdr`，右侧收到回复，Windows 的 Codex 会话文件也含有同样的回复，三者均已实测。

重启电脑后，本次环境仍需恢复 Caddy、Persona Link、执行节点和 `herdr`。曾尝试用 Persona Link 的计划任务恢复，任务触发后未观察到新的进程。Windows 官方指南提供在当前用户登录时运行 `herdr server` 的计划任务方案，本次采用手动启动。已有 Codex 桌面聊天另走桌面集成，能读历史的会话仍可能标记为只读。原聊天在 Codex 桌面里继续，或从 Persona 创建由它管理的新会话。 [Windows 的启动与桌面会话说明](https://github.com/nwverse/persona/blob/v0.12.0/docs/operations/windows.md)

## 手机拔线之后

最初先区分了体验界面和执行真实任务。iPhone 可以通过 TestFlight 的演示模式查看模拟任务。本次使用 Android，先安装官方发行版，再通过 USB 连真实 Hub。USB 调试授权通过后，可以用 `adb reverse` 让手机访问电脑上的 Hub 回环端口。手机输入 `127.0.0.1` 时，本来指向手机自己，USB 转发在两台设备之间补上了这一跳。拔线只会切断该访问路径，Codex 仍可继续在电脑执行。

系统曾拒绝一次 VPN 客户端的 APK 安装，错误为 `INSTALL_FAILED_VERIFICATION_FAILURE`，具体原因未确定。后来通过 Google Play 官方渠道安装成功。Persona 的软键盘曾一度不弹出，同一输入法在浏览器可用，重新聚焦 Persona 输入框后恢复，触发原因仍待确认。 [Persona v0.12.0 发行版](https://github.com/nwverse/persona/releases/tag/v0.12.0)

在个人环境，家庭 Wi-Fi 直连需要手机能到达主机的局域网地址。相同的 Wi-Fi 名称、测试设备网络或已配对都不能单独证明设备可互通。家庭 WSL2 默认为 NAT 时，还要测 Windows 到 WSL 的入口。此前用 Tailscale 在移动数据上验证过无线访问。公司环境另外核对了受限软件清单，随后断开并只移除了 WSL 中的 Tailscale 软件包，复测 Hub 本机健康接口仍成功。个人环境的安装与配对步骤见 [部署 README](README.md#2-选手机到-hub-的连接方式)。

### 公司 VPN 在哪里停住

Android 使用企业允许的 VPN 客户端后，成功访问了一个公司内网服务，也连接到目标 Windows 的远程桌面 TCP `3389`。这里验证的是端口连通。同期，往同一台电脑的 Persona HTTPS `18662` 超时。正式 Hub 当时只监听回环，临时在 Windows 的内网地址运行固定响应探针也未从手机连通。现有观测只能把故障缩小到手机 VPN 到工作站该端口的链路。Windows 入站防火墙和上游访问策略仍需分别验证。`3389` 保留给既有远程桌面服务。

已有浏览器桥接方案提供了一个先例。移动浏览器访问公司入口，工作站上的 Bridge 先向入口登记自己的地址，入口再按登记转发请求，浏览器结果以 SSE 更新。因此，手机可打开代理的登录页，只能验证手机到代理这一段。Persona 仍需要独立的获准入口，代理还要能到 Hub 的 HTTPS 端口。Persona 原有的配对、认证和 WebSocket 协议由 Hub 处理。

本地原型先用固定文本分别验证了 HTTPS 响应和 WebSocket 消息。Android 经 USB 进入原型，完成了隔离 Hub 配对，并通过会话接口读到 Windows Codex 返回的 `PERSONA-INGRESS-OK`。这证明了代理和 Hub 连接方式的可行性，正式无线入口尚未配置。生产部署仍可只用一个 Hub，隔离 Hub 用于验证来源判断及配对行为。

隔离实验中，用普通 HTTP 反向代理接入 Office network mode 得到 `403 private_network_only`。改用受信任的 TCP 上游通过 PROXY protocol 传真实来源后，模拟内网返回 200，模拟外部来源返回 403，缺少 PROXY 头的连接被拒绝。启用 Office mode 的一次正式 Compose 试跑同时影响了本机和执行节点访问，已回退。隔离的原生部署能正常接受本机 HTTPS。实际企业入口仍需核对允许的来源、回源、证书与 WSS，代理测试结果不能代替这些验收。 [Persona Office network mode](https://github.com/nwverse/persona/blob/v0.12.0/docs/operations/network.md#office-network-mode) · [PROXY protocol](https://github.com/nwverse/persona/blob/v0.12.0/docs/operations/network.md#proxy-protocol)

### 把 Hub 放在家里会改变哪一段

Windows 上的 Persona Link 可以主动连 Hub，工作站这一侧通常只需要获准的出站连接。家里还得提供公司电脑和外出的手机都能访问的地址。`192.168.1.20` 是家里的私有地址，公司网通常没有到这条家庭网段的路由。能打开普通 HTTPS 网站只能证明某条出站连接成功，能否连接指定家庭 Hub 还要看目标地址、网络策略、证书和连接器握手。真实工作站到家庭 Hub 的完整链路尚未验证。

## Hub 和管理进程保存了什么

家庭 Hub 的讨论取决于实际数据流。用 Persona v0.12.0 搭了隔离的 WSL Hub、默认管理进程和 PostgreSQL，再让 Windows Codex 执行。用合成文本和图片发送、重启、断开 Link、查数据库与执行端会话文件，再检查备份。这样可以复核数据是在服务器保留，还是从在线的执行端取回。

| 测试对象 | 本次观察 |
| --- | --- |
| 助手提问正文 | 默认管理进程的 PostgreSQL 记录、搜索索引和输入记录命中测试文字。重启后仍在，从发送记录表导出的备份中也能看到。 |
| 普通 Codex 回复 | 在 Windows 的 Codex 会话文件和执行节点记录中找到测试标记。服务器两套数据库和检查的 Hub 文件中未见标记。断开执行节点后查询该会话返回 `503 node_unreachable`。 |
| 普通文件预览和上传 | 两种请求经过 Hub。测试上传文件在执行端落盘，读回字节相同。此次未在 Hub 文件或两套数据库检出样本内容。 |
| 待办图片 | 图片原始字节存于管理进程的 PostgreSQL。重启 Hub、让执行电脑离线后下载，图片摘要仍与原样本一致。 |
| 配对、设备和连接记录 | Hub 核心保留设备、配对、连接和审计信息，运行目录还有服务器私钥。迁移时应把 Hub 数据库、管理进程数据库及运行目录都纳入盘点。 |

上述结果限于测试版本和操作。归档、聊天图片、手机缓存与其他扩展仍待检查。家庭部署共置 Hub 和默认管理进程时，应按服务器能留存提问、待办图片、身份与访问记录来评估。 [官方 Docker 备份说明](https://github.com/nwverse/persona/blob/v0.12.0/docs/operations/docker.md) · [管理进程的数据库](https://github.com/nwverse/persona/blob/v0.12.0/docs/assistant/managers.md#database)

## 这些证据支持什么政策判断

内部资料的核对范围包括集团 GenAI 使用政策、数据分类、信息安全红线、IT 的白名单与试用规则，以及个人设备 VPN 和远程桌面指南。下表记录研究判断，供评估具体用例。

| 已核对的政策主题 | 对本用例的意义 |
| --- | --- |
| 自动化、试用和工具批准 | 自动化重复开发工作、初版代码和调试可以说明业务价值。内部规则为受控试用、自托管工具评估和例外申请提供了渠道。非白名单工具的试用资料明确要求使用非公司数据，公司设备或网络上的 Agent 工具需要按流程获得明确批准。 |
| 公司数据分类与存储 | 本次查到的分类把源代码列为受严格保护的信息。任务标题、提示词、仓库路径、附件、日志和备份均需盘点。本人负责、仅用于工作、消息少，这些条件可以缩小申请范围。家庭 Hub 会持久化部分数据，存储位置仍需要评估。 |
| 个人设备远程访问 | 企业 VPN 和指定工作站的远程桌面已有申请路径。它们的获准范围是相应设备、账号和服务。个人设备显示远程桌面与家庭服务器接收、存储工作消息，涉及不同的数据处理。 |
| 网络接入与先例 | 已有浏览器桥接可说明架构先例。内部网络授权表单可以请网络团队评估工作站的受限 HTTPS/WSS 入口或独立代理路由。当前研究未找到 Persona 家庭 Hub 接入真实工作会话的获批先例。 |

如果业务只需提前启动一批任务，可以先评估更小的试点。公司侧保存完整提示词和任务定义。获准设备仅发送预先约定的任务编号，并接收「已开始」「已完成」「待确认」等简短状态。代码、日志和产出在公司侧处理。任务编号、状态以及时间也要纳入字段审批及留存检查。先用合成任务测量提前启动率、上班时可直接复核的比例，再用测试字段核对手机、数据库、日志和备份实际保留了什么。

已经可用的是本机助手和 Agents。获准的远程桌面可作为另一路径，登录后在公司电脑内部操作本机网页。若要从手机 Persona 无线派发，先拔掉数据线再经获准地址配对，从手机发一条合成消息并收到 Windows Codex 回复。最后断开 VPN，核对手机已无法访问该地址，同时确认本机助理依然可用。家庭 Hub 方案还需要单独验证出站握手和数据边界，涉及真实会话时应以实际批准范围为准。
