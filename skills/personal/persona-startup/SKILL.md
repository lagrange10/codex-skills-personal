---
name: persona-startup
description: 在 Windows 上配置、启动和排查 Persona Hub、Link、网页入口及可选的 Antigravity 独立代理；用于一键启动或跨电脑恢复 Persona。
---

# Persona Windows 启动

使用仓库的 [启动模板](../../../deployments/persona-windows-start/README.md)和同目录脚本。先检查目标电脑的 Persona/WSL/Link 安装、`persona.local.json` 与当前运行状态，再执行或修复启动。配置文件只保存在目标电脑，不提交代理地址或凭据。

验收分层进行：Hub 健康接口；Link connected 和 Node online；Edge 经本机入口与 Codex 助理实际对话；需要 Antigravity 时，在普通 `agy` 会话实际收到回复。独立 CLI 回复不能代替 Persona 会话验收。

代理边界：仅给 Antigravity companion 及其子进程传入 `HTTP_PROXY`、`HTTPS_PROXY`；不要因此启用 Windows 全局代理。Caddy 是浏览器访问 Hub 的本机反向代理。需要改变代理地址时先结束现有常驻脚本及 companion，再用本机配置重新启动并复测。

本 Skill 的同步入口是仓库的 `scripts/update-personal-skills.ps1`。只有在目标电脑运行该同步脚本后，Codex 才会建立发现目录链接。不要为上传而在当前电脑运行同步。
