# Persona 独立入口

该程序把获准客户端的 HTTPS 和 WebSocket 流量原样转给同机的 Persona Hub。Hub 继续负责证书、配对、身份验证和交给 Codex 执行。入口根据 TCP 连接读取真实客户端地址，用 PROXY 协议交给 Hub。一次部署只需一个正式 Hub。

## 本机构建

需要 Go 1.21 或更新版本。

```powershell
go build -trimpath -o bin/persona-ingress.exe .
./bin/persona-ingress.exe -listen 127.0.0.1:18764 -upstream 127.0.0.1:28662 -allow 127.0.0.1/32
```

`-listen` 是客户端访问的入口，`-upstream` 指向本机 Hub 的 TLS 监听，`-allow` 是允许接入的客户端地址范围。代理只支持固定的本机 IPv4 回源，客户端地址不在允许范围内时立即断开。编译后的程序可从任意目录启动。

在隔离 Hub 配置中启用官方 PROXY 协议，`from` 填这条连接到达 Hub 时所看到的代理地址，`listeners` 设为 `["tls"]`。同一受控环境下，本机验证使用 `127.0.0.1/32`。保留 Office 模式的来源检查和系统入站规则。正式入口需要用获准的地址、路由和 ACL。 [Persona PROXY protocol](https://github.com/nwverse/persona/blob/v0.12.0/docs/operations/network.md#proxy-protocol)

## 验收

先用隔离 Hub 测试 HTTPS 和 WebSocket，再测试 Android。每个环境都应核对 Hub 证书。最终在拔线后从手机 Persona App 发一条固定回复请求，确认 Codex 在电脑执行，手机收到结果。手机接入的网络需要能到达入口的监听地址。

## 已验证的调试方法

隔离 Hub 的 Android 配对要从「设置 → Hub 连接 → 添加 Hub」进入。配对链接粘贴后，App 会直接进入确认页。确认页应显示测试入口和测试 Hub，后续检查原有组仍是当前选择。

Windows 的 Persona Link 和节点可以用独立 `PERSONA_HOME` 启动，便于联调同一台电脑上的 Codex。Link 先显示已连接，节点随后才上线。发送测试前用会话接口核对执行端，验收以 Android 收到准确回复为准。USB 验证通过后，再换成获准的地址做独立无线验收。
