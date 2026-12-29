# Persona 代理转发试验

在 Windows 上复用 Caddy 做反向代理。HTTPS 和 WSS 的请求先到 127.0.0.1:18764，再由 Caddy 转发到 127.0.0.1:18760 的固定文本探针。两端都只接受本机连接。正式 Persona Hub 继续使用原来的端口。

## 本机验证

需要 Node.js 和 Caddy。从此目录安装依赖并验证。Caddy 可以在 PATH 上，也可以通过 `PERSONA_LAB_CADDY` 指向可执行文件。相对路径以本试验目录为基准。默认使用 18760 和 18764 端口，被占用时分别设置 `PERSONA_LAB_BACKEND_PORT` 和 `PERSONA_LAB_PORT`。完成依赖安装后，也能从其他工作目录通过绝对路径运行 `node <路径>/verify.mjs`。 [Caddy v2.10.2 官方发布](https://github.com/caddyserver/caddy/releases/tag/v2.10.2)

```powershell
npm ci
npm run verify
```

验证会启动两个本机进程端点，并使用 Caddy 为试验生成的根证书验证 TLS。证书只由本次验证读取，系统信任设置不变。应看到以下结果。

- HTTPS `/health` 返回 `200 PERSONA-PROXY-OK`。
- WSS `/ws` 返回 `PERSONA-PROXY-OK`。
- 其他路径返回 `404`。
- 验证结束后停止两个监听端口。

要检查手机配对、实际 Hub 的证书或远程连接，请在隔离 Hub 上分别验证。
