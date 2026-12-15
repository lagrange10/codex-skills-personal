# Persona 扩展

已有 Persona Hub 时，从 Windows 启动器开始。排查网络时，先用固定文本检查 HTTPS 和 WebSocket，再在隔离 Hub 上试验 TCP 入口。各目录可单独复制和运行。

| 目录 | 用途 |
| --- | --- |
| [home-docker](home-docker/README.md) | 家庭 Docker Hub 部署模板、架构和实测记录；新装时先核对官方最新稳定版。 |
| [windows-start](windows-start/README.md) | 区分首次部署、日常本机启动（WSL Hub、Windows Link、Caddy、herdr 与可选 Antigravity companion）、按需手机远程接入（`start_persona_remote.py`），以及检查、备份和更新 Docker Hub。 |
| [antigravity-proxy](antigravity-proxy/README.md) | 使用本机 HTTP 代理单独启动 Antigravity 桌面版，不修改 Persona 插件配置。 |
| [proxy-lab](proxy-lab/README.md) | 用 Caddy 验证本机 HTTPS、WebSocket 和 404 响应。 |
| [persona-ingress](persona-ingress/README.md) | 运行隔离试验用的 TCP 入口，将来源地址传给启用 PROXY 协议的 Hub。 |
| [notes](notes/文件预览修复范围.md) | 保存文件链接和图片预览问题的复现及验证范围。 |
