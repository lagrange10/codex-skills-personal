# Persona 扩展

已有 Persona Hub 时，从 Windows 启动器开始。排查网络时，先用固定文本检查 HTTPS 和 WebSocket，再在隔离 Hub 上试验 TCP 入口。各目录可单独复制和运行。

| 目录 | 用途 |
| --- | --- |
| [windows-start](windows-start/README.md) | 启动或恢复 WSL Hub、Windows Link、Caddy 网页入口和 herdr。可接入 uTools 或注册 Windows 登录任务。 |
| [proxy-lab](proxy-lab/README.md) | 用 Caddy 验证本机 HTTPS、WebSocket 和 404 响应。 |
| [persona-ingress](persona-ingress/README.md) | 运行隔离试验用的 TCP 入口，将来源地址传给启用 PROXY 协议的 Hub。 |
| [notes](notes/文件预览修复范围.md) | 保存文件链接和图片预览问题的复现及验证范围。 |
