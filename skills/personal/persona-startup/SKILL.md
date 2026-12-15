---
name: persona-startup
description: 个人 Persona 扩展包。用于在 Windows 上区分并执行 Persona 首次本机部署、日常本机启动与恢复、按需手机远程接入（Tailscale Serve 私网转发），验证本机 HTTPS/WebSocket 转发，调试隔离 Hub TCP 入口，或查阅排障记录。
---

# 个人 Persona 扩展包

扩展入口见 [extensions/README.md](extensions/README.md)，Windows 操作细节见 [Windows 启动说明](extensions/windows-start/README.md)，Docker 家庭架构参考见 [家庭 Docker 部署](../../../deployments/persona-home-docker/README.md)。本机配置只保存在目标电脑，不写入仓库。

先明确当前任务属于哪一类，不要混为一谈：

1. **首次本机部署**：安装并配置 WSL Persona Hub、Windows Persona Link／节点、Caddy 本机入口，以及可选的 herdr、Node.js 与 Antigravity CLI。
2. **日常本机启动与恢复**：恢复已部署的本机组件（`extensions/windows-start/start_persona.py` / `Open-Persona.cmd`）。手机远程接入不是日常启动的默认项，也不要求手机在线。
3. **按需手机远程接入**：需要手机访问时，单独运行 `extensions/windows-start/start_persona_remote.py` 建立或核对 WSL 内的 Tailscale Serve 私网 TCP 转发。不要为此新建独立远程接入 Skill。
4. **Antigravity 桌面版代理启动**：使用独立的 [桌面版启动工具](extensions/antigravity-proxy/README.md)，本机代理配置与 Persona 进程分开；不修改已有插件、MCP 或账号。

## 首次本机部署与升级

首次安装默认使用安装当时官方发布的最新稳定版本，不把历史验证版本当成安装目标。先查询官方发布信息，按所选版本获取相互兼容的 Hub Compose、镜像和 Windows Link／节点；旧部署模板（如 `deployments/persona-home-docker/` 中的固定镜像标签及版本化链接）只作历史参考，不能直接用于新装。依赖组件（Caddy、herdr、Antigravity CLI、Tailscale）也查询各自的最新稳定版，核验官方清单或摘要后安装；用户明确指定版本时遵从指定版本。无法确认最新稳定版或版本兼容性时报告具体阻塞，不静默回退旧版。记录实际安装版本并完成健康及实际使用验收。

升级 Docker Hub 时，把镜像传输和容器就绪分开验证。拉取过慢时，可导入按官方清单校验过的镜像，再用摘要执行更新。Compose 出现 `has no healthcheck configured` 时，先查实际容器状态和 Edge、Hub 的服务版本。2026-12-11 从 `0.14.0` 升级到 `0.15.0` 时，这两项均在本机复现，修订后的脚本完成了更新。 [升级和恢复步骤](extensions/windows-start/README.md#更新-docker-hub)

## 日常本机启动与代理边界

在目标电脑恢复本机服务时，先检查 Persona、WSL、Link 和本机配置，再按 [Windows 启动说明](extensions/windows-start/README.md#日常本机启动与恢复)执行 `start_persona.py`（或 `Open-Persona.cmd`）。

本机验收分层进行：Hub 健康接口；Link `connected` 和 Node `online`；Edge 经本机入口与 Codex 助理实际对话；需要 Antigravity 时，在普通 `agy` 会话实际收到回复。独立 CLI 回复不能代替 Persona 会话验收。

代理边界：仅给外部 Antigravity companion 及其子进程传入 `HTTP_PROXY`、`HTTPS_PROXY`。Caddy 是浏览器访问 Hub 的本机反向代理。换账号时通过官方登录选择本机别名，再用 `--agy-action switch` 重建本启动器管理的 companion。Windows 上只改 `ANTIGRAVITY_CLI_CONFIG_DIR` 时仍可能读到系统登录，命名配置还需 `AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1`。本机使用一个空目录实测了这一区别。 [切换步骤](extensions/windows-start/README.md#切换-antigravity-账号)

启动器的 `agy_bin` 不等于 Persona 节点的可执行文件发现路径。内置 companion 未出现时，检查节点自身的 PATH、Node.js 和日志；启动器可通过 `--add-agy-to-user-path` 幂等追加 CLI 目录，已运行节点需刷新环境后再实测发现和代理链路。详见 [Windows 启动说明](extensions/windows-start/README.md)。

如果 Persona 使用 `shared`，而用户希望它和 VS Code 的 Google Antigravity 使用同一个账号，可用 VS Code 插件启动的 `agy.exe` 执行官方 `login`，在浏览器为目标账号登录。2026-12-11 在 Windows 上实测，插件的 CLI（1.5.29）和 Persona 的 `shared` 随后读到同一个账号，Persona 的订阅额度出现新采样，VS Code 插件稍后也更新了登录记录，无需重载窗口。验收时用 `login --status` 核对 CLI，再核对 Persona 的额度页和插件的账号。插件界面短时间内可能还显示上一次的登录。命名配置仍按上面的独立账号流程切换。

更新后若普通 `agy` 会话再次报地区资格 `403`，先核对当前 `agy` 版本、代理路由、`start_persona.py` 常驻进程和带 `--runtime agy` 的外部 companion 是否仍在。只有用户允许直连时才做直连对照；用户要求所有 Gemini 请求走代理时不得为诊断发起直连。不要只看启动日志中曾出现 `ready`；进程可能随后退出。外部 companion 缺失时，用已有的 `persona` 启动入口恢复，再在 Persona 的普通 `agy` 会话实际收发一次。

Persona v0.12.0 的内置 companion 即使带 `--native-proxy-file` 参数，也不能据此判定 Windows 已走代理：当时的 `required-proxy.js` 只在 macOS 支持该设置；文件不存在时直接跳过。2026-12-10 曾在允许直连的环境中验证 CLI 和 Persona 会话；这不构成未来版本或其他网络的保证。按用户代理约束验证当前实际连接，不默认做直连对照。

## 按需手机远程接入

手机远程接入通过同一 Tailnet 内的 Tailscale Serve 将私网 TCP 端口（默认 `18662`）转发到 WSL 中 Hub 的本机 TLS 端口（默认 `127.0.0.1:18662`），由独立脚本 `extensions/windows-start/start_persona_remote.py` 管理。

- 复用 `--config` / `PERSONA_CONFIG` 与 `wsl_distro` 约定；端口可通过参数或本机配置覆盖，默认兼容 18662 TCP 转发。
- 默认模式先检查 Hub 健康、Tailscale 守护进程与登录状态以及当前 Serve 规则：无冲突且缺失时建立并复检，已存在相同目标时幂等报告，同端口被不同目标或 Funnel 占用时报告冲突并停止，不覆盖或清空其他 Serve 配置。
- `--check` 只读取和报告，不修改 Serve 或任何服务。
- 缺依赖、未登录、Hub 不健康或权限不足时明确报错，不自动安装软件或切换账号；不使用 Funnel 或公开互联网入口；不输出配对链接、令牌、密码、AuthURL 或用户隐私信息。
- **Android 应用发现与配对**：不能仅凭包名包含 `persona` 判断。现场实测包名为 `com.chirpet.jarvis`，组件属于 `persona.android`；不同版本以实际设备为准。配对前先核对现有 Hub、连接地址与公钥指纹；若界面提示替换当前配对，先明确说明替换会覆盖现有绑定后再确认。
- **远程验收分层报告**：分别报告电脑端私网入口、手机网络端口连通、手机 App 配对与手机实际对话。一次端口连通或 CLI 成功不证明手机 App 已能实际收发；若为移动数据测试断开手机 Wi-Fi，须先记录状态并在测试后恢复，且不得把仅端口连通写成移动数据对话已通过。详细命令见 [按需手机远程接入](extensions/windows-start/README.md#按需手机远程接入tailscale-serve)。

## 同步说明

本 Skill 的同步入口是仓库的 `scripts/update-personal-skills.ps1`。只有在目标电脑运行该同步脚本后，Codex 才会建立发现目录链接。不要为上传而在当前电脑运行同步。
