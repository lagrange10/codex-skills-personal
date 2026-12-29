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
import base64
import concurrent.futures
import datetime
import http.client
import ipaddress
import json
import locale
import logging
import os
import re
import socket
import ssl
import shutil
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
import fix_clash_dns_tun
import toggle_browser_lang
import tune_udp_gaming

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

# 常见国内直连 DNS 关键词（用于只读审计 Clash nameserver 是否有上游泄露风险）
DOMESTIC_DNS_KEYWORDS: tuple[str, ...] = (
    "223.5.5.5", "223.6.6.6", "119.29.29.29", "182.254.116.116",
    "114.114.114.114", "114.114.115.115", "180.76.76.76",
    "alidns.com", "doh.pub", "dot.pub", "dnspod", "360.cn", "onedns.net",
)

# 常见出口国家/地区标准 UTC 偏移小时区间（用于设备时区一致性温和提示）
COUNTRY_UTC_OFFSET_RANGES: dict[str, tuple[float, float]] = {
    "JP": (9.0, 9.0),
    "KR": (9.0, 9.0),
    "SG": (8.0, 8.0),
    "TW": (8.0, 8.0),
    "HK": (8.0, 8.0),
    "MO": (8.0, 8.0),
    "CN": (8.0, 8.0),
    "AU": (8.0, 11.0),
    "NZ": (12.0, 13.0),
    "US": (-10.0, -4.0),
    "CA": (-8.0, -2.5),
    "GB": (0.0, 1.0),
    "DE": (1.0, 2.0),
    "FR": (1.0, 2.0),
    "NL": (1.0, 2.0),
    "FI": (2.0, 3.0),
    "UA": (2.0, 3.0),
}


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
    bypass_full: bool = False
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
    all_adapters: list[dict[str, Any]] = field(default_factory=list)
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


def _decode_console_bytes(raw: bytes | None) -> str:
    """容错解码子进程字节输出，优先 UTF-8，回退本地代码页，避免中文网卡名乱码。"""
    if not raw:
        return ""
    for enc in ("utf-8-sig", "utf-8", locale.getpreferredencoding(False) or "gbk", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def run_ps_json(
    logger: logging.Logger,
    script: str,
    timeout: int = 10,
    expect_list: bool = False,
) -> tuple[bool, Any, str]:
    """执行只读 PowerShell 查询并安全解析 JSON，使用 UTF-16LE EncodedCommand 防中文乱码。"""
    compact_cmd = " | ".join(line.strip() for line in script.strip().splitlines() if line.strip())
    logger.debug("执行 PowerShell 查询: %s", compact_cmd)
    utf8_prefix = (
        "$utf8 = New-Object System.Text.UTF8Encoding($false); "
        "[Console]::InputEncoding = $utf8; "
        "[Console]::OutputEncoding = $utf8; "
        "$OutputEncoding = $utf8; "
    )
    encoded = base64.b64encode((utf8_prefix + script).encode("utf-16-le")).decode("ascii")
    run_kwargs: dict[str, Any] = {
        "capture_output": True,
        "timeout": timeout,
    }
    if os.name == "nt":
        run_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        proc = subprocess.run(
            [shutil.which("pwsh") or shutil.which("powershell") or "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            **run_kwargs,
        )
    except subprocess.TimeoutExpired:
        msg = f"PowerShell 查询超时 (>{timeout}s)"
        logger.warning("  %s", msg)
        return False, ([] if expect_list else {}), msg
    except OSError as exc:
        msg = f"无法启动 PowerShell: {exc}"
        logger.warning("  %s", msg)
        return False, ([] if expect_list else {}), msg

    stdout = _decode_console_bytes(proc.stdout).strip() if isinstance(proc.stdout, (bytes, bytearray)) else str(proc.stdout or "").strip()
    stderr = _decode_console_bytes(proc.stderr).strip() if isinstance(proc.stderr, (bytes, bytearray)) else str(proc.stderr or "").strip()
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
    log.info("[模块 1/7] 检查代理进程、系统代理与本地监听端口")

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
    log.info("[模块 2/7] 检查 TUN 虚拟网卡与内核真实路由决策")

    ps_nic = (
        "Get-NetAdapter | Select-Object Name,InterfaceDescription,Status,ifIndex,LinkSpeed,MediaType,PhysicalMediaType "
        "| ConvertTo-Json -Compress"
    )
    _, nics, _ = run_ps_json(log, ps_nic, timeout=ctx.config.ps_timeout, expect_list=True)
    ctx.all_adapters = nics if isinstance(nics, list) else []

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


def _parse_dns_txt_strings(packet: bytes) -> list[str]:
    """解析标准 DNS 响应包中的 TXT 记录字符串（兼容压缩指针）。"""
    if len(packet) < 12:
        return []
    qdcount = int.from_bytes(packet[4:6], "big")
    ancount = int.from_bytes(packet[6:8], "big")
    pos = 12

    def skip_name(offset: int) -> int:
        seen = 0
        while offset < len(packet) and seen < 128:
            seen += 1
            length = packet[offset]
            if length == 0:
                return offset + 1
            if (length & 0xC0) == 0xC0:
                return offset + 2
            offset += 1 + length
        return len(packet)

    for _ in range(qdcount):
        pos = skip_name(pos) + 4
        if pos > len(packet):
            return []

    texts: list[str] = []
    for _ in range(ancount):
        pos = skip_name(pos)
        if pos + 10 > len(packet):
            break
        rtype = int.from_bytes(packet[pos : pos + 2], "big")
        rdlength = int.from_bytes(packet[pos + 8 : pos + 10], "big")
        pos += 10
        end = pos + rdlength
        if end > len(packet):
            break
        if rtype == 16:  # TXT
            cur = pos
            while cur < end:
                slen = packet[cur]
                cur += 1
                if cur + slen > end:
                    break
                texts.append(packet[cur : cur + slen].decode("utf-8", errors="replace"))
                cur += slen
        pos = end
    return texts


def _extract_upstream_resolver_info(txt_records: list[str]) -> tuple[str, str]:
    """从 o-o.myaddr.l.google.com 的 TXT 记录中提取上游解析器 IP 与 ECS 客户端子网。"""
    resolver_ip = ""
    ecs_subnet = ""
    for item in txt_records:
        s = item.strip()
        if s.lower().startswith("edns0-client-subnet"):
            m = re.search(r"([0-9a-fA-F:.]+/\d+)", s)
            if m:
                ecs_subnet = m.group(1)
            continue
        try:
            addr = ipaddress.ip_address(s)
            if addr.is_global and not resolver_ip:
                resolver_ip = str(addr)
        except ValueError:
            continue
    return resolver_ip, ecs_subnet


def _probe_upstream_dns_resolver(server_ip: str, port: int = 53, timeout: float = 4.0) -> dict[str, Any]:
    """向 TUN DNS 查询 o-o.myaddr.l.google.com TXT，识别上游真实递归解析器是否泄露至国内。"""
    txid = b"\x7c\x31"
    pkt = txid + b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x03o-o\x06myaddr\x01l\x06google\x03com\x00\x00\x10\x00\x01"
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    t0 = time.perf_counter()
    try:
        sock.sendto(pkt, (server_ip, port))
        resp, _ = sock.recvfrom(2048)
        ms = (time.perf_counter() - t0) * 1000
        if len(resp) < 12 or resp[:2] != txid:
            return {"ok": False, "ms": round(ms, 1), "error": "响应头无效"}
        rcode = resp[3] & 0x0F
        if rcode != 0:
            return {"ok": False, "ms": round(ms, 1), "rcode": rcode, "error": f"rcode={rcode}"}
        txts = _parse_dns_txt_strings(resp)
        resolver_ip, ecs = _extract_upstream_resolver_info(txts)
        return {
            "ok": bool(resolver_ip),
            "ms": round(ms, 1),
            "resolver_ip": resolver_ip,
            "ecs_subnet": ecs,
            "txt_records": txts,
        }
    except OSError as exc:
        return {"ok": False, "ms": round((time.perf_counter() - t0) * 1000, 1), "error": str(exc)}
    finally:
        sock.close()


def check_dns_health(ctx: CheckContext) -> CheckResult:
    """模块 3：检查 IPv4/IPv6 网卡 DNS 配置、TUN DNS 探活、上游解析器泄露及核心域名解析健康度。"""
    log = ctx.logger
    log.info("=" * 72)
    log.info("[模块 3/7] 检查 DNS 配置 (IPv4/IPv6)、TUN DNS 探活、上游泄露与解析健康度")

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
    upstream_probe: dict[str, Any] = {}
    upstream_dns_leak = False
    for srv in dict.fromkeys(tun_dns_servers):
        ok, ms, info = probe_udp_dns(srv, 53, timeout=2.0)
        tun_dns_probe[srv] = {"ok": ok, "ms": round(ms, 1), "info": info}
        if ok:
            log.info("  TUN DNS 探活 (%s:53): 正常响应 (%.1f ms, 返回=%s)", srv, ms, info or "OK")
            if not upstream_probe:
                up = _probe_upstream_dns_resolver(srv, 53, timeout=4.0)
                if up.get("ok") and up.get("resolver_ip"):
                    r_ip = up["resolver_ip"]
                    geo_resp = ctx.http.request(
                        f"http://ip-api.com/json/{r_ip}?fields=status,countryCode,isp,as",
                        proxy_url=ctx.proxy_url,
                        timeout=min(ctx.config.http_timeout, 5.0),
                    )
                    if geo_resp.ok and geo_resp.body:
                        try:
                            g = json.loads(geo_resp.body)
                            if g.get("status") == "success":
                                up["country"] = str(g.get("countryCode") or "").upper()
                                up["isp"] = str(g.get("isp") or "")
                        except json.JSONDecodeError:
                            pass
                    upstream_probe = up
                    if up.get("country") == "CN":
                        upstream_dns_leak = True
                        log.warning(
                            "  上游 DNS 解析器探测 (%s:53): 实锤泄露! 上游=%s (%s %s)%s",
                            srv,
                            r_ip,
                            up.get("country"),
                            up.get("isp", ""),
                            f", ECS={up['ecs_subnet']}" if up.get("ecs_subnet") else "",
                        )
                    else:
                        log.info(
                            "  上游 DNS 解析器探测 (%s:53): %s (%s %s, %.1f ms)%s",
                            srv,
                            r_ip,
                            up.get("country") or "未知",
                            up.get("isp") or "",
                            up.get("ms", 0.0),
                            f", ECS={up['ecs_subnet']}" if up.get("ecs_subnet") else "",
                        )
                elif up.get("rcode") == 2:
                    upstream_probe = up
                    log.warning("  上游 DNS 解析器探测 (%s:53): 返回 SERVFAIL（若启用本地 DoH 中继，请检查 127.0.0.1:1054 是否存活）", srv)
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
    if upstream_dns_leak:
        r_ip = upstream_probe.get("resolver_ip", "-")
        r_isp = upstream_probe.get("isp", "国内运营商")
        issues.append(f"上游 DNS 泄露至国内 ({r_ip} / {r_isp})")
        recs.append(
            Recommendation(
                "dns_upstream_leak",
                f"实锤上游 DNS 泄露：TUN DNS 向国内解析器 ({r_ip}, {r_isp}) 发起了真实查询！建议启动 proxy_dns_relay.py 并执行 fix_clash_dns_tun.py --relay 127.0.0.1:1054（或运行 startup_dns_guard.py --run），并将 GEOIP,CN 后置、为 IP-CIDR 补齐 no-resolve。",
                3,
            )
        )
    elif upstream_probe.get("rcode") == 2:
        issues.append("上游 DNS 查询返回 SERVFAIL")
        recs.append(
            Recommendation(
                "dns_relay_down",
                "TUN DNS 上游解析返回 SERVFAIL，若已配置本地代理 DoH 中继，请确认 proxy_dns_relay.py 正在监听 127.0.0.1:1054。",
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
            "upstream_dns_probe": upstream_probe,
            "upstream_dns_leak": upstream_dns_leak,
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


def _query_cloudflare_trace(ctx: CheckContext, proxy_url: str | None, url: str = "https://www.cloudflare.com/cdn-cgi/trace") -> dict[str, Any]:
    """查询 Cloudflare 边缘看到的真实出口 IP 与地区码（可指定 claude.ai 等站点边缘）。"""
    resp = ctx.http.request(url, proxy_url=proxy_url)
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
    log.info("[模块 4/7] 对比三路径出口 IP 与多源地区判定（含 Google/Claude 边缘与 IPv6 泄露实测）")

    # 并发执行多源出口查询，减少总等待时间
    with concurrent.futures.ThreadPoolExecutor(max_workers=ctx.config.max_workers) as ex:
        f_def_ip = ex.submit(_query_ipinfo, ctx, None)
        f_def_cf = ex.submit(_query_cloudflare_trace, ctx, None)
        f_def_gg = ex.submit(_query_google_geo, ctx, None)
        f_claude_cf = ex.submit(_query_cloudflare_trace, ctx, ctx.proxy_url, "https://claude.ai/cdn-cgi/trace")
        f_prx_ip = ex.submit(_query_ipinfo, ctx, ctx.proxy_url) if ctx.proxy_url else None
        f_prx_cf = ex.submit(_query_cloudflare_trace, ctx, ctx.proxy_url) if ctx.proxy_url else None
        f_prx_gg = ex.submit(_query_google_geo, ctx, ctx.proxy_url) if ctx.proxy_url else None
        f_v6_leak = None if ctx.config.skip_ipv6_probe else ex.submit(_probe_direct_ipv6_egress, ctx)

        def_ip = f_def_ip.result()
        def_cf = f_def_cf.result()
        def_gg = f_def_gg.result()
        claude_cf = f_claude_cf.result()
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
    if claude_cf.get("ok"):
        log.info(
            "  [Claude 边缘 Trace] -> IP=%s | 地区=%s (节点=%s, %.1f ms)",
            claude_cf["ip"],
            claude_cf["country"],
            claude_cf["colo"],
            claude_cf["ms"],
        )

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
    for cand in (claude_cf, prx_ip, def_ip, prx_cf, def_cf):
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
    cc_claude = str(claude_cf.get("country") or "").upper()
    gg_def = str(def_gg.get("google_gl") or "").upper()
    gg_prx = str(prx_gg.get("google_gl") or "").upper()

    if cc_def == "CN":
        warnings.append("默认系统栈 IPv4 出口落在中国大陆(CN)")
        recs.append(Recommendation("egress_cn", "默认系统栈未走代理出口，请确认 TUN 模式已生效并检查分流规则。", 3))

    restricted_hits = {c for c in (cc_def, cc_prx, cc_claude, gg_def, gg_prx) if c in RESTRICTED_REGIONS}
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
            "claude_cf": claude_cf,
            "ipv6_direct_probe": v6_res,
            "ipv6_leaked_cn": ipv6_leaked_cn,
        },
        recommendations=recs,
    )


def check_target_services(ctx: CheckContext) -> CheckResult:
    """模块 5：并发测试核心海外/AI 服务连通性与延迟（严格区分默认栈/TUN vs 显式代理）。"""
    log = ctx.logger
    log.info("=" * 72)
    log.info("[模块 5/7] 并发测试核心服务连通性与延迟（对比默认系统栈 vs 显式代理）")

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
    log.info("[模块 6/7] 评估当前节点 IP 纯净度（类型、原生/广播、黑名单与 Google 风控）")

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


def audit_clash_profile_text(profile_text: str) -> dict[str, Any]:
    """只读审计 Clash Profile 的 DNS/规则防泄露隐患（严格脱敏，绝不返回节点地址或密钥）。"""
    section = ""
    dns_sub = ""
    nameservers: list[str] = []
    policy_keys: set[str] = set()
    ip_rules_missing_no_resolve = 0
    seen_geoip_cn = False
    domains_after_geoip_cn = 0
    has_claude_rule = False
    has_doh_proxy_rule = False

    for line in profile_text.splitlines():
        if line and not line.startswith((" ", "\t", "#", "-")) and ":" in line:
            section = line.split(":", 1)[0].strip().lower()
            dns_sub = ""
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if section == "dns":
            if re.match(r"^  [a-zA-Z0-9_-]+\s*:", line):
                dns_sub = stripped.split(":", 1)[0].strip().lower()
                continue
            if dns_sub == "nameserver" and stripped.startswith("-"):
                nameservers.append(stripped[1:].strip().strip("'\""))
            elif dns_sub == "nameserver-policy" and ":" in stripped:
                key = stripped.split(":", 1)[0].strip().strip("'\"").lower()
                if key:
                    policy_keys.add(key)

        elif section == "rules" and stripped.startswith("-"):
            rule = stripped[1:].strip().strip("'\"")
            parts = [p.strip() for p in rule.split(",")]
            if not parts:
                continue
            rt = parts[0].upper()
            target = parts[1].lower() if len(parts) >= 2 else ""
            if rt == "GEOIP" and target.upper() == "CN":
                seen_geoip_cn = True
            elif seen_geoip_cn and rt in ("DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD"):
                domains_after_geoip_cn += 1
            if rt in ("IP-CIDR", "IP-CIDR6", "SRC-IP-CIDR"):
                if not any(p.lower() == "no-resolve" for p in parts[3:]):
                    ip_rules_missing_no_resolve += 1
            if rt in ("DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD") and ("claude.ai" in target or "anthropic.com" in target):
                has_claude_rule = True
            if target in ("1.1.1.1/32", "cloudflare-dns.com"):
                has_doh_proxy_rule = True

    domain_servers = fix_clash_dns_tun.extract_domain_proxy_servers(profile_text)
    covered_count = sum(1 for d in domain_servers if d.lower() in policy_keys)
    missing_policy_count = len(domain_servers) - covered_count
    proxy_keys = {d.lower() for d in domain_servers}

    # 国内直连 DNS 分流审计：除 +.cn 与代理节点自身外的 policy 条目。
    cn_direct_keys = sorted(k for k in policy_keys if k != "+.cn" and k not in proxy_keys)
    sensitive_hits = [k for k in cn_direct_keys if fix_clash_dns_tun.is_sensitive_policy_domain(k)]
    policy_suffixes = {k[2:] for k in policy_keys if k.startswith("+.")}

    def _policy_covers(key: str) -> bool:
        if key in policy_keys:
            return True
        d = key[2:] if key.startswith("+.") else key
        labels = d.split(".")
        return any(".".join(labels[i:]) in policy_suffixes for i in range(len(labels)))

    expected_cn_keys = fix_clash_dns_tun.build_cn_direct_policy_keys(
        profile_text, cn_tld_covered="+.cn" in policy_keys
    )
    missing_cn = [k for k in expected_cn_keys if not _policy_covers(k)]
    default_keys = {f"+.{d}" for d in fix_clash_dns_tun.DEFAULT_CN_DIRECT_POLICY_DOMAINS}
    rule_direct_keys = set(fix_clash_dns_tun.extract_direct_rule_domains(profile_text))
    # 样例只取内置公开基线（绝不输出订阅规则中的其他域名），并优先展示规则明确直连的。
    missing_samples = sorted((k for k in missing_cn if k in default_keys), key=lambda k: (k not in rule_direct_keys, k))

    domestic_ns = [
        ns for ns in nameservers if any(kw in ns.lower() for kw in DOMESTIC_DNS_KEYWORDS)
    ]
    uses_local_relay = [
        ns for ns in nameservers if re.match(r"^(?:udp://)?127\.0\.0\.1:\d+$", ns.strip().lower())
    ]

    return {
        "nameservers": nameservers,
        "domestic_nameservers": domestic_ns,
        "only_domestic_nameservers": bool(nameservers) and len(domestic_ns) == len(nameservers),
        "uses_local_relay": uses_local_relay,
        "domain_proxy_count": len(domain_servers),
        "covered_policy_count": covered_count,
        "missing_policy_count": missing_policy_count,
        "ip_rules_missing_no_resolve": ip_rules_missing_no_resolve,
        "domains_after_geoip_cn": domains_after_geoip_cn,
        "has_claude_rule": has_claude_rule,
        "has_doh_proxy_rule": has_doh_proxy_rule,
        "cn_direct_policy_count": len(cn_direct_keys),
        # 仅在使用本地中继时才有意义：国内直连域名未分流到国内 DNS 会被海外 DoH 解析成境外 CDN。
        "missing_cn_direct_policy_count": len(missing_cn) if uses_local_relay else 0,
        "missing_cn_direct_samples": missing_samples[:5] if uses_local_relay else [],
        "sensitive_policy_hits": sensitive_hits[:10],
    }


def check_timezone_consistency(utc_offset_hours: float | None, exit_country: str) -> dict[str, Any]:
    """比对系统时区 UTC 偏移与出口国家预期偏移，返回温和一致性评估。"""
    cc = exit_country.upper().strip()
    if utc_offset_hours is None or not cc or cc not in COUNTRY_UTC_OFFSET_RANGES:
        return {"checked": False, "consistent": True}
    lo, hi = COUNTRY_UTC_OFFSET_RANGES[cc]
    consistent = (lo - 0.01) <= utc_offset_hours <= (hi + 0.01)
    return {
        "checked": True,
        "consistent": consistent,
        "exit_country": cc,
        "local_utc_offset": utc_offset_hours,
        "expected_utc_range": [lo, hi],
    }


def parse_cfw_leveldb_tun_state(blobs: list[bytes]) -> dict[str, Any]:
    """从 Clash for Windows LocalStorage (leveldb) 原始字节中提取 isTunEnabled 与 tunSettings 状态。

    仅读取上述两个非敏感布尔/存在性开关，绝不解析或返回任何 secret、订阅 URL 或节点信息。
    """
    is_tun_enabled: bool | None = None
    has_tun_settings = False

    # 匹配 leveldb 中 isTunEnabled 后的 ASCII/UTF-8 或 UTF-16LE 布尔值（按先后顺序覆盖，保留最新记录）
    re_tun_ascii = re.compile(rb"isTunEnabled.{0,6}?(true|false)", re.DOTALL | re.IGNORECASE)
    re_tun_utf16 = re.compile(
        rb"isTunEnabled.{0,6}?(t\x00r\x00u\x00e\x00|f\x00a\x00l\x00s\x00e\x00)",
        re.DOTALL | re.IGNORECASE,
    )
    re_settings = re.compile(rb"tunSettings.{0,6}?(\{|stack|dns-hijack|auto-route)", re.DOTALL | re.IGNORECASE)

    for raw in blobs:
        if not raw:
            continue
        hits: list[tuple[int, bool]] = []
        for m in re_tun_ascii.finditer(raw):
            hits.append((m.start(), m.group(1).lower() == b"true"))
        for m in re_tun_utf16.finditer(raw):
            hits.append((m.start(), m.group(1).lower().startswith(b"t")))
        if hits:
            hits.sort(key=lambda x: x[0])
            is_tun_enabled = hits[-1][1]
        if re_settings.search(raw):
            has_tun_settings = True

    return {
        "is_tun_enabled": is_tun_enabled,
        "has_tun_settings": has_tun_settings,
        "overwrite_risk": bool(is_tun_enabled is True and not has_tun_settings),
    }


def inspect_cfw_tun_overwrite_risk(
    roaming_dir: Path | None = None,
    clash_dir: Path | None = None,
) -> dict[str, Any]:
    """只读检测 CFW 是否开启 isTunEnabled=true 但缺少 tunSettings（重启覆写 Profile 雷区）。"""
    roam = roaming_dir or (Path.home() / "AppData" / "Roaming" / "clash_win")
    cdir = clash_dir or (Path.home() / ".config" / "clash")
    leveldb_dir = roam / "Local Storage" / "leveldb"

    blobs: list[bytes] = []
    sources: list[str] = []
    if leveldb_dir.exists():
        # .ldb 为已落盘 SSTable，.log 为更新的 WAL，按类型+文件名升序确保末尾为最新状态
        files = sorted(
            (p for p in leveldb_dir.iterdir() if p.is_file() and p.suffix.lower() in (".ldb", ".log")),
            key=lambda p: (0 if p.suffix.lower() == ".ldb" else 1, p.name),
        )
        for fp in files:
            try:
                blobs.append(fp.read_bytes())
                sources.append(fp.name)
            except OSError:
                continue

    # 同时兼容可能存在 cfw-settings.yaml / settings.yaml 的部署形态（仅检测两个非敏感键）
    yaml_tun_enabled: bool | None = None
    yaml_has_settings = False
    for yname in ("cfw-settings.yaml", "settings.yaml"):
        yp = cdir / yname
        if yp.exists() and yp.is_file():
            try:
                txt = yp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            sources.append(yname)
            m_en = re.search(r"^\s*isTunEnabled\s*:\s*(true|false)\b", txt, re.MULTILINE | re.IGNORECASE)
            if m_en:
                yaml_tun_enabled = m_en.group(1).lower() == "true"
            m_set = re.search(r"^\s*tunSettings\s*:\s*(\S.+)?$", txt, re.MULTILINE)
            if m_set:
                val = (m_set.group(1) or "").strip().lower()
                if val not in ("null", "~", "{}", "''", '""'):
                    yaml_has_settings = True

    if not sources:
        return {
            "checked": False,
            "is_tun_enabled": None,
            "has_tun_settings": False,
            "overwrite_risk": False,
        }

    ldb_res = parse_cfw_leveldb_tun_state(blobs)
    is_tun_enabled = yaml_tun_enabled if yaml_tun_enabled is not None else ldb_res["is_tun_enabled"]
    has_tun_settings = bool(yaml_has_settings or ldb_res["has_tun_settings"])
    return {
        "checked": is_tun_enabled is not None or has_tun_settings,
        "is_tun_enabled": is_tun_enabled,
        "has_tun_settings": has_tun_settings,
        "overwrite_risk": bool(is_tun_enabled is True and not has_tun_settings),
    }


def detect_degraded_wired_nics(adapters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """检测处于 Up 状态的物理千兆/2.5GbE 有线网卡是否异常降速至 <= 100 Mbps。"""
    degraded: list[dict[str, Any]] = []
    for nic in adapters:
        if not isinstance(nic, dict):
            continue
        if str(nic.get("Status") or "").lower() != "up":
            continue
        if tune_udp_gaming.is_virtual_adapter(nic) or tune_udp_gaming.is_wireless_adapter(nic):
            continue
        if not tune_udp_gaming.is_gigabit_capable_adapter(nic):
            continue
        speed_mbps = tune_udp_gaming.parse_link_speed_mbps(nic.get("LinkSpeed"))
        if speed_mbps is not None and 0 < speed_mbps <= 100.0:
            degraded.append(
                {
                    "name": str(nic.get("Name") or ""),
                    "description": str(nic.get("InterfaceDescription") or ""),
                    "link_speed": str(nic.get("LinkSpeed") or ""),
                    "speed_mbps": speed_mbps,
                }
            )
    return degraded


def summarize_tcpip_port_exhaustion(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """汇总近 7 天 System 日志中 Tcpip Event ID 4231 / 4266 短端口耗尽次数。"""
    c4231 = 0
    c4266 = 0
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            ev_id = int(row.get("Id"))
            cnt = int(row.get("Count") or 0)
        except (TypeError, ValueError):
            continue
        if ev_id == 4231:
            c4231 += cnt
        elif ev_id == 4266:
            c4266 += cnt
    return {
        "days": 7,
        "count_4231": c4231,
        "count_4266": c4266,
        "total": c4231 + c4266,
    }


def default_route_bypass_state_path() -> Path:
    """返回物理路由旁路状态文件的标准只读路径（与 route_bypass.py 松耦合共享）。"""
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / "net-guard-kit" / "route_bypass_state.json"


def _empty_route_bypass_report(state_path: Path | None = None) -> dict[str, Any]:
    return {
        "configured": False,
        "enabled_apps": [],
        "managed_cidr_count": 0,
        "probed_count": 0,
        "physical_hits": 0,
        "tun_hits": 0,
        "unknown_hits": 0,
        "effective": None,
        "probes": [],
        "state_path": str(state_path) if state_path is not None else "",
    }


def cidr_representative_ip(cidr: str) -> str | None:
    """从单个 IPv4 CIDR 计算代表探测 IP（网络地址 + 1，/32 返回自身）。"""
    try:
        net = ipaddress.ip_network(str(cidr).strip(), strict=False)
    except ValueError:
        return None
    if net.version != 4:
        return None
    if net.prefixlen >= 32:
        return str(net.network_address)
    return str(ipaddress.IPv4Address(int(net.network_address) + 1))


def load_route_bypass_state(state_path: Path | None = None) -> dict[str, Any]:
    """纯只读加载 %LOCALAPPDATA%\\net-guard-kit\\route_bypass_state.json（文件缺失/损坏均优雅降级）。"""
    path = state_path if state_path is not None else default_route_bypass_state_path()
    base = {
        "exists": False,
        "configured": False,
        "enabled_apps": [],
        "managed_cidrs": [],
        "state_path": str(path),
    }
    if not path.exists() or not path.is_file():
        return base
    base["exists"] = True
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError, ValueError):
        return base
    if not isinstance(raw, dict):
        return base

    enabled_apps: list[str] = []
    raw_apps = raw.get("enabled_apps")
    if isinstance(raw_apps, list):
        for item in raw_apps:
            if isinstance(item, str) and item.strip():
                enabled_apps.append(item.strip())
            elif isinstance(item, dict):
                app_id = str(item.get("id") or item.get("name") or "").strip()
                if app_id:
                    enabled_apps.append(app_id)
    elif isinstance(raw_apps, dict):
        for key in raw_apps.keys():
            if str(key).strip():
                enabled_apps.append(str(key).strip())
    enabled_apps = list(dict.fromkeys(enabled_apps))

    managed_cidrs: list[str] = []
    raw_cidrs = raw.get("managed_cidrs")
    if not isinstance(raw_cidrs, list) and isinstance(raw.get("routes"), list):
        raw_cidrs = raw.get("routes")
    if isinstance(raw_cidrs, list):
        for item in raw_cidrs:
            if isinstance(item, str) and item.strip():
                managed_cidrs.append(item.strip())
            elif isinstance(item, dict):
                cval = str(item.get("cidr") or item.get("prefix") or item.get("DestinationPrefix") or "").strip()
                if cval:
                    managed_cidrs.append(cval)
    managed_cidrs = list(dict.fromkeys(managed_cidrs))

    base["enabled_apps"] = enabled_apps
    base["managed_cidrs"] = managed_cidrs
    base["configured"] = bool(enabled_apps)
    return base


def _is_tun_route_decision(
    alias: str,
    if_index: Any,
    tun_indexes: set[Any],
    adapters_by_index: dict[Any, dict[str, Any]],
) -> bool:
    """判定单条 Find-NetRoute 决策是否落入 TUN 虚拟网卡。"""
    if if_index is not None and if_index in tun_indexes:
        return True
    alias_low = alias.lower()
    if any(k in alias_low for k in ("clash", "mihomo", "wintun", "sing-tun", "tun")):
        return True
    nic = adapters_by_index.get(if_index)
    if isinstance(nic, dict):
        desc = f"{nic.get('Name', '')} {nic.get('InterfaceDescription', '')}".lower()
        if any(k in desc for k in ("clash", "mihomo", "wintun", "sing-tun", "tun")):
            return True
    return False


def evaluate_route_bypass_probes(
    state: dict[str, Any],
    probe_pairs: list[tuple[str, str]],
    raw_decisions: list[dict[str, Any]],
    *,
    tun_indexes: set[Any] | None = None,
    adapters: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """纯逻辑核验受管 CIDR 代表 IP 的 Find-NetRoute 结果是否命中非 TUN 物理网卡。"""
    state_path = Path(state["state_path"]) if state.get("state_path") else None
    if not state.get("configured"):
        return _empty_route_bypass_report(state_path)

    enabled_apps = list(state.get("enabled_apps") or [])
    managed_cidrs = list(state.get("managed_cidrs") or [])
    t_indexes = set(tun_indexes or set())
    adapters_by_index = {
        n.get("ifIndex"): n
        for n in (adapters or [])
        if isinstance(n, dict) and n.get("ifIndex") is not None
    }
    decision_by_ip: dict[str, dict[str, Any]] = {}
    for row in raw_decisions or []:
        if isinstance(row, dict) and row.get("probe_ip"):
            decision_by_ip[str(row["probe_ip"])] = row

    probes: list[dict[str, Any]] = []
    physical_hits = 0
    tun_hits = 0
    unknown_hits = 0

    for cidr, rep_ip in probe_pairs:
        row = decision_by_ip.get(rep_ip)
        if not row or not row.get("InterfaceAlias"):
            unknown_hits += 1
            probes.append(
                {
                    "cidr": cidr,
                    "probe_ip": rep_ip,
                    "interface_alias": "",
                    "interface_index": None,
                    "destination_prefix": "",
                    "next_hop": "",
                    "via_tun": False,
                    "via_physical": False,
                }
            )
            continue
        alias = str(row.get("InterfaceAlias") or "")
        if_index = row.get("InterfaceIndex")
        via_tun = _is_tun_route_decision(alias, if_index, t_indexes, adapters_by_index)
        via_physical = (not via_tun) and ("loopback" not in alias.lower())
        if via_tun:
            tun_hits += 1
        elif via_physical:
            physical_hits += 1
        else:
            unknown_hits += 1
        probes.append(
            {
                "cidr": cidr,
                "probe_ip": rep_ip,
                "interface_alias": alias,
                "interface_index": if_index,
                "destination_prefix": str(row.get("DestinationPrefix") or ""),
                "next_hop": str(row.get("NextHop") or ""),
                "via_tun": via_tun,
                "via_physical": via_physical,
            }
        )

    probed_count = len(probe_pairs)
    if not managed_cidrs:
        effective: bool | None = False
    elif probed_count == 0:
        effective = None
    elif tun_hits > 0:
        effective = False
    elif physical_hits == probed_count:
        effective = True
    else:
        effective = None

    return {
        "configured": True,
        "enabled_apps": enabled_apps,
        "managed_cidr_count": len(managed_cidrs),
        "probed_count": probed_count,
        "physical_hits": physical_hits,
        "tun_hits": tun_hits,
        "unknown_hits": unknown_hits,
        "effective": effective,
        "probes": probes,
        "state_path": str(state_path) if state_path is not None else "",
    }


def probe_route_bypass_status(
    ctx: CheckContext,
    state_path: Path | None = None,
    max_probes: int | None = 5,
) -> dict[str, Any]:
    """只读读取 route_bypass_state.json 并核验 CIDR 代表 IP 的 Find-NetRoute 选路（max_probes=None 表示全量）。"""
    state = load_route_bypass_state(state_path)
    if not state.get("configured"):
        return _empty_route_bypass_report(Path(state["state_path"]) if state.get("state_path") else None)

    probe_pairs: list[tuple[str, str]] = []
    seen_ips: set[str] = set()
    for cidr in state.get("managed_cidrs") or []:
        rep_ip = cidr_representative_ip(cidr)
        if rep_ip and rep_ip not in seen_ips:
            seen_ips.add(rep_ip)
            probe_pairs.append((cidr, rep_ip))
            if max_probes is not None and len(probe_pairs) >= max_probes:
                break

    raw_decisions: list[dict[str, Any]] = []
    if probe_pairs:
        ip_list_ps = ",".join(f"'{ip}'" for _, ip in probe_pairs)
        ps_find = (
            f"@({ip_list_ps}) | ForEach-Object {{ "
            "$ip = $_; "
            "$r = Find-NetRoute -RemoteIPAddress $ip -ErrorAction SilentlyContinue | Select-Object -Last 1; "
            "if ($r) { [PSCustomObject]@{ "
            "probe_ip=$ip; DestinationPrefix=$r.DestinationPrefix; "
            "InterfaceAlias=$r.InterfaceAlias; InterfaceIndex=$r.InterfaceIndex; "
            "NextHop=$r.NextHop; RouteMetric=$r.RouteMetric } } "
            "} | ConvertTo-Json -Compress"
        )
        _, raw_decisions, _ = run_ps_json(
            ctx.logger,
            ps_find,
            timeout=ctx.config.ps_timeout,
            expect_list=True,
        )

    tun_indexes = {n.get("ifIndex") for n in ctx.tun_interfaces if isinstance(n, dict) and n.get("ifIndex") is not None}
    report = evaluate_route_bypass_probes(
        state,
        probe_pairs,
        raw_decisions if isinstance(raw_decisions, list) else [],
        tun_indexes=tun_indexes,
        adapters=ctx.all_adapters,
    )
    for item in report["probes"]:
        ctx.logger.debug(
            "  物理路由旁路探测 [%s -> %s]: 命中前缀=%s -> 网卡=%s (ifIndex=%s, 物理=%s, TUN=%s)",
            item["cidr"],
            item["probe_ip"],
            item["destination_prefix"] or "-",
            item["interface_alias"] or "<未知>",
            item["interface_index"],
            item["via_physical"],
            item["via_tun"],
        )
    return report


def format_route_bypass_summary(route_bypass: dict[str, Any] | None) -> str:
    """生成模块 7 摘要日志中的物理路由旁路紧凑状态串。"""
    if not route_bypass or not route_bypass.get("configured"):
        return "物理路由旁路=未配置"
    apps = ",".join(str(a) for a in (route_bypass.get("enabled_apps") or []))
    probed = int(route_bypass.get("probed_count") or 0)
    phys = int(route_bypass.get("physical_hits") or 0)
    tun_hits = int(route_bypass.get("tun_hits") or 0)
    if route_bypass.get("effective") is True:
        return f"物理路由旁路=生效(模板={apps}, 命中={phys}/{probed})"
    if tun_hits > 0:
        return f"物理路由旁路=失效/落入TUN(模板={apps}, 物理命中={phys}/{probed}, TUN命中={tun_hits})"
    return f"物理路由旁路=待同步(模板={apps}, 命中={phys}/{probed})"


def parse_scheduled_task_info(raw: Any, task_name: str = "NetGuardKit-Route-Bypass") -> dict[str, Any]:
    """将 Get-ScheduledTask + Get-ScheduledTaskInfo 返回对象归一化为结构化状态。"""
    if not isinstance(raw, dict) or not raw.get("installed"):
        return {
            "installed": False,
            "name": task_name,
            "state": None,
            "run_level": None,
            "last_run_time": None,
            "last_task_result": None,
            "never_run": False,
        }
    last_run_str = str(raw.get("last_run_time") or "").strip() or None
    raw_result = raw.get("last_task_result")
    last_result: int | None
    try:
        last_result = int(raw_result) if raw_result is not None else None
    except (TypeError, ValueError):
        last_result = None
    year_sentinel = False
    if last_run_str and len(last_run_str) >= 4 and last_run_str[:4].isdigit():
        year_sentinel = int(last_run_str[:4]) < 2000
    # 267011 = 0x41303 SCHED_S_TASK_HAS_NOT_RUN
    never_run = bool(year_sentinel or last_result == 267011)
    return {
        "installed": True,
        "name": str(raw.get("name") or task_name),
        "state": str(raw.get("state") or "") or None,
        "run_level": str(raw.get("run_level") or "") or None,
        "last_run_time": None if never_run else last_run_str,
        "last_task_result": last_result,
        "never_run": never_run,
    }


def probe_route_bypass_task_status(
    ctx: CheckContext,
    task_name: str = "NetGuardKit-Route-Bypass",
) -> dict[str, Any]:
    """只读查询 NetGuardKit-Route-Bypass 开机计划任务的状态与最近执行结果。"""
    escaped = task_name.replace("'", "''")
    ps = (
        f"$t = Get-ScheduledTask -TaskName '{escaped}' -ErrorAction SilentlyContinue; "
        "if (-not $t) { "
        "[PSCustomObject]@{ installed=$false } | ConvertTo-Json -Compress "
        "} else { "
        "$i = Get-ScheduledTaskInfo -TaskName $t.TaskName -ErrorAction SilentlyContinue; "
        "$lr = if ($i -and $i.LastRunTime) { $i.LastRunTime.ToString('yyyy-MM-dd HH:mm:ss') } else { $null }; "
        "$res = if ($i) { [int64]$i.LastTaskResult } else { $null }; "
        "[PSCustomObject]@{ installed=$true; name=$t.TaskName; state=[string]$t.State; "
        "run_level=[string]$t.Principal.RunLevel; last_run_time=$lr; last_task_result=$res } | ConvertTo-Json -Compress "
        "}"
    )
    ok, data, err = run_ps_json(ctx.logger, ps, timeout=ctx.config.ps_timeout, expect_list=False)
    info = parse_scheduled_task_info(data if ok else None, task_name=task_name)
    if not ok and err:
        info["error"] = err
    return info


def probe_lol_logs_coverage_readonly(
    ctx: CheckContext,
    enabled_apps: list[str] | None = None,
) -> dict[str, Any]:
    """松耦合动态复用 route_bypass.py 的纯本地 LOL GameLogs 只读覆盖率扫描（不做 DNS 探测）。"""
    try:
        import route_bypass  # type: ignore[import-not-found]
    except Exception as exc:
        return {"available": False, "reason": f"未找到 route_bypass.py ({type(exc).__name__})"}

    try:
        logs_dirs = route_bypass.discover_lol_logs_dirs()
    except Exception as exc:
        return {"available": False, "reason": f"定位 LOL 日志目录失败 ({type(exc).__name__})"}
    if not logs_dirs:
        return {"available": False, "reason": "未检测到本机 LOL GameLogs 目录"}

    try:
        registry = route_bypass.load_bypass_registry()
        app_id = "lol-cn" if "lol-cn" in registry else (enabled_apps[0] if enabled_apps and enabled_apps[0] in registry else "")
        tpl = registry.get(app_id)
        if tpl is None:
            return {"available": False, "reason": "未在 direct_apps.json 中找到含 bypass_cidrs 的模板"}
        rep = route_bypass.probe_lol_logs(
            logs_dirs[0],
            tpl.bypass_cidrs,
            probe_domains=(),
            enable_dns_probe=False,
        )
    except Exception as exc:
        ctx.logger.debug("LOL 日志覆盖率只读扫描失败: %s", exc)
        return {"available": False, "reason": f"扫描失败: {type(exc).__name__}: {exc}"}

    return {
        "available": True,
        "app_id": tpl.id,
        "logs_dir": rep.get("logs_dir"),
        "files_scanned": int(rep.get("files_scanned") or 0),
        "public_ip_count": int(rep.get("public_ip_count") or 0),
        "covered_ip_count": int(rep.get("covered_ip_count") or 0),
        "uncovered_ip_count": int(rep.get("uncovered_ip_count") or 0),
        "ip_coverage_pct": float(rep.get("ip_coverage_pct") or 100.0),
        "uncovered_ips": [str(x.get("ip")) for x in (rep.get("uncovered_ips") or []) if isinstance(x, dict)][:10],
        "recommended_cidrs": [str(x.get("cidr")) for x in (rep.get("recommended_cidrs") or []) if isinstance(x, dict)][:10],
    }


def evaluate_udp_stability_guard(
    *,
    cfw_tun: dict[str, Any],
    degraded_nics: list[dict[str, Any]],
    udp_global: dict[str, Any],
    smhnr: dict[str, Any],
    port_exhaustion: dict[str, Any],
    drivers_analysis: dict[str, Any],
    route_bypass: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str], list[Recommendation]]:
    """对 UDP 与系统稳定性护栏（含物理路由旁路）只读采集结果进行纯逻辑评估。"""
    warnings: list[str] = []
    recs: list[Recommendation] = []

    if cfw_tun.get("overwrite_risk"):
        warnings.append("CFW 开启 isTunEnabled=true 且无 tunSettings（重启可能覆写 Profile 的 DNS/TUN）")
        recs.append(
            Recommendation(
                "cfw_tun_overwrite",
                "检测到 Clash for Windows GUI 开启了 isTunEnabled=true 但未配置 tunSettings，重启 CFW 时可能覆写 Profile 的 dns/tun 段；建议关闭 CFW GUI 的 TUN Mode 开关改由 Profile 托管，或配置一致的 tunSettings。",
                2,
            )
        )

    if degraded_nics:
        nic_desc = ", ".join(f"{n['name']}({n['link_speed']})" for n in degraded_nics)
        warnings.append(f"活跃千兆/2.5GbE 物理有线网卡降速: {nic_desc}")
        recs.append(
            Recommendation(
                "nic_link_degraded",
                f"检测到千兆/2.5GbE 有线网卡当前协商速率异常降至 <=100 Mbps ({nic_desc})，易引发游戏/下载抖动与吞吐受限；请检查网线(建议 Cat5e/Cat6)、水晶头接触与路由器千兆口，并可用 tune_udp_gaming.py 关闭 GigaLite/节能属性。",
                2,
            )
        )

    uro = udp_global.get("uro")
    uso = udp_global.get("uso")
    enabled_offloads = [k.upper() for k, v in (("uro", uro), ("uso", uso)) if v == "enabled"]
    if enabled_offloads:
        warnings.append(f"Win11 全局 UDP 卸载开启 ({'/'.join(enabled_offloads)})")
        recs.append(
            Recommendation(
                "udp_offload_enabled",
                f"Windows 全局 UDP {'/'.join(enabled_offloads)} 处于 enabled 状态，与 TUN/WFP 驱动叠加时易引发游戏 UDP 掉包或高抖动；可运行 tune_udp_gaming.py --dry-run 预览并 --apply --only udp_stack 一键可逆关闭。",
                2,
            )
        )

    if smhnr.get("current_value") != 1:
        warnings.append("Windows SMHNR 未禁用（TUN DNS 超时可能瞬间漏向物理网卡运营商 DNS）")
        recs.append(
            Recommendation(
                "smhnr_enabled",
                "未设置 DisableSmartNameResolution=1（Windows SMHNR 仍开启），TUN DNS 偶发超时时系统会并发向物理网卡运营商 DNS 发起查询导致污染/泄露；可运行 tune_udp_gaming.py --apply --only smhnr 一键可逆加固。",
                2,
            )
        )

    pe_total = int(port_exhaustion.get("total") or 0)
    if pe_total > 0:
        warnings.append(
            f"近 7 天发生 {pe_total} 次 Tcpip 短端口耗尽 (4231={port_exhaustion.get('count_4231', 0)}, 4266={port_exhaustion.get('count_4266', 0)})"
        )
        recs.append(
            Recommendation(
                "tcpip_port_exhaustion",
                f"近 7 天系统日志记录 {pe_total} 次 Tcpip 4231/4266 全局短端口耗尽，会导致新连接与 UDP/DNS 请求随机失败；建议排查高并发客户端/代理回环并结合 tune_udp_gaming.py 清理冲突 WFP 驱动与重复代理自启。",
                2,
            )
        )

    detected_drivers = drivers_analysis.get("detected_drivers") or []
    active_zombies = [
        d for d in detected_drivers if d.get("is_zombie") and d.get("start") != 4
    ]
    resident_wfp = [
        d for d in detected_drivers if not d.get("is_zombie") and d.get("start") in (0, 1, 2)
    ]
    if active_zombies:
        z_names = ", ".join(f"{d['service']}(Start={d.get('start')})" for d in active_zombies)
        warnings.append(f"存在主程序已缺失的僵尸加速器 WFP 驱动 ({z_names})")
        recs.append(
            Recommendation(
                "wfp_zombie_driver",
                f"检测到僵尸第三方加速器内核驱动 ({z_names}，关联主程序/服务已丢失)，常驻内核 WFP 易干扰游戏 UDP 与短端口；可运行 tune_udp_gaming.py --dry-run --only drivers 预览并 --apply 安全设为 Disabled（不删文件，可 --restore）。",
                2,
            )
        )
    if resident_wfp:
        r_names = ", ".join(f"{d['service']}(Start={d.get('start')})" for d in resident_wfp)
        warnings.append(f"存在开机常驻的第三方加速器 WFP 驱动 ({r_names})")
        recs.append(
            Recommendation(
                "wfp_resident_driver",
                f"检测到常驻启动的第三方加速器 WFP 内核驱动 ({r_names})，不开加速器时仍常驻网络协议栈；如需保留软件按需使用，可运行 tune_udp_gaming.py --only drivers --manual-services {','.join(d['service'] for d in resident_wfp)} --dry-run。",
                1,
            )
        )

    rb = route_bypass if isinstance(route_bypass, dict) else _empty_route_bypass_report()
    if rb.get("configured"):
        apps_str = ", ".join(str(a) for a in (rb.get("enabled_apps") or []))
        probed_count = int(rb.get("probed_count") or 0)
        tun_hits = int(rb.get("tun_hits") or 0)
        managed_cnt = int(rb.get("managed_cidr_count") or 0)
        if tun_hits > 0:
            tun_samples = [
                f"{p.get('probe_ip')}->{p.get('interface_alias')}"
                for p in (rb.get("probes") or [])
                if p.get("via_tun")
            ][:3]
            sample_txt = f" ({', '.join(tun_samples)})" if tun_samples else ""
            warnings.append(
                f"物理路由旁路已启用模板({apps_str})，但 {tun_hits}/{probed_count} 条受管网段代表 IP 仍落入 Clash TUN"
            )
            recs.append(
                Recommendation(
                    "route_bypass_inactive",
                    f"物理路由旁路已启用模板 ({apps_str})，但实测代表 IP 仍落入 Clash TUN{sample_txt}（非持久 ActiveStore 路由在重启或切网后会失效）；请运行 route_bypass.py --sync 重新同步下发物理旁路路由。",
                    2,
                )
            )
        elif managed_cnt == 0:
            warnings.append(f"物理路由旁路已启用模板({apps_str})，但当前无受管 CIDR 路由记录")
            recs.append(
                Recommendation(
                    "route_bypass_inactive",
                    f"物理路由旁路状态文件显示已启用模板 ({apps_str})，但尚未记录受管 CIDR；请运行 route_bypass.py --sync 重新同步下发物理旁路路由。",
                    2,
                )
            )

        task_info = rb.get("scheduled_task")
        if isinstance(task_info, dict):
            if not task_info.get("installed"):
                warnings.append("物理路由旁路开机自动同步计划任务未安装")
                recs.append(
                    Recommendation(
                        "route_bypass_task_missing",
                        "未检测到 NetGuardKit-Route-Bypass 开机计划任务（重启后非持久路由会清空）；可运行 route_bypass.py --install-task 安装登录自动同步任务。",
                        2,
                    )
                )
            elif not task_info.get("never_run"):
                last_rc = task_info.get("last_task_result")
                # 0=成功，267009=0x41301 正在运行中
                if last_rc not in (None, 0, 267009):
                    warnings.append(f"物理路由旁路计划任务上次运行返回异常码 ({last_rc})")
                    recs.append(
                        Recommendation(
                            "route_bypass_task_failed",
                            f"开机计划任务 {task_info.get('name')} 上次执行返回码为 {last_rc}（运行时间 {task_info.get('last_run_time') or '未知'}）；建议手动运行 route_bypass.py --sync 排查。",
                            2,
                        )
                    )

        lol_probe = rb.get("lol_logs_probe")
        if isinstance(lol_probe, dict) and lol_probe.get("available"):
            uncov_cnt = int(lol_probe.get("uncovered_ip_count") or 0)
            if uncov_cnt > 0:
                rec_cidrs = ", ".join(lol_probe.get("recommended_cidrs") or [])
                warnings.append(f"LOL 历史对局日志发现 {uncov_cnt} 个未覆盖机房 IP" + (f" (建议 {rec_cidrs})" if rec_cidrs else ""))
                recs.append(
                    Recommendation(
                        "route_bypass_uncovered_ips",
                        f"LOL 历史对局日志发现 {uncov_cnt} 个未纳入 bypass_cidrs 的公网机房 IP；请运行 route_bypass.py --probe-lol-logs 复核并补充到 direct_apps.json。",
                        1,
                    )
                )

    details = {
        "cfw_tun_overwrite": cfw_tun,
        "degraded_wired_nics": degraded_nics,
        "udp_global": {"uro": uro, "uso": uso},
        "smhnr": {
            "disabled": smhnr.get("current_value") == 1,
            "current_value": smhnr.get("current_value"),
        },
        "tcpip_port_exhaustion_7d": port_exhaustion,
        "wfp_accelerator_drivers": detected_drivers,
        "route_bypass": rb,
    }
    return details, warnings, recs


def collect_udp_stability_guard(
    ctx: CheckContext,
) -> tuple[dict[str, Any], list[str], list[Recommendation]]:
    """采集 UDP 与系统稳定性护栏（含物理路由旁路）只读数据（绝不修改系统、绝不泄露敏感信息）。"""
    log = ctx.logger
    cfw_tun = inspect_cfw_tun_overwrite_risk()

    adapters = ctx.all_adapters
    if not adapters:
        ps_nic = (
            "Get-NetAdapter | Select-Object Name,InterfaceDescription,Status,ifIndex,LinkSpeed,MediaType,PhysicalMediaType,PnPDeviceID "
            "| ConvertTo-Json -Compress"
        )
        _, adapters, _ = run_ps_json(log, ps_nic, timeout=ctx.config.ps_timeout, expect_list=True)
    degraded_nics = detect_degraded_wired_nics(adapters)

    udp_global = tune_udp_gaming.probe_udp_stack()
    smhnr = tune_udp_gaming.probe_smhnr()

    ps_ev = (
        "$start = (Get-Date).AddDays(-7); "
        "$ev = Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Tcpip'; Id=@(4231,4266); StartTime=$start} -ErrorAction SilentlyContinue; "
        "if ($ev) { $ev | Group-Object Id | ForEach-Object { [PSCustomObject]@{ Id=[int]$_.Name; Count=$_.Count } } | ConvertTo-Json -Compress } "
        "else { '[]' }"
    )
    _, ev_rows, _ = run_ps_json(log, ps_ev, timeout=ctx.config.ps_timeout, expect_list=True)
    port_exhaustion = summarize_tcpip_port_exhaustion(ev_rows if isinstance(ev_rows, list) else [])

    drivers_analysis = tune_udp_gaming.probe_drivers_group()
    if ctx.config.bypass_full:
        route_bypass = probe_route_bypass_status(ctx, max_probes=None)
        if route_bypass.get("configured"):
            route_bypass["scheduled_task"] = probe_route_bypass_task_status(ctx)
            route_bypass["lol_logs_probe"] = probe_lol_logs_coverage_readonly(
                ctx,
                enabled_apps=list(route_bypass.get("enabled_apps") or []),
            )
    else:
        route_bypass = probe_route_bypass_status(ctx)
    return evaluate_udp_stability_guard(
        cfw_tun=cfw_tun,
        degraded_nics=degraded_nics,
        udp_global=udp_global,
        smhnr=smhnr,
        port_exhaustion=port_exhaustion,
        drivers_analysis=drivers_analysis,
        route_bypass=route_bypass,
    )


def check_risk_and_split_guard(ctx: CheckContext) -> CheckResult:
    """模块 7：只读审计 Clash DNS/分流防泄露护栏与设备时区/语言一致性。"""
    log = ctx.logger
    log.info("=" * 72)
    log.info("[模块 7/7] 审计 Clash 分流/防泄露规则与设备地区一致性（纯只读脱敏）")

    warnings: list[str] = []
    recs: list[Recommendation] = []
    clash_audit: dict[str, Any] = {"checked": False}

    clash_dir = Path.home() / ".config" / "clash"
    profile = fix_clash_dns_tun.find_active_profile(clash_dir) if clash_dir.exists() else None
    if profile and profile.exists():
        text = profile.read_text(encoding="utf-8", errors="replace")
        clash_audit = audit_clash_profile_text(text)
        clash_audit["checked"] = True
        clash_audit["profile_name"] = profile.name

        log.info(
            "  活跃配置 %s | nameserver=%s | 域名节点防死锁覆盖=%d/%d | 国内直连DNS分流=%d(缺%d) | 缺失no-resolve=%d | GEOIP后域名规则=%d | Claude专属规则=%s",
            profile.name,
            clash_audit["nameservers"] or "无",
            clash_audit["covered_policy_count"],
            clash_audit["domain_proxy_count"],
            clash_audit["cn_direct_policy_count"],
            clash_audit["missing_cn_direct_policy_count"],
            clash_audit["ip_rules_missing_no_resolve"],
            clash_audit["domains_after_geoip_cn"],
            "有" if clash_audit["has_claude_rule"] else "无",
        )

        if clash_audit["domestic_nameservers"]:
            warnings.append(f"dns.nameserver 含国内直连 DNS ({', '.join(clash_audit['domestic_nameservers'])})")
            recs.append(
                Recommendation(
                    "dns_upstream_leak",
                    "Clash dns.nameserver 存在国内直连 DNS，规则触发本地解析时将泄露真实查询；建议配合 proxy_dns_relay.py 与 fix_clash_dns_tun.py --relay 127.0.0.1:1054 修复。",
                    3,
                )
            )

        relay_ok_map: dict[str, bool] = {}
        for r_addr in clash_audit["uses_local_relay"]:
            clean_addr = r_addr.replace("udp://", "").replace("UDP://", "")
            rhost, rport_s = clean_addr.rsplit(":", 1)
            ok, ms, info = fix_clash_dns_tun.probe_dns_relay(rhost, int(rport_s), timeout=3.0)
            relay_ok_map[clean_addr] = ok
            if ok:
                log.info("  本地 DNS 中继探活 (%s): 正常 (%.1f ms, %s)", clean_addr, ms, info)
            else:
                warnings.append(f"本地 DNS 中继 {clean_addr} 无响应")
                recs.append(
                    Recommendation(
                        "dns_relay_down",
                        f"Clash 配置引用了本地 DNS 中继 {clean_addr}，但当前探活失败 ({info})；请运行 proxy_dns_relay.py 或 startup_dns_guard.py --run 拉起中继。",
                        3,
                    )
                )
        clash_audit["relay_probe"] = relay_ok_map

        if clash_audit["missing_policy_count"] > 0 and clash_audit["uses_local_relay"]:
            warnings.append(f"{clash_audit['missing_policy_count']} 个域名节点缺防死锁 nameserver-policy")
            recs.append(
                Recommendation(
                    "dns_deadlock_risk",
                    f"检测到 {clash_audit['missing_policy_count']} 个域名形式代理节点未纳入 dns.nameserver-policy，切换至这些节点时可能触发 DNS 死锁；请重跑 startup_dns_guard.py --run 或 fix_clash_dns_tun.py --relay。",
                    2,
                )
            )

        if clash_audit["sensitive_policy_hits"]:
            hits = ", ".join(clash_audit["sensitive_policy_hits"])
            warnings.append(f"nameserver-policy 误入海外敏感域名 ({hits})")
            recs.append(
                Recommendation(
                    "sensitive_policy_leak",
                    f"dns.nameserver-policy 把海外敏感域名 ({hits}) 交给国内 DNS 解析，将造成 DNS 泄露；请移除这些条目，或重跑 fix_clash_dns_tun.py --relay 127.0.0.1:1054 重新生成。",
                    3,
                )
            )

        if clash_audit["missing_cn_direct_policy_count"] > 0:
            samples = ", ".join(clash_audit["missing_cn_direct_samples"]) or "规则直连域名"
            warnings.append(
                f"{clash_audit['missing_cn_direct_policy_count']} 个国内直连域名未分流到国内 DNS (如 {samples})"
            )
            recs.append(
                Recommendation(
                    "cn_direct_dns_missing",
                    "使用本地代理 DoH 中继时，国内直连域名（如 B 站/百度）若未进入 nameserver-policy，会被海外 DoH 解析成港日韩 CDN，直连时超时/302 跳国际版或被 GEOIP,CN 误判走代理；请重跑 startup_dns_guard.py --run 或 fix_clash_dns_tun.py --relay 127.0.0.1:1054。",
                    2,
                )
            )

        if clash_audit["domains_after_geoip_cn"] > 0 or clash_audit["ip_rules_missing_no_resolve"] > 0:
            warnings.append(
                f"规则含 DNS 触发隐患(缺失no-resolve={clash_audit['ip_rules_missing_no_resolve']}, GEOIP,CN后域名={clash_audit['domains_after_geoip_cn']})"
            )
            recs.append(
                Recommendation(
                    "rules_no_resolve",
                    "Clash 规则中存在未加 no-resolve 的 IP-CIDR 或排在域名规则前面的 GEOIP,CN，会提前触发本地解析并拖慢连接；建议运行 startup_dns_guard.py --run 自动优化。",
                    2,
                )
            )

        if not clash_audit["has_claude_rule"]:
            warnings.append("缺少 Claude/Anthropic 专属分流规则")
            recs.append(
                Recommendation(
                    "claude_split_rule",
                    "未发现 claude.ai / anthropic.com 专属分流规则，目前依赖兜底 MATCH 规则；切换主策略组时可能误走香港/大陆节点，建议按需单独锁定支持地区节点。",
                    1,
                )
            )
    else:
        log.info("  未发现本地 Clash 活跃配置，跳过规则审计")

    # 设备时区与语言一致性检查（只读温和提示）
    ps_env = (
        "$tz = Get-TimeZone; "
        "[PSCustomObject]@{ TzId=$tz.Id; UtcOffset=$tz.BaseUtcOffset.TotalHours; "
        "Culture=(Get-Culture).Name; Home=(Get-WinHomeLocation).HomeLocation } | ConvertTo-Json -Compress"
    )
    ok_env, env_info, _ = run_ps_json(log, ps_env, timeout=ctx.config.ps_timeout, expect_list=False)
    exit_cc = (
        ctx.egress_countries.get("cloudflare")
        or ctx.egress_countries.get("google_geo")
        or ""
    )
    tz_res: dict[str, Any] = {"checked": False, "consistent": True}
    if ok_env and isinstance(env_info, dict) and env_info.get("TzId"):
        tz_res = check_timezone_consistency(env_info.get("UtcOffset"), exit_cc)
        tz_res["tz_id"] = env_info.get("TzId")
        tz_res["culture"] = env_info.get("Culture")
        tz_res["home_location"] = env_info.get("Home")
        log.info(
            "  设备地区信息: TZ=%s (UTC%+.1f) | Culture=%s | Home=%s | 出口国家=%s",
            tz_res["tz_id"],
            float(env_info.get("UtcOffset") or 0.0),
            tz_res["culture"],
            tz_res["home_location"],
            exit_cc or "未知",
        )
        if tz_res.get("checked") and not tz_res.get("consistent"):
            lo, hi = tz_res["expected_utc_range"]
            rng_txt = f"UTC{lo:+.0f}" if lo == hi else f"UTC{lo:+.0f}~{hi:+.0f}"
            warnings.append(f"设备时区(UTC{float(env_info['UtcOffset']):+.0f})与出口国家({exit_cc}, {rng_txt})不一致")
            recs.append(
                Recommendation(
                    "tz_mismatch",
                    f"设备时区 {tz_res['tz_id']} 与出口地区 {exit_cc} 不一致，部分高风控平台（如 Claude/Google）会降低浏览器信誉分；电脑版可预览 toggle_timezone.py --set {exit_cc} --dry-run（支持 --restore 一键恢复），手机版可运行 toggle_timezone.py --mobile 查看 iOS/Android 切换与恢复步骤。",
                    1,
                )
            )

    # 浏览器 Accept-Languages 与出口国家一致性只读检查（不修改浏览器配置）
    browser_lang_audit: list[dict[str, Any]] = []
    expected_lang_list = toggle_browser_lang.COUNTRY_LANG_PRESETS.get(exit_cc.upper(), "") if exit_cc else ""
    expected_primary = toggle_browser_lang.primary_lang_tag(expected_lang_list)
    for prof in toggle_browser_lang.discover_browser_profiles("all"):
        acc = prof["accept_languages"]
        cur_primary = toggle_browser_lang.primary_lang_tag(acc)
        matched = (not expected_primary) or (cur_primary == expected_primary)
        browser_lang_audit.append({
            "browser": prof["browser"],
            "profile": prof["profile"],
            "accept_languages": acc,
            "primary_lang": cur_primary,
            "expected_primary": expected_primary,
            "consistent": matched,
        })
        log.info(
            "  浏览器语言 [%s/%s]: %s | 预期首选=%s (%s)",
            prof["browser"],
            prof["profile"],
            acc or "<未设置>",
            expected_primary or "-",
            "一致" if matched else "不一致",
        )
        if not matched:
            warnings.append(f"{prof['browser']}({prof['profile']}) 首选语言({cur_primary or '无'})与出口({exit_cc}, 预期 {expected_primary})不一致")
            recs.append(
                Recommendation(
                    "browser_lang_mismatch",
                    f"检测到 {prof['browser']}({prof['profile']}) 的 Accept-Languages 首选为 {cur_primary or '无'}，与出口地区 {exit_cc}（常见为 {expected_primary}）不一致；可运行 toggle_browser_lang.py --set {exit_cc} --dry-run（退出浏览器后生效，支持 --restore 一键恢复）或 --mobile 查看手机端步骤。",
                    1,
                )
            )

    # UDP 与系统稳定性护栏（纯只读：CFW 覆写雷区 / 网卡降速 / URO-USO / SMHNR / 短端口耗尽 / WFP 加速器驱动 / 物理路由旁路）
    udp_guard_details, udp_warnings, udp_recs = collect_udp_stability_guard(ctx)
    rb_summary = format_route_bypass_summary(udp_guard_details.get("route_bypass"))
    log.info(
        "  UDP/系统稳定性护栏: URO=%s, USO=%s | SMHNR禁用=%s | 近7天短端口耗尽=%d | 降速有线网卡=%d | 加速器WFP驱动=%d | CFW覆写风险=%s | %s",
        udp_guard_details["udp_global"].get("uro") or "未知",
        udp_guard_details["udp_global"].get("uso") or "未知",
        "是" if udp_guard_details["smhnr"].get("disabled") else "否",
        udp_guard_details["tcpip_port_exhaustion_7d"].get("total", 0),
        len(udp_guard_details["degraded_wired_nics"]),
        len(udp_guard_details["wfp_accelerator_drivers"]),
        "是" if udp_guard_details["cfw_tun_overwrite"].get("overwrite_risk") else "否",
        rb_summary,
    )
    if ctx.config.bypass_full:
        rb = udp_guard_details.get("route_bypass") or {}
        if rb.get("configured"):
            bad_probes = [
                f"{p.get('cidr')}->{p.get('interface_alias') or '?'}"
                for p in (rb.get("probes") or [])
                if not p.get("via_physical")
            ]
            log.info(
                "  [--bypass-full] 全量受管 CIDR 核验: 物理命中 %d/%d (TUN=%d, 未知=%d)%s",
                int(rb.get("physical_hits") or 0),
                int(rb.get("probed_count") or 0),
                int(rb.get("tun_hits") or 0),
                int(rb.get("unknown_hits") or 0),
                f" | 未命中={', '.join(bad_probes)}" if bad_probes else "",
            )
            task_info = rb.get("scheduled_task") or {}
            if task_info.get("installed"):
                if task_info.get("never_run"):
                    task_run_txt = "尚未触发过（下次登录生效）"
                else:
                    task_run_txt = f"上次运行={task_info.get('last_run_time') or '-'} (rc={task_info.get('last_task_result')})"
                log.info(
                    "  [--bypass-full] 开机计划任务 %s: 状态=%s | 权限=%s | %s",
                    task_info.get("name"),
                    task_info.get("state") or "-",
                    task_info.get("run_level") or "-",
                    task_run_txt,
                )
            else:
                log.info("  [--bypass-full] 开机计划任务 %s: 未安装", task_info.get("name") or "NetGuardKit-Route-Bypass")
            lol_probe = rb.get("lol_logs_probe") or {}
            if lol_probe.get("available"):
                log.info(
                    "  [--bypass-full] LOL 日志覆盖率 (%d 文件): 公网IP=%d | 已覆盖=%d (%.1f%%) | 未覆盖=%d%s",
                    int(lol_probe.get("files_scanned") or 0),
                    int(lol_probe.get("public_ip_count") or 0),
                    int(lol_probe.get("covered_ip_count") or 0),
                    float(lol_probe.get("ip_coverage_pct") or 100.0),
                    int(lol_probe.get("uncovered_ip_count") or 0),
                    f" ({', '.join(lol_probe.get('recommended_cidrs') or [])})" if lol_probe.get("uncovered_ip_count") else "",
                )
            else:
                log.info("  [--bypass-full] LOL 日志覆盖率: 跳过 (%s)", lol_probe.get("reason") or "不可用")
        else:
            log.info("  [--bypass-full] 物理路由旁路未配置（无启用的受管模板）")
    warnings.extend(udp_warnings)
    recs.extend(udp_recs)

    status = "WARN" if warnings else "PASS"
    summary = "; ".join(warnings) if warnings else "Clash 分流/防泄露配置健康且设备时区、浏览器语言、UDP/系统护栏均正常"
    return CheckResult(
        category="风控护栏与规则审计",
        status=status,
        summary=summary,
        details={
            "clash_audit": clash_audit,
            "device_locale": tz_res,
            "browser_languages": browser_lang_audit,
            "udp_stability_guard": udp_guard_details,
        },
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
    check_risk_and_split_guard,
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
    parser.add_argument(
        "--bypass-full",
        action="store_true",
        help="深度检查物理路由旁路：核验全部受管 CIDR、开机计划任务运行记录与 LOL 日志未覆盖 IP（默认关闭）",
    )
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
        bypass_full=args.bypass_full,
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
