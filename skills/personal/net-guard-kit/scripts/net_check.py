"""本机网络环境与代理 / TUN 防泄露诊断脚本（仅使用 Python 标准库）。

核心设计原则：
1. 面向变化建模：将“配置项”、“运行上下文”、“系统查询器”、“HTTP 双路径探测客户端”与
   “可插拔检查模块”分离，增删检查项或调整目标服务无需改动核心流程。
2. 以内核实测为准：通过 Find-NetRoute 询问 Windows 路由决策（兼容任意 TUN 网段拆分），
   通过纯 IPv6 出口探测实锤 IPv6 绕过泄露，通过 Google 自身 GeoIP 与 DoH 对比识别假干净节点与 DNS 污染。
3. 安全只读：不读取任何代理客户端密钥、订阅链接或节点密码，仅做本机只读诊断。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import http.client
import ipaddress
import json
import logging
import os
import re
import socket
import ssl
import subprocess
import tempfile
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import ip_purity

# 允许在 Windows 控制台正常输出 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


# ============================================================================
# 1. 数据模型与配置层（集中管理所有可变参数）
# ============================================================================

RESTRICTED_REGIONS = {"CN", "HK", "MO", "RU", "KP", "IR", "SY"}

# 中国三大运营商常见公网 IPv6 前缀，用于辅助识别直连泄露
CN_ISP_IPV6_PREFIXES: tuple[tuple[str, str], ...] = (
    ("240e::/16", "中国电信 (China Telecom)"),
    ("2408::/16", "中国联通 (China Unicom)"),
    ("2409::/16", "中国移动 (China Mobile)"),
    ("2400:da00::/32", "阿里云 / 境内云"),
    ("2402:4e00::/32", "腾讯云 / 境内云"),
)

# 已知常见 DNS 污染特征地址（仅作为辅助信号，核心判定仍结合 DoH 交叉验证）
KNOWN_POISON_IPS = {"2001::1", "0.0.0.0", "127.0.0.1"}


@dataclass(frozen=True)
class ServiceTarget:
    """单个待测核心服务定义。"""

    name: str
    url: str
    method: str = "HEAD"


@dataclass
class CheckConfig:
    """脚本全局配置项（支持命令行参数覆盖）。"""

    proxy_host: str = "127.0.0.1"
    proxy_port_override: int | None = None
    default_proxy_port: int = 7890
    http_timeout: float = 8.0
    ps_timeout: int = 10
    dns_slow_ms: float = 1500.0
    skip_ipv6_probe: bool = False
    skip_purity: bool = False
    purity_only: bool = False
    target_ip: str | None = None
    max_workers: int = 6
    console_verbose: bool = False
    log_dir: Path = field(default_factory=lambda: Path(tempfile.gettempdir()) / "net-guard-kit-logs")
    json_out: Path | None = None
    dns_domains: tuple[str, ...] = (
        "www.google.com",
        "generativelanguage.googleapis.com",
        "github.com",
        "api.openai.com",
    )
    route_probe_ipv4: tuple[str, ...] = ("8.8.8.8", "1.1.1.1")
    route_probe_ipv6: tuple[str, ...] = ("2001:4860:4860::8888", "2606:4700:4700::1111")
    service_targets: tuple[ServiceTarget, ...] = (
        ServiceTarget("Google 204", "https://www.google.com/generate_204"),
        ServiceTarget("Gemini Web", "https://gemini.google.com"),
        ServiceTarget("Google AI API", "https://generativelanguage.googleapis.com"),
        ServiceTarget("GitHub", "https://github.com/robots.txt"),
        ServiceTarget("OpenAI API", "https://api.openai.com/v1/models"),
        ServiceTarget("Claude Web", "https://claude.ai/robots.txt"),
    )


@dataclass
class Recommendation:
    """带主题键的可执行建议，避免多个模块输出重复含义的建议。"""

    topic: str
    message: str
    priority: int = 1  # 数值越大越优先（实锤建议覆盖预警建议）


@dataclass
class CheckResult:
    """单项检查结果汇总结构。"""

    category: str
    status: str  # PASS | WARN | FAIL
    summary: str
    details: dict[str, Any] = field(default_factory=dict)
    recommendations: list[Recommendation] = field(default_factory=list)


@dataclass
class CheckContext:
    """在检查流水线各模块之间传递的共享上下文。"""

    config: CheckConfig
    logger: logging.Logger
    http: "HttpProbeClient"
    detected_proxy_port: int = 7890
    proxy_port_reachable: bool = False
    tun_up: bool = False
    tun_interfaces: list[dict[str, Any]] = field(default_factory=list)
    egress_ipv4: str = ""
    egress_ipv6: str = ""
    egress_countries: dict[str, str] = field(default_factory=dict)

    @property
    def proxy_url(self) -> str | None:
        if not self.proxy_port_reachable:
            return None
        return f"http://{self.config.proxy_host}:{self.detected_proxy_port}"


# ============================================================================
# 2. 基础设施层（日志、脱敏、PowerShell 安全查询、HTTP 双路径探测客户端）
# ============================================================================


def setup_logger(log_dir: Path, console_verbose: bool = False) -> tuple[logging.Logger, Path]:
    """初始化控制台与文件双通道日志记录器。

    文件日志始终记录完整 DEBUG 信息以便排障；控制台默认记录 INFO（加 -v 可显示 DEBUG）。
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = log_dir / f"network_check_{ts}.log"

    logger = logging.getLogger("netcheck")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()

    fmt = logging.Formatter(
        fmt="%(asctime)s.%(msecs)03d [%(levelname)-5s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    sh = logging.StreamHandler(sys.stdout)
    sh.setLevel(logging.DEBUG if console_verbose else logging.INFO)
    sh.setFormatter(fmt)

    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)

    logger.addHandler(sh)
    logger.addHandler(fh)
    return logger, log_path


def mask_proxy_url(raw: str) -> str:
    """对可能包含用户名/密码的代理 URL 做脱敏处理。"""
    if "@" not in raw:
        return raw
    try:
        parsed = urllib.parse.urlsplit(raw if "://" in raw else f"http://{raw}")
        if parsed.username or parsed.password:
            host_port = parsed.hostname or ""
            if parsed.port:
                host_port = f"{host_port}:{parsed.port}"
            scheme = f"{parsed.scheme}://" if "://" in raw else ""
            return f"{scheme}***:***@{host_port}"
    except Exception:
        return "<masked>"
    return raw


def run_ps_json(
    logger: logging.Logger,
    script: str,
    timeout: int = 10,
    expect_list: bool = False,
) -> tuple[bool, Any, str]:
    """执行只读 PowerShell 查询并安全解析 JSON，永不因异常导致主程序崩溃。"""
    compact_cmd = " | ".join(line.strip() for line in script.strip().splitlines() if line.strip())
    logger.debug("执行 PowerShell 查询: %s", compact_cmd)
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        msg = f"PowerShell 查询超时 (>{timeout}s)"
        logger.warning("  %s", msg)
        return False, ([] if expect_list else {}), msg
    except OSError as exc:
        msg = f"无法启动 PowerShell: {exc}"
        logger.warning("  %s", msg)
        return False, ([] if expect_list else {}), msg

    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()
    if proc.returncode != 0 and stderr:
        logger.debug("PowerShell stderr (rc=%d): %s", proc.returncode, stderr)

    if not stdout:
        return (proc.returncode == 0), ([] if expect_list else {}), stderr

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        logger.debug("PowerShell JSON 解析失败: %s | 原始输出: %s", exc, stdout[:200])
        return False, ([] if expect_list else {}), f"JSONDecodeError: {exc}"

    if expect_list and isinstance(data, dict):
        data = [data]
    return True, data, stderr


def check_tcp_port(host: str, port: int, timeout: float = 2.0) -> tuple[bool, float, str]:
    """测试本地或远端 TCP 端口连通性并返回耗时 (ms)。"""
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, (time.perf_counter() - t0) * 1000, "OK"
    except OSError as exc:
        return False, (time.perf_counter() - t0) * 1000, str(exc)


def identify_cn_ipv6(ip_str: str) -> str | None:
    """判断给定 IPv6 是否属于中国大陆常见运营商/云厂商前缀。"""
    try:
        addr = ipaddress.ip_address(ip_str)
        if addr.version != 6:
            return None
        for cidr, label in CN_ISP_IPV6_PREFIXES:
            if addr in ipaddress.ip_network(cidr):
                return label
    except ValueError:
        return None
    return None


@dataclass
class HttpResponse:
    """统一 HTTP 探测响应结构。"""

    ok: bool
    status: int | None
    elapsed_ms: float
    body: str = ""
    final_url: str = ""
    error: str = ""


class HttpProbeClient:
    """统一的 HTTP/HTTPS 探测客户端，封装“默认系统栈(TUN)”与“显式代理”双路径差异。"""

    def __init__(self, default_timeout: float = 8.0) -> None:
        self.default_timeout = default_timeout

    def request(
        self,
        url: str,
        *,
        proxy_url: str | None = None,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        max_bytes: int = 262144,
    ) -> HttpResponse:
        """发起单次 HTTP/HTTPS 请求并记录精确耗时与错误分类。

        proxy_url=None 时传入空 ProxyHandler({})，明确禁用环境变量代理，
        以确保真实测试操作系统默认网络栈（即 TUN 接管效果）。
        """
        t0 = time.perf_counter()
        use_timeout = timeout if timeout is not None else self.default_timeout
        proxy_map = {"http": proxy_url, "https": proxy_url} if proxy_url else {}
        opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxy_map))

        req_headers = {"User-Agent": "curl/8.0"}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(url, method=method, headers=req_headers)

        try:
            with opener.open(req, timeout=use_timeout) as resp:
                raw = resp.read(max_bytes) if method != "HEAD" else b""
                elapsed = (time.perf_counter() - t0) * 1000
                return HttpResponse(
                    ok=True,
                    status=resp.status,
                    elapsed_ms=elapsed,
                    body=raw.decode("utf-8", errors="replace"),
                    final_url=resp.geturl(),
                )
        except urllib.error.HTTPError as exc:
            # 4xx/5xx 说明网络层与 TLS 握手已成功抵达目标服务端
            elapsed = (time.perf_counter() - t0) * 1000
            return HttpResponse(
                ok=False,
                status=exc.code,
                elapsed_ms=elapsed,
                final_url=getattr(exc, "url", url),
                error=f"HTTP {exc.code}",
            )
        except (urllib.error.URLError, http.client.HTTPException, ssl.SSLError, TimeoutError, OSError) as exc:
            elapsed = (time.perf_counter() - t0) * 1000
            return HttpResponse(
                ok=False,
                status=None,
                elapsed_ms=elapsed,
                error=f"{type(exc).__name__}: {exc}",
            )


# ============================================================================
# 3. 检查模块层（每个模块职责单一，接收 CheckContext 返回 CheckResult）
# ============================================================================


def check_proxy_and_sysproxy(ctx: CheckContext) -> CheckResult:
    """模块 1：检查代理进程、Windows 系统代理、环境变量及本地代理监听端口。"""
    log = ctx.logger
    log.info("=" * 72)
    log.info("[模块 1/6] 检查代理进程、系统代理与本地监听端口")

    ps_proc = (
        "Get-Process | Where-Object { $_.ProcessName -match "
        "'clash|mihomo|verge|v2ray|nekoray|sing-box|flclash' } | "
        "Select-Object ProcessName,Id | ConvertTo-Json -Compress"
    )
    _, procs, _ = run_ps_json(log, ps_proc, timeout=ctx.config.ps_timeout, expect_list=True)
    log.info("发现代理相关进程: %d 个", len(procs))
    for p in procs:
        log.debug("  进程: %-24s (PID=%s)", p.get("ProcessName"), p.get("Id"))

    ps_reg = (
        "Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings' "
        "| Select-Object ProxyEnable,ProxyServer,ProxyOverride | ConvertTo-Json -Compress"
    )
    _, reg_info, _ = run_ps_json(log, ps_reg, timeout=ctx.config.ps_timeout, expect_list=False)
    proxy_enable = bool(reg_info.get("ProxyEnable"))
    proxy_server = str(reg_info.get("ProxyServer") or "")
    log.info(
        "Windows 系统代理: Enable=%s, Server=%s",
        proxy_enable,
        mask_proxy_url(proxy_server) if proxy_server else "<空>",
    )
    if reg_info.get("ProxyOverride"):
        log.debug("  系统代理绕过列表 (ProxyOverride): %s", reg_info.get("ProxyOverride"))

    env_targets = {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
    env_found = {
        k: mask_proxy_url(v)
        for k, v in os.environ.items()
        if k.upper() in env_targets and v
    }
    active_env_proxies = {k: v for k, v in env_found.items() if k.upper() != "NO_PROXY"}
    log.info("当前终端代理环境变量: %s", env_found if env_found else "<未设置>")

    # 推导待测代理端口（优先命令行指定 -> 系统代理配置 -> 默认端口）
    test_port = ctx.config.default_proxy_port
    if ctx.config.proxy_port_override is not None:
        test_port = ctx.config.proxy_port_override
    elif ":" in proxy_server and "=" not in proxy_server:
        try:
            test_port = int(proxy_server.rsplit(":", 1)[-1])
        except ValueError:
            pass

    port_ok, port_ms, port_err = check_tcp_port(ctx.config.proxy_host, test_port)
    ctx.detected_proxy_port = test_port
    ctx.proxy_port_reachable = port_ok
    log.info(
        "本地代理端口 %s:%d 连通性: %s (%.1f ms, %s)",
        ctx.config.proxy_host,
        test_port,
        "通" if port_ok else "不通",
        port_ms,
        port_err,
    )

    recs: list[Recommendation] = []
    if not procs:
        recs.append(Recommendation("proxy_proc", "未检测到常见代理核心进程，请确认 Clash / Mihomo / v2ray 等代理客户端已启动。", 2))
    if not port_ok:
        recs.append(Recommendation("proxy_port", f"本地代理端口 {ctx.config.proxy_host}:{test_port} 不可达，请核对代理软件的混合端口设置或通过 --proxy-port 指定正确端口。", 2))

    status = "PASS" if (procs and port_ok) else ("WARN" if (procs or port_ok) else "FAIL")
    summary = (
        f"代理进程 {len(procs)} 个，系统代理={'开启' if proxy_enable else '关闭'}，"
        f"{ctx.config.proxy_host}:{test_port} {'可达' if port_ok else '不可达'}"
    )
    return CheckResult(
        category="代理进程与系统代理",
        status=status,
        summary=summary,
        details={
            "process_count": len(procs),
            "proxy_enable": proxy_enable,
            "proxy_server": mask_proxy_url(proxy_server),
            "active_env_proxies": active_env_proxies,
            "proxy_port": test_port,
            "port_reachable": port_ok,
            "port_ms": round(port_ms, 1),
        },
        recommendations=recs,
    )


def check_tun_and_routing(ctx: CheckContext) -> CheckResult:
    """模块 2：检查 TUN 虚拟网卡，并用 Find-NetRoute 实测内核对公网 IPv4/IPv6 的真实路由决策。"""
    log = ctx.logger
    log.info("=" * 72)
    log.info("[模块 2/6] 检查 TUN 虚拟网卡与内核真实路由决策")

    ps_nic = (
        "Get-NetAdapter | Select-Object Name,InterfaceDescription,Status,ifIndex,LinkSpeed "
        "| ConvertTo-Json -Compress"
    )
    _, nics, _ = run_ps_json(log, ps_nic, timeout=ctx.config.ps_timeout, expect_list=True)

    tun_nics: list[dict[str, Any]] = []
    for n in nics:
        desc = f"{n.get('Name', '')} {n.get('InterfaceDescription', '')}".lower()
        log.debug(
            "  网卡 [ifIndex=%s] %-26s | %-42s | Status=%s",
            n.get("ifIndex"),
            n.get("Name"),
            n.get("InterfaceDescription"),
            n.get("Status"),
        )
        if any(k in desc for k in ("clash", "mihomo", "wintun", "sing-tun", "tun")):
            tun_nics.append(n)

    up_tuns = [n for n in tun_nics if str(n.get("Status", "")).lower() == "up"]
    tun_indexes = {n.get("ifIndex") for n in up_tuns}
    ctx.tun_up = len(up_tuns) > 0
    ctx.tun_interfaces = up_tuns
    log.info(
        "检测到 TUN 类虚拟网卡: %d 个 (Up 状态: %d 个%s)",
        len(tun_nics),
        len(up_tuns),
        f", 名称={[n.get('Name') for n in up_tuns]}" if up_tuns else "",
    )

    # 单次 PowerShell 批量调用 Find-NetRoute，询问 Windows 内核实际走哪张网卡（兼容任意 TUN 网段拆分）
    all_probe_ips = list(ctx.config.route_probe_ipv4) + list(ctx.config.route_probe_ipv6)
    ip_list_ps = ",".join(f"'{ip}'" for ip in all_probe_ips)
    ps_find_batch = (
        f"@({ip_list_ps}) | ForEach-Object {{ "
        "$ip = $_; "
        "$r = Find-NetRoute -RemoteIPAddress $ip -ErrorAction SilentlyContinue | Select-Object -Last 1; "
        "if ($r) { [PSCustomObject]@{ "
        "probe_ip=$ip; AddressFamily=$r.AddressFamily; DestinationPrefix=$r.DestinationPrefix; "
        "InterfaceAlias=$r.InterfaceAlias; InterfaceIndex=$r.InterfaceIndex; "
        "NextHop=$r.NextHop; RouteMetric=$r.RouteMetric } } "
        "} | ConvertTo-Json -Compress"
    )
    _, raw_decisions, _ = run_ps_json(log, ps_find_batch, timeout=ctx.config.ps_timeout, expect_list=True)

    v4_decisions: list[dict[str, Any]] = []
    v6_decisions: list[dict[str, Any]] = []
    for row in raw_decisions:
        if not isinstance(row, dict) or not row.get("InterfaceAlias"):
            continue
        row["via_tun"] = row.get("InterfaceIndex") in tun_indexes
        if ":" in str(row.get("probe_ip", "")):
            v6_decisions.append(row)
        else:
            v4_decisions.append(row)

    for r in v4_decisions:
        log.info(
            "  内核路由决策 [IPv4 -> %-15s]: 命中前缀 %-15s -> 网卡=%s (ifIndex=%s, 走TUN=%s)",
            r["probe_ip"],
            r.get("DestinationPrefix"),
            r.get("InterfaceAlias"),
            r.get("InterfaceIndex"),
            r["via_tun"],
        )

    if v6_decisions:
        for r in v6_decisions:
            level = log.info if r["via_tun"] else log.warning
            level(
                "  内核路由决策 [IPv6 -> %-20s]: 命中前缀 %-15s -> 网卡=%s (ifIndex=%s, 走TUN=%s)",
                r["probe_ip"],
                r.get("DestinationPrefix"),
                r.get("InterfaceAlias"),
                r.get("InterfaceIndex"),
                r["via_tun"],
            )
    else:
        log.info("  内核路由决策 [IPv6]: 无活跃公网 IPv6 路由（无 IPv6 绕过风险）")

    # 补充调试日志：查看指向 TUN 网卡的路由数量
    if tun_indexes:
        idx_csv = ",".join(str(i) for i in sorted(tun_indexes))
        ps_tun_routes = (
            f"Get-NetRoute -InterfaceIndex {idx_csv} -ErrorAction SilentlyContinue "
            "| Select-Object AddressFamily,DestinationPrefix,NextHop,RouteMetric | ConvertTo-Json -Compress"
        )
        _, tun_routes, _ = run_ps_json(log, ps_tun_routes, timeout=ctx.config.ps_timeout, expect_list=True)
        log.debug("  指向 TUN 网卡的路由共 %d 条: %s", len(tun_routes), [r.get("DestinationPrefix") for r in tun_routes])

    ipv4_all_tun = bool(v4_decisions) and all(r["via_tun"] for r in v4_decisions)
    ipv6_bypass_tun = any(not r["via_tun"] for r in v6_decisions)

    recs: list[Recommendation] = []
    if not up_tuns:
        status = "FAIL"
        summary = "未检测到处于 Up 状态的 TUN 虚拟网卡"
        recs.append(Recommendation("tun_missing", "如需全局接管不走系统代理的桌面软件，请在代理客户端中开启 TUN 模式。", 2))
    elif not ipv4_all_tun:
        status = "WARN"
        actual_if = v4_decisions[0].get("InterfaceAlias") if v4_decisions else "未知"
        summary = f"TUN 网卡已启用，但公网 IPv4 路由未全部指向 TUN (当前优先: {actual_if})"
        recs.append(Recommendation("tun_route", "检查代理客户端 TUN 模式的「自动路由 (auto-route)」开关是否开启。", 2))
    elif ipv6_bypass_tun:
        status = "WARN"
        v6_if = next(r.get("InterfaceAlias") for r in v6_decisions if not r["via_tun"])
        summary = f"IPv4 已由 TUN({up_tuns[0].get('Name')}) 完整接管，但公网 IPv6 路由仍直出物理网卡({v6_if})"
        recs.append(
            Recommendation(
                "ipv6_leak",
                "建议在 Clash 中关闭 IPv6 或配置 TUN 接管 IPv6（也可在 Windows 以太网属性中取消勾选 IPv6），避免程序走 IPv6 绕过代理。",
                1,
            )
        )
    else:
        status = "PASS"
        summary = f"TUN 网卡({up_tuns[0].get('Name')}) 已完整接管公网 IPv4 路由，且无 IPv6 绕过风险"

    return CheckResult(
        category="TUN 网卡与路由",
        status=status,
        summary=summary,
        details={
            "tun_up": ctx.tun_up,
            "tun_names": [n.get("Name") for n in up_tuns],
            "ipv4_all_tun": ipv4_all_tun,
            "ipv6_bypass_tun": ipv6_bypass_tun,
            "ipv4_decisions": v4_decisions,
            "ipv6_decisions": v6_decisions,
        },
        recommendations=recs,
    )


def _query_doh_a_records(ctx: CheckContext, domain: str) -> list[str]:
    """通过显式代理向 Cloudflare DoH 查询权威 A 记录，用于客观交叉验证本机 DNS 是否被污染。"""
    if not ctx.proxy_url:
        return []
    url = f"https://cloudflare-dns.com/dns-query?name={urllib.parse.quote(domain)}&type=A"
    resp = ctx.http.request(
        url,
        proxy_url=ctx.proxy_url,
        headers={"Accept": "application/dns-json"},
        timeout=min(ctx.config.http_timeout, 6.0),
    )
    if not resp.ok or not resp.body:
        return []
    try:
        data = json.loads(resp.body)
        return sorted(
            ans["data"]
            for ans in data.get("Answer", [])
            if ans.get("type") == 1 and ans.get("data")
        )
    except Exception:
        return []


def probe_udp_dns(server_ip: str, port: int = 53, timeout: float = 2.0) -> tuple[bool, float, str]:
    """向指定 DNS 服务器发送最简 UDP A 查询（www.google.com），检测其是否存活响应。"""
    pkt = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x03www\x06google\x03com\x00\x00\x01\x00\x01"
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    t0 = time.perf_counter()
    try:
        sock.sendto(pkt, (server_ip, port))
        resp, _ = sock.recvfrom(512)
        elapsed = (time.perf_counter() - t0) * 1000
        tail_ip = ".".join(str(b) for b in resp[-4:]) if len(resp) >= 4 else ""
        return True, elapsed, tail_ip
    except OSError as exc:
        return False, (time.perf_counter() - t0) * 1000, str(exc)
    finally:
        sock.close()


def check_dns_health(ctx: CheckContext) -> CheckResult:
    """模块 3：检查 IPv4/IPv6 网卡 DNS 配置、TUN DNS 探活，以及核心域名的耗时、Fake-IP 与客观污染比对。"""
    log = ctx.logger
    log.info("=" * 72)
    log.info("[模块 3/6] 检查 DNS 配置 (IPv4/IPv6)、TUN DNS 探活与核心域名解析健康度")

    ps_dns = (
        "Get-DnsClientServerAddress | Where-Object { $_.ServerAddresses.Count -gt 0 } | "
        "Select-Object InterfaceAlias,AddressFamily,ServerAddresses | ConvertTo-Json -Compress"
    )
    _, dns_rows, _ = run_ps_json(log, ps_dns, timeout=ctx.config.ps_timeout, expect_list=True)

    tun_names = {str(n.get("Name", "")) for n in ctx.tun_interfaces}
    isp_dns_interfaces: list[str] = []
    tun_dns_servers: list[str] = []
    for row in dns_rows:
        alias = str(row.get("InterfaceAlias") or "")
        fam = "IPv6" if str(row.get("AddressFamily")) in ("23", "IPv6") else "IPv4"
        servers = [str(s) for s in (row.get("ServerAddresses") or [])]
        # 过滤 Windows 系统保留的站点本地占位 IPv6 DNS (fec0:0:0:ffff::*)
        real_servers = [s for s in servers if not s.lower().startswith("fec0:0:0:ffff::")]
        if not real_servers:
            continue
        log.debug("  网卡 DNS [%-5s | %-20s]: %s", fam, alias, ", ".join(real_servers))
        if alias in tun_names and fam == "IPv4":
            tun_dns_servers.extend(real_servers)
        elif alias not in tun_names and not alias.lower().startswith(("vmware", "vethernet", "loopback")):
            isp_dns_interfaces.append(f"{alias}({fam}: {', '.join(real_servers[:2])})")

    if isp_dns_interfaces:
        log.info("  检测到非 TUN 物理网卡配置了外部 DNS: %s", "; ".join(isp_dns_interfaces))

    # 探活 TUN 虚拟网卡 DNS（例如 198.18.0.2:53），直接定位 11 秒卡顿与回退污染根因
    tun_dns_probe: dict[str, Any] = {}
    tun_dns_dead = False
    for srv in dict.fromkeys(tun_dns_servers):
        ok, ms, info = probe_udp_dns(srv, 53, timeout=2.0)
        tun_dns_probe[srv] = {"ok": ok, "ms": round(ms, 1), "info": info}
        if ok:
            log.info("  TUN DNS 探活 (%s:53): 正常响应 (%.1f ms, 返回=%s)", srv, ms, info or "OK")
        else:
            tun_dns_dead = True
            log.warning("  TUN DNS 探活 (%s:53): 无响应/超时 (%.1f ms, %s) —— 将导致系统等待超时并回退到运营商 DNS！", srv, ms, info)

    fakeip_net = ipaddress.ip_network("198.18.0.0/15")

    def resolve_one(dom: str) -> dict[str, Any]:
        t0 = time.perf_counter()
        v4s: list[str] = []
        v6s: list[str] = []
        err = ""
        try:
            infos = socket.getaddrinfo(dom, 443, type=socket.SOCK_STREAM)
            v4s = sorted({x[4][0] for x in infos if x[0] == socket.AF_INET})
            v6s = sorted({x[4][0] for x in infos if x[0] == socket.AF_INET6})
        except socket.gaierror as exc:
            err = str(exc)
        elapsed = (time.perf_counter() - t0) * 1000

        is_fake = any(ipaddress.ip_address(ip) in fakeip_net for ip in v4s)
        doh_v4: list[str] = []
        suspected_poison = False
        poison_reason = ""

        if any(ip in KNOWN_POISON_IPS for ip in v4s + v6s):
            suspected_poison = True
            poison_reason = "命中已知异常/污染地址"

        # 若未命中 Fake-IP 且代理可达，用代理 DoH 做交叉核对：
        # /8 均不重合则高置信判定为 DNS 污染；仅 /16 不同常见于跨区 CDN 节点差异，不误报污染
        if not is_fake and v4s and ctx.proxy_url:
            doh_v4 = _query_doh_a_records(ctx, dom)
            if doh_v4:
                local_p8 = {ip.split(".")[0] for ip in v4s}
                doh_p8 = {ip.split(".")[0] for ip in doh_v4}
                if local_p8.isdisjoint(doh_p8):
                    suspected_poison = True
                    poison_reason = f"本机 IPv4 ({v4s[0]}) 与代理 DoH 权威记录 ({doh_v4[0]}) 归属段完全不符"
                else:
                    local_p16 = {".".join(ip.split(".")[:2]) for ip in v4s}
                    doh_p16 = {".".join(ip.split(".")[:2]) for ip in doh_v4}
                    if local_p16.isdisjoint(doh_p16):
                        poison_reason = f"同 /8 大段但不同子网 (本机={v4s[0]}, DoH={doh_v4[0]})，属正常跨区 CDN 节点差异"

        return {
            "domain": dom,
            "elapsed_ms": round(elapsed, 1),
            "v4": v4s,
            "v6": v6s,
            "is_fakeip": is_fake,
            "doh_v4": doh_v4,
            "suspected_poison": suspected_poison,
            "poison_reason": poison_reason,
            "error": err,
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(ctx.config.max_workers, len(ctx.config.dns_domains))) as ex:
        dns_results = list(ex.map(resolve_one, ctx.config.dns_domains))

    fakeip_hits = 0
    aaaa_hits = 0
    slow_domains: list[str] = []
    poison_domains: list[str] = []
    failed_domains: list[str] = []

    for r in dns_results:
        if r["error"]:
            failed_domains.append(r["domain"])
            log.warning("  解析 %-35s 失败 (%.1f ms): %s", r["domain"], r["elapsed_ms"], r["error"])
            continue
        if r["is_fakeip"]:
            fakeip_hits += 1
        if r["v6"]:
            aaaa_hits += 1
        if r["elapsed_ms"] >= ctx.config.dns_slow_ms:
            slow_domains.append(f"{r['domain']}({r['elapsed_ms']:.0f}ms)")
        if r["suspected_poison"]:
            poison_domains.append(r["domain"])

        flags = []
        if r["is_fakeip"]:
            flags.append("Fake-IP")
        if r["elapsed_ms"] >= ctx.config.dns_slow_ms:
            flags.append("慢查询")
        if r["suspected_poison"]:
            flags.append("疑似污染")
        flag_str = f" [{' | '.join(flags)}]" if flags else ""

        level = log.warning if (r["suspected_poison"] or r["elapsed_ms"] >= ctx.config.dns_slow_ms) else log.info
        level(
            "  解析 %-35s (%7.1f ms) -> IPv4=%s | IPv6=%s%s",
            r["domain"],
            r["elapsed_ms"],
            r["v4"] or "无",
            r["v6"] or "无",
            flag_str,
        )
        if r["poison_reason"]:
            log.debug("    交叉校验依据: %s", r["poison_reason"])

    recs: list[Recommendation] = []
    issues: list[str] = []
    if tun_dns_dead:
        issues.append("TUN 网卡 DNS (53 端口) 无响应")
        recs.append(
            Recommendation(
                "dns_poison",
                "Clash TUN 网卡 DNS (如 198.18.0.2:53) 无响应，请在配置文件中启用 dns.enable=true、enhanced-mode=fake-ip 与 tun.dns-hijack=['198.18.0.2:53','any:53'] 并重载配置。",
                3,
            )
        )
    if failed_domains:
        issues.append(f"{len(failed_domains)} 个域名解析失败")
    if poison_domains:
        issues.append(f"检测到疑似 DNS 污染 ({', '.join(poison_domains)})")
        if not tun_dns_dead:
            recs.append(
                Recommendation(
                    "dns_poison",
                    "当前本机 DNS 查询泄露至运营商并拿到污染 IP，建议在 Clash 中开启 Fake-IP 模式（enhanced-mode: fake-ip）并开启 dns-hijack。",
                    2,
                )
            )
    if slow_domains:
        issues.append(f"存在慢查询 ({', '.join(slow_domains)})")
        if not poison_domains and not tun_dns_dead:
            recs.append(Recommendation("dns_slow", "部分海外域名 DNS 查询耗时过长，建议启用 Fake-IP 或检查物理网卡 DNS 优先级。", 1))

    if failed_domains and len(failed_domains) == len(ctx.config.dns_domains):
        status = "FAIL"
    elif issues:
        status = "WARN"
    else:
        status = "PASS"

    summary = (
        "; ".join(issues)
        if issues
        else f"测试 {len(ctx.config.dns_domains)} 个域名均正常，Fake-IP 命中 {fakeip_hits} 个，IPv6 解析 {aaaa_hits} 个"
    )
    return CheckResult(
        category="DNS 解析与污染检测",
        status=status,
        summary=summary,
        details={
            "tun_dns_probe": tun_dns_probe,
            "fakeip_hits": fakeip_hits,
            "aaaa_hits": aaaa_hits,
            "slow_domains": slow_domains,
            "poison_domains": poison_domains,
            "failed_domains": failed_domains,
            "records": dns_results,
        },
        recommendations=recs,
    )


def _query_ipinfo(ctx: CheckContext, proxy_url: str | None) -> dict[str, Any]:
    """依次尝试多个出口 IP 归属地 JSON 接口。"""
    endpoints = (
        "https://ipinfo.io/json",
        "http://ip-api.com/json/?fields=status,country,countryCode,regionName,city,isp,org,as,query",
    )
    for ep in endpoints:
        resp = ctx.http.request(ep, proxy_url=proxy_url)
        if resp.ok and resp.body:
            try:
                data = json.loads(resp.body)
                if isinstance(data, dict) and (data.get("ip") or data.get("query")):
                    return {
                        "ok": True,
                        "source": urllib.parse.urlsplit(ep).netloc,
                        "ms": round(resp.elapsed_ms, 1),
                        "ip": str(data.get("ip") or data.get("query")),
                        "country": str(data.get("country") or data.get("countryCode") or "未知").upper(),
                        "city": str(data.get("city") or ""),
                        "org": str(data.get("org") or data.get("isp") or ""),
                    }
            except json.JSONDecodeError:
                pass
        ctx.logger.debug("  出口查询失败 [%s]: %s (%.1f ms)", ep, resp.error, resp.elapsed_ms)
    return {"ok": False}


def _query_cloudflare_trace(ctx: CheckContext, proxy_url: str | None) -> dict[str, Any]:
    """查询 Cloudflare 边缘看到的真实出口 IP 与地区码。"""
    resp = ctx.http.request("https://www.cloudflare.com/cdn-cgi/trace", proxy_url=proxy_url)
    if not resp.ok or not resp.body:
        return {"ok": False, "error": resp.error}
    kv = dict(line.split("=", 1) for line in resp.body.splitlines() if "=" in line)
    return {
        "ok": True,
        "ms": round(resp.elapsed_ms, 1),
        "ip": kv.get("ip", "未知"),
        "country": kv.get("loc", "未知").upper(),
        "colo": kv.get("colo", ""),
    }


def _query_google_geo(ctx: CheckContext, proxy_url: str | None) -> dict[str, Any]:
    """通过 YouTube 首页提取 Google GeoIP 判定国家码（防“第三方显示日本但 Google 判香港”的暗坑）。"""
    resp = ctx.http.request(
        "https://www.youtube.com/",
        proxy_url=proxy_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        },
        max_bytes=200000,
    )
    if not resp.ok or not resp.body:
        return {"ok": False, "error": resp.error}
    gls = sorted(set(re.findall(r'"(?:INNERTUBE_CONTEXT_GL|gl)":"([A-Z]{2})"', resp.body)))
    return {
        "ok": bool(gls),
        "ms": round(resp.elapsed_ms, 1),
        "google_gl": gls[0] if gls else "未知",
        "all_gls": gls,
    }


def _probe_direct_ipv6_egress(ctx: CheckContext) -> dict[str, Any]:
    """实测默认系统栈访问纯 IPv6 出口接口，检测是否绕过 TUN 暴露本机真实国内 IPv6。"""
    endpoints = (
        "https://api6.ipify.org?format=json",
        "https://v6.ident.me/json",
    )
    for ep in endpoints:
        resp = ctx.http.request(ep, proxy_url=None, timeout=min(ctx.config.http_timeout, 5.0))
        if resp.ok and resp.body:
            try:
                data = json.loads(resp.body)
                ip = str(data.get("ip") or data.get("address") or "")
                if ip and ":" in ip:
                    cn_isp = identify_cn_ipv6(ip)
                    return {
                        "ok": True,
                        "source": urllib.parse.urlsplit(ep).netloc,
                        "ms": round(resp.elapsed_ms, 1),
                        "ip": ip,
                        "cn_isp": cn_isp,
                    }
            except json.JSONDecodeError:
                pass
        ctx.logger.debug("  纯 IPv6 出口探测 [%s]: %s (%.1f ms)", ep, resp.error, resp.elapsed_ms)
    return {"ok": False}


def check_egress_and_geo(ctx: CheckContext) -> CheckResult:
    """模块 4：三路径出口 IP（默认栈 / 显式代理 / 纯 IPv6）+ Cloudflare & Google 自身地区交叉验证。"""
    log = ctx.logger
    log.info("=" * 72)
    log.info("[模块 4/6] 对比三路径出口 IP 与多源地区判定（含 Google GeoIP 与 IPv6 泄露实测）")

    # 并发执行多源出口查询，减少总等待时间
    with concurrent.futures.ThreadPoolExecutor(max_workers=ctx.config.max_workers) as ex:
        f_def_ip = ex.submit(_query_ipinfo, ctx, None)
        f_def_cf = ex.submit(_query_cloudflare_trace, ctx, None)
        f_def_gg = ex.submit(_query_google_geo, ctx, None)
        f_prx_ip = ex.submit(_query_ipinfo, ctx, ctx.proxy_url) if ctx.proxy_url else None
        f_prx_cf = ex.submit(_query_cloudflare_trace, ctx, ctx.proxy_url) if ctx.proxy_url else None
        f_prx_gg = ex.submit(_query_google_geo, ctx, ctx.proxy_url) if ctx.proxy_url else None
        f_v6_leak = None if ctx.config.skip_ipv6_probe else ex.submit(_probe_direct_ipv6_egress, ctx)

        def_ip = f_def_ip.result()
        def_cf = f_def_cf.result()
        def_gg = f_def_gg.result()
        prx_ip = f_prx_ip.result() if f_prx_ip else {"ok": False}
        prx_cf = f_prx_cf.result() if f_prx_cf else {"ok": False}
        prx_gg = f_prx_gg.result() if f_prx_gg else {"ok": False}
        v6_res = f_v6_leak.result() if f_v6_leak else {"ok": False, "skipped": True}

    def log_path(label: str, ipinfo: dict[str, Any], cf: dict[str, Any], gg: dict[str, Any]) -> None:
        if ipinfo.get("ok"):
            log.info(
                "  [%s] ipinfo(%s, %.1f ms) -> IP=%s | 地区=%s %s | ASN/ISP=%s",
                label,
                ipinfo["source"],
                ipinfo["ms"],
                ipinfo["ip"],
                ipinfo["country"],
                ipinfo["city"],
                ipinfo["org"],
            )
        else:
            log.warning("  [%s] ipinfo 出口查询失败", label)

        if cf.get("ok"):
            log.info(
                "  [%s] Cloudflare (%.1f ms) -> IP=%s | 地区=%s (节点=%s)",
                label,
                cf["ms"],
                cf["ip"],
                cf["country"],
                cf["colo"],
            )
        if gg.get("ok"):
            log.info(
                "  [%s] Google GeoIP 判定 (%.1f ms) -> 地区=%s",
                label,
                gg["ms"],
                gg["google_gl"],
            )

    log_path("默认系统栈/TUN", def_ip, def_cf, def_gg)
    if ctx.proxy_url:
        log_path(f"显式代理 {ctx.config.proxy_host}:{ctx.detected_proxy_port}", prx_ip, prx_cf, prx_gg)

    # 分析纯 IPv6 实测结果
    ipv6_leaked_cn = False
    ipv6_bypass_confirmed = False
    if ctx.config.skip_ipv6_probe:
        log.info("  [纯 IPv6 实测] 已按参数跳过")
    elif v6_res.get("ok"):
        v6_ip = v6_res["ip"]
        cn_isp = v6_res.get("cn_isp")
        prx_cf_ip = prx_cf.get("ip", "")
        if cn_isp:
            ipv6_leaked_cn = True
            ipv6_bypass_confirmed = True
            log.warning(
                "  [纯 IPv6 实测] 实锤泄露! 默认栈经 %s 返回境内公网 IPv6=%s [%s] (%.1f ms)",
                v6_res["source"],
                v6_ip,
                cn_isp,
                v6_res["ms"],
            )
        elif prx_cf_ip and ":" in prx_cf_ip and v6_ip != prx_cf_ip:
            ipv6_bypass_confirmed = True
            log.warning(
                "  [纯 IPv6 实测] 警告! 默认栈 IPv6=%s 与代理节点 IPv6=%s 不一致，存在绕过代理风险",
                v6_ip,
                prx_cf_ip,
            )
        else:
            log.info("  [纯 IPv6 实测] 返回 IPv6=%s (%.1f ms)，未识别为中国大陆运营商段", v6_ip, v6_res["ms"])
    else:
        log.info("  [纯 IPv6 实测] 默认栈纯 IPv6 接口不可达（无公网 IPv6 直连泄露）")

    # 将主出口 IPv4/IPv6 与 Cloudflare/Google 判定存入上下文，供模块 6（IP 纯净度）复用
    for cand in (prx_ip, def_ip, prx_cf, def_cf):
        if cand.get("ok") and cand.get("ip"):
            cand_ip = str(cand["ip"])
            try:
                addr = ipaddress.ip_address(cand_ip)
                if addr.version == 4 and addr.is_global and not ctx.egress_ipv4:
                    ctx.egress_ipv4 = cand_ip
                elif addr.version == 6 and not ctx.egress_ipv6 and not identify_cn_ipv6(cand_ip):
                    ctx.egress_ipv6 = cand_ip
            except ValueError:
                pass
    cf_cc = str(prx_cf.get("country") or def_cf.get("country") or "").upper()
    if cf_cc and cf_cc != "未知":
        ctx.egress_countries["cloudflare"] = cf_cc
    gg_cc = str(prx_gg.get("google_gl") or def_gg.get("google_gl") or "").upper()
    if gg_cc and gg_cc != "未知":
        ctx.egress_countries["google_geo"] = gg_cc

    # 综合告警与建议判定
    if not def_ip.get("ok") and not prx_ip.get("ok") and not def_cf.get("ok"):
        return CheckResult(
            category="出口 IP 与地区判定",
            status="FAIL",
            summary="默认路径与显式代理均无法获取海外出口 IP",
            recommendations=[Recommendation("egress_fail", "检查代理节点是否可用、本地代理端口与系统网络连接是否正常。", 3)],
        )

    warnings: list[str] = []
    recs: list[Recommendation] = []

    cc_def = str(def_ip.get("country") or def_cf.get("country") or "").upper()
    cc_prx = str(prx_ip.get("country") or prx_cf.get("country") or "").upper()
    gg_def = str(def_gg.get("google_gl") or "").upper()
    gg_prx = str(prx_gg.get("google_gl") or "").upper()

    if cc_def == "CN":
        warnings.append("默认系统栈 IPv4 出口落在中国大陆(CN)")
        recs.append(Recommendation("egress_cn", "默认系统栈未走代理出口，请确认 TUN 模式已生效并检查分流规则。", 3))

    restricted_hits = {c for c in (cc_def, cc_prx, gg_def, gg_prx) if c in RESTRICTED_REGIONS}
    if restricted_hits:
        warnings.append(f"出口或 Google GeoIP 判定包含受限地区 {sorted(restricted_hits)}")
        recs.append(
            Recommendation(
                "restricted_region",
                f"当前节点被判定为 {sorted(restricted_hits)}，Google AI / Claude / Antigravity 可能受限或触发送中，建议切换至日本/美国/新加坡等干净节点。",
                3,
            )
        )

    if def_ip.get("ok") and prx_ip.get("ok") and def_ip.get("ip") != prx_ip.get("ip"):
        warnings.append(f"默认栈 IP ({def_ip['ip']}) 与代理 IP ({prx_ip['ip']}) 不一致")
        recs.append(Recommendation("egress_mismatch", "默认系统栈与显式代理走了不同出口，请核对 Clash 分流规则是否将部分海外站点放行直连。", 2))

    if ipv6_leaked_cn:
        warnings.append(f"实锤存在 IPv6 直连泄露 ({v6_res.get('cn_isp')}: {v6_res['ip']})")
        recs.append(
            Recommendation(
                "ipv6_leak",
                f"实锤存在 IPv6 直连泄露（暴露 {v6_res.get('cn_isp')} 地址 {v6_res['ip']}）！强烈建议在 Windows 以太网属性中取消勾选 IPv6，或在 Clash 中关闭/完整接管 IPv6。",
                3,
            )
        )
    elif ipv6_bypass_confirmed:
        warnings.append(f"检测到 IPv6 出口 ({v6_res['ip']}) 与代理节点不一致")
        recs.append(Recommendation("ipv6_leak", "检测到默认栈 IPv6 出口与代理节点不一致，建议关闭物理网卡 IPv6 或确保代理完整接管 IPv6。", 2))

    status = "WARN" if warnings else "PASS"
    base_info = (
        f"IPv4 默认栈={cc_def or '失败'}({def_ip.get('ip', '-')}), "
        f"代理={cc_prx or '失败'}({prx_ip.get('ip', '-')}), "
        f"Google判定={gg_def or gg_prx or '未知'}"
    )
    summary = f"{base_info} | 告警: {'; '.join(warnings)}" if warnings else f"{base_info}，无 IPv6 泄露"

    return CheckResult(
        category="出口 IP 与地区判定",
        status=status,
        summary=summary,
        details={
            "default_ipinfo": def_ip,
            "default_cf": def_cf,
            "default_google_geo": def_gg,
            "proxy_ipinfo": prx_ip,
            "proxy_cf": prx_cf,
            "proxy_google_geo": prx_gg,
            "ipv6_direct_probe": v6_res,
            "ipv6_leaked_cn": ipv6_leaked_cn,
        },
        recommendations=recs,
    )


def check_target_services(ctx: CheckContext) -> CheckResult:
    """模块 5：并发测试核心海外/AI 服务连通性与延迟（严格区分默认栈/TUN vs 显式代理）。"""
    log = ctx.logger
    log.info("=" * 72)
    log.info("[模块 5/6] 并发测试核心服务连通性与延迟（对比默认系统栈 vs 显式代理）")

    def probe_target(target: ServiceTarget) -> dict[str, Any]:
        r_def = ctx.http.request(target.url, proxy_url=None, method=target.method)
        r_prx = (
            ctx.http.request(target.url, proxy_url=ctx.proxy_url, method=target.method)
            if ctx.proxy_url
            else HttpResponse(ok=False, status=None, elapsed_ms=0.0, error="无可用代理")
        )
        # 收到任意 HTTP 状态码（包括 401/403/404）即表示网络层与 TLS 握手已抵达服务端
        def_ok = r_def.status is not None
        prx_ok = r_prx.status is not None
        return {
            "name": target.name,
            "url": target.url,
            "default_ok": def_ok,
            "default_label": f"HTTP {r_def.status}" if def_ok else f"ERR ({r_def.error.split(':')[0]})",
            "default_ms": round(r_def.elapsed_ms, 1),
            "proxy_ok": prx_ok,
            "proxy_label": f"HTTP {r_prx.status}" if prx_ok else f"ERR ({r_prx.error.split(':')[0]})",
            "proxy_ms": round(r_prx.elapsed_ms, 1),
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=ctx.config.max_workers) as ex:
        rows = list(ex.map(probe_target, ctx.config.service_targets))

    total = len(rows)
    def_ok_cnt = sum(1 for r in rows if r["default_ok"])
    prx_ok_cnt = sum(1 for r in rows if r["proxy_ok"])
    def_failed = [r["name"] for r in rows if not r["default_ok"]]
    prx_failed = [r["name"] for r in rows if not r["proxy_ok"]]

    for r in rows:
        level = log.info if (r["default_ok"] and (r["proxy_ok"] or not ctx.proxy_url)) else log.warning
        level(
            "  %-15s | 默认栈/TUN: %-18s (%6.1f ms) | 显式代理: %-18s (%6.1f ms)",
            r["name"],
            r["default_label"],
            r["default_ms"],
            r["proxy_label"],
            r["proxy_ms"],
        )

    recs: list[Recommendation] = []
    if def_ok_cnt == 0 and prx_ok_cnt == 0:
        status = "FAIL"
        summary = f"默认栈 0/{total}、显式代理 0/{total} 可达"
        recs.append(Recommendation("service_down", "所有核心海外服务均无法连通，请检查代理节点状态与网络连通性。", 3))
    elif def_ok_cnt < total or (ctx.proxy_url and prx_ok_cnt < total):
        status = "WARN"
        summary = f"默认栈/TUN {def_ok_cnt}/{total} 可达，显式代理 {prx_ok_cnt}/{total} 可达"
        if def_failed and not prx_failed:
            recs.append(Recommendation("tun_partial", f"服务 {def_failed} 走显式代理正常但走默认栈/TUN 失败，说明 TUN 接管或本机 DNS 存在局部遗漏。", 2))
        elif prx_failed:
            recs.append(Recommendation("service_partial", f"服务 {prx_failed} 连通异常，可能是节点风控、临时抖动或目标服务限制当前地区。", 2))
    else:
        status = "PASS"
        summary = f"默认栈/TUN {def_ok_cnt}/{total}、显式代理 {prx_ok_cnt}/{total} 全部可达"

    return CheckResult(
        category="核心服务连通性",
        status=status,
        summary=summary,
        details={
            "total": total,
            "default_reachable": def_ok_cnt,
            "proxy_reachable": prx_ok_cnt,
            "targets": rows,
        },
        recommendations=recs,
    )


def check_node_purity(ctx: CheckContext) -> CheckResult:
    """模块 6：评估当前代理节点（或指定公网 IPv4）的纯净度、原生属性、黑名单与 Google 风控状态。"""
    log = ctx.logger
    log.info("=" * 72)
    log.info("[模块 6/6] 评估当前节点 IP 纯净度（类型、原生/广播、黑名单与 Google 风控）")

    is_target_override = bool(ctx.config.target_ip)
    target_ip = ctx.config.target_ip or (ctx.egress_ipv4 or None)
    extra_countries = None if is_target_override else (ctx.egress_countries or None)
    ipv6_hint = "" if is_target_override else ctx.egress_ipv6

    report = ip_purity.evaluate_ip_purity(
        target_ip=target_ip,
        proxy_url=ctx.proxy_url,
        timeout=ctx.config.http_timeout,
        max_workers=max(ctx.config.max_workers, 8),
        check_google_risk=not is_target_override,
        is_current_egress=not is_target_override,
        extra_countries=extra_countries,
        ipv6_hint=ipv6_hint,
        logger=log,
    )

    for line in ip_purity.format_purity_lines(report, verbose=False):
        log.info("%s", line)
    for bl, st in report.dnsbl_details.items():
        log.debug("  DNSBL %-25s: %s (%s ms) %s", bl, st.get("state"), st.get("ms"), st.get("answers") or st.get("error", ""))

    recs = [
        Recommendation(f"ip_purity_{i}", msg, 2)
        for i, msg in enumerate(report.recommendations, 1)
    ]

    return CheckResult(
        category="节点 IP 纯净度",
        status=report.status,
        summary=report.summary,
        details=asdict(report),
        recommendations=recs,
    )


# ============================================================================
# 4. 流水线编排与 CLI 入口
# ============================================================================

# 注册式检查模块清单：新增检查项只需实现函数并加入此列表
CHECK_PIPELINE: tuple[Callable[[CheckContext], CheckResult], ...] = (
    check_proxy_and_sysproxy,
    check_tun_and_routing,
    check_dns_health,
    check_egress_and_geo,
    check_target_services,
    check_node_purity,
)


def parse_args(argv: list[str] | None = None) -> CheckConfig:
    """解析命令行参数并构建 CheckConfig。"""
    parser = argparse.ArgumentParser(
        description="本机网络环境、TUN 路由、DNS 污染、防送中泄露与节点纯净度诊断脚本"
    )
    parser.add_argument("--proxy-port", type=int, default=None, help="手动指定本地代理端口（默认自动从系统代理推导，缺省 7890）")
    parser.add_argument("--timeout", type=float, default=8.0, help="单次 HTTP 请求超时秒数（默认 8.0）")
    parser.add_argument("--skip-ipv6", action="store_true", help="跳过纯 IPv6 直连泄露探测")
    parser.add_argument("--skip-purity", action="store_true", help="跳过模块 6（当前节点 IP 纯净度评估）")
    parser.add_argument("--purity-only", action="store_true", help="仅检查本地代理端口并测试节点 IP 纯净度")
    parser.add_argument("--ip", type=str, default=None, help="可选：在纯净度检测中指定待测公网 IPv4")
    parser.add_argument("-v", "--verbose", action="store_true", help="在控制台显示详细 DEBUG 日志（日志文件始终包含完整 DEBUG）")
    parser.add_argument("--log-dir", type=Path, default=None, help="日志文件保存目录（默认系统临时目录 %%TEMP%%/net-guard-kit-logs）")
    parser.add_argument("--json-out", type=Path, default=None, help="可选：额外导出结构化 JSON 诊断报告的路径")
    args = parser.parse_args(argv)

    cfg = CheckConfig(
        proxy_port_override=args.proxy_port,
        http_timeout=args.timeout,
        skip_ipv6_probe=args.skip_ipv6,
        skip_purity=args.skip_purity,
        purity_only=args.purity_only,
        target_ip=args.ip,
        console_verbose=args.verbose,
        json_out=args.json_out,
    )
    if args.log_dir is not None:
        cfg.log_dir = args.log_dir
    return cfg


def main(argv: list[str] | None = None) -> int:
    """脚本入口：依次执行注册的检查模块，打印汇总报告与可执行建议。"""
    t_start = time.perf_counter()
    cfg = parse_args(argv)
    logger, log_path = setup_logger(cfg.log_dir, console_verbose=cfg.console_verbose)
    ctx = CheckContext(config=cfg, logger=logger, http=HttpProbeClient(default_timeout=cfg.http_timeout))

    if cfg.purity_only:
        logger.info("开始执行节点 IP 纯净度专项检查 (--purity-only)")
        pipeline: tuple[Callable[[CheckContext], CheckResult], ...] = (
            check_proxy_and_sysproxy,
            check_node_purity,
        )
    elif cfg.skip_purity:
        logger.info("开始执行本机网络环境全量诊断 (v3, 已跳过节点纯净度)")
        pipeline = tuple(fn for fn in CHECK_PIPELINE if fn is not check_node_purity)
    else:
        logger.info("开始执行本机网络环境全量诊断 (v3)")
        pipeline = CHECK_PIPELINE

    logger.info("详细日志文件: %s", log_path)

    results: list[CheckResult] = []
    for check_fn in pipeline:
        try:
            results.append(check_fn(ctx))
        except Exception as exc:
            logger.exception("检查模块 %s 发生未预期异常: %s", check_fn.__name__, exc)
            results.append(
                CheckResult(
                    category=check_fn.__name__,
                    status="FAIL",
                    summary=f"模块执行异常: {type(exc).__name__}: {exc}",
                )
            )

    total_sec = time.perf_counter() - t_start
    logger.info("=" * 72)
    logger.info("检查汇总报告 (总耗时 %.2f s):", total_sec)

    has_fail = False
    merged_recs: dict[str, Recommendation] = {}
    for r in results:
        if r.status == "FAIL":
            has_fail = True
        logger.info("  [%-4s] %-18s : %s", r.status, r.category, r.summary)
        for rec in r.recommendations:
            prev = merged_recs.get(rec.topic)
            if prev is None or rec.priority > prev.priority:
                merged_recs[rec.topic] = rec

    ordered_recs = sorted(merged_recs.values(), key=lambda x: -x.priority)
    all_recs = [x.message for x in ordered_recs]

    if all_recs:
        logger.info("-" * 72)
        logger.info("可执行改进建议 (%d 条):", len(all_recs))
        for idx, rec in enumerate(all_recs, 1):
            logger.info("  %d. %s", idx, rec)
    else:
        logger.info("-" * 72)
        logger.info("诊断结论: 当前网络与代理/TUN 环境健康，未发现明显泄露或配置隐患。")

    if cfg.json_out is not None:
        cfg.json_out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
            "duration_seconds": round(total_sec, 2),
            "log_path": str(log_path),
            "results": [asdict(r) for r in results],
            "recommendations": all_recs,
        }
        cfg.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("结构化 JSON 报告已导出至: %s", cfg.json_out)

    logger.info("检查完成，完整 DEBUG 日志已保存至: %s", log_path)
    return 1 if has_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
