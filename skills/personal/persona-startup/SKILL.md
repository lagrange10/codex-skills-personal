---
name: persona-startup
description: 个人 Persona 扩展包。用于在 Windows 上配置、启动和恢复 Persona，验证本机 HTTPS 与 WebSocket 转发，调试隔离 Hub 的 TCP 入口，或查阅文件预览排障记录。
---

# 个人 Persona 扩展包

扩展的入口见 [extensions/README.md](extensions/README.md)。在目标电脑启动 Persona 时，先检查 Persona、WSL、Link 和本机配置，再按 [Windows 启动说明](extensions/windows-start/README.md)验证。配置文件只保存在目标电脑。

首次安装默认使用安装当时官方发布的最新稳定版本，不把历史验证版本当成安装目标。先查询官方发布信息，按所选版本获取相互兼容的 Hub Compose、镜像和 Windows Link／节点；旧部署模板中的固定镜像标签及版本化下载链接只作历史参考，不能直接用于新装。依赖组件也查询各自的最新稳定版，核验官方清单或摘要后安装；用户明确指定版本时遵从指定版本。无法确认最新稳定版或版本兼容性时报告具体阻塞，不静默回退旧版。记录实际安装版本并完成健康及实际使用验收。

升级 Docker Hub 时，把镜像传输和容器就绪分开验证。拉取过慢时，可导入按官方清单校验过的镜像，再用摘要执行更新。Compose 出现 `has no healthcheck configured` 时，先查实际容器状态和 Edge、Hub 的服务版本。2026-12-11 从 `0.14.0` 升级到 `0.15.0` 时，这两项均在本机复现，修订后的脚本完成了更新。 [升级和恢复步骤](extensions/windows-start/README.md#更新-docker-hub)

验收分层进行：Hub 健康接口；Link connected 和 Node online；Edge 经本机入口与 Codex 助理实际对话；需要 Antigravity 时，在普通 `agy` 会话实际收到回复。独立 CLI 回复不能代替 Persona 会话验收。

代理边界：仅给外部 Antigravity companion 及其子进程传入 `HTTP_PROXY`、`HTTPS_PROXY`。Caddy 是浏览器访问 Hub 的本机反向代理。换账号时通过官方登录选择本机别名，再用 `--agy-action switch` 重建本启动器管理的 companion。 Windows 上只改 `ANTIGRAVITY_CLI_CONFIG_DIR` 时仍可能读到系统登录，命名配置还需 `AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1`。本机使用一个空目录实测了这一区别。 [切换步骤](extensions/windows-start/README.md#切换-antigravity-账号)

启动器的 `agy_bin` 不等于 Persona 节点的可执行文件发现路径。内置 companion 未出现时，检查节点自身的 PATH、Node.js 和日志；启动器可通过 `--add-agy-to-user-path` 幂等追加 CLI 目录，已运行节点需刷新环境后再实测发现和代理链路。详见 [Windows 启动说明](extensions/windows-start/README.md)。

如果 Persona 使用 `shared`，而用户希望它和 VS Code 的 Google Antigravity 使用同一个账号，可用 VS Code 插件启动的 `agy.exe` 执行官方 `login`，在浏览器为目标账号登录。2026-12-11 在 Windows 上实测，插件的 CLI（1.5.29）和 Persona 的 `shared` 随后读到同一个账号，Persona 的订阅额度出现新采样，VS Code 插件稍后也更新了登录记录，无需重载窗口。验收时用 `login --status` 核对 CLI，再核对 Persona 的额度页和插件的账号。插件界面短时间内可能还显示上一次的登录。命名配置仍按上面的独立账号流程切换。

更新后若普通 `agy` 会话再次报地区资格 `403`，先核对当前 `agy` 版本、直连与代理下的同一条 CLI 提示，以及 `start_persona.py` 常驻进程和带 `--runtime agy` 的外部 companion 是否仍在。不要只看启动日志中曾出现 `ready`；进程可能随后退出。外部 companion 缺失时，用已有的 `persona` 启动入口恢复，再在 Persona 的普通 `agy` 会话实际收发一次。

Persona v0.12.0 的内置 companion 即使带 `--native-proxy-file` 参数，也不能据此判定 Windows 已走代理：当前 `required-proxy.js` 只在 macOS 支持该设置；文件不存在时直接跳过。2026-12-10 在本机验证 `agy 1.5.27`：清空代理环境变量后返回地区资格 `403`，设置 HTTP(S) 代理后 CLI 返回 `PROXY-OK`；恢复外部 companion 后，Persona 普通 `agy` 会话返回 `PERSONA-AGY-OK`。这些结果只证明该账号、网络和版本的现状，未来更新须重新做直连对照。

本 Skill 的同步入口是仓库的 `scripts/update-personal-skills.ps1`。只有在目标电脑运行该同步脚本后，Codex 才会建立发现目录链接。不要为上传而在当前电脑运行同步。
