# Windows 一键启动 Persona

此目录是可同步的启动模板。已经在工作电脑运行的 `E:/Persona/local-assistant` 不会被此模板覆盖。Hub 的 Docker Compose 和 Persona Link 需要按 [家庭部署说明](../persona-home-docker/README.md)先安装、配对一次。

## 每台电脑配置一次

1. 安装 Python 3、PowerShell 7、Caddy、Node.js、herdr、Antigravity CLI，并准备好名为 `PersonaHub` 的 WSL 发行版及 `/opt/persona-hub` 中的官方 Compose。`herdr_bin` 可留空；此时 Agents 终端会话不可用。
2. 把 `persona.local.example.json` 复制成同目录的 `persona.local.json`，填写实际可执行文件路径。需要 Antigravity 走代理时，只在本机配置 `agy_proxy`，格式为 `http://host:port`；不用代理则留空。`persona.local.json` 被 Git 忽略，不上传公司代理地址。
3. 先在 PowerShell 前台运行 `python .\start_persona.py --resident`。看到 `Persona ready` 后打开 `http://127.0.0.1:18766/`，用 Edge 和本机 Codex 助理收发一次消息。再在 Persona 的普通 `agy` 会话试发消息。日志在 `.state/startup.log` 和 `.state/agy-managed.log`。
4. 验证后，可以把 `pythonw.exe` 和参数 `"<本目录>\start_persona.py" --resident` 做成名为 `persona` 的 uTools 程序入口。重复点击由脚本的常驻锁处理；首次启动时等待日志报告就绪。也可用 `python .\start_persona.py --install-autostart` 注册登录计划任务，但不要同时启用 uTools 自启动和这个任务。

启动顺序是 WSL Hub、Windows Link/Node、本机 Caddy 入口、herdr、可选的 Antigravity companion。Caddy 只把本机浏览器流量转到 Hub，和公司上网代理是两件事。`agy_proxy` 只设置在外部 Antigravity companion 及其子进程的环境中；Hub、Link、herdr、Codex 和 Windows 系统代理都不因这个配置改变。

此模板基于已验证的 Persona v0.12.0 运行结构。家中电脑仍需单独验证其软件路径、WSL、Link 配对和实际模型回复。
