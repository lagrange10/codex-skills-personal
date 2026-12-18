# Antigravity 桌面版代理启动

这个小工具单独启动 Antigravity 桌面版，不启动 Persona，也不安装或修改 Persona 插件。它与 Persona 的 companion 是两个进程，可以使用相同的代理地址。

1. 安装 Python 3.10 以上版本和 PowerShell 7，确认桌面版及 HTTP 代理已就绪。
2. 在本机创建 `config.local.json`，填写 `app_path`（Antigravity.exe 的绝对路径）和 `proxy`（`http://主机:端口`，不支持凭据）。不要提交这个文件，也不要把地址写入公开仓库。
3. 运行 `python launch.pyw --check`：工具检查代理能否通过 HTTP CONNECT 访问 Google 204，并报告桌面版是否运行；此操作不会启动应用。Windows 上也可用 `pythonw launch.pyw` 启动桌面版，通过 `--config <路径>` 指定其他本机配置。
4. 如需在 uTools 搜索，把指向 `pythonw.exe` 的快捷方式放到 Windows 开始菜单，参数填写启动脚本及可选的 `--config`。再次启动前先关闭已打开的桌面版；辅助 sidecar 不影响启动。

正常启动时，工具会检查桌面版自动下载的更新；若缓存版本较新，在所有 Antigravity 进程退出后校验安装包签名和摘要，调用官方非静默安装程序，安装成功后再以代理参数启动。更新期间可能显示安装界面。安装失败、校验失败或进程仍在运行时会停止启动并提示。`--check` 不安装更新。未下载的新版本仍由桌面版运行时自动检查和下载，下次启动时安装。

工具只向桌面版及其子进程设置代理环境变量和 Chromium 代理参数，禁用 QUIC，并在代理探测失败时停止启动。代理参数与一次探测不能证明所有请求均走代理；需在实际使用时核对代理连接、DNS 与出口。桌面版已有的全局插件或 MCP 配置不会被该工具隔离或修改。
