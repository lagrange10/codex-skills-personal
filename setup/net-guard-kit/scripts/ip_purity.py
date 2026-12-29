"""当前代理节点 / 指定公网 IPv4 的纯净度评估模块与独立 CLI 工具（仅使用 Python 3.10+ 标准库）。

核心评估维度：
1. 多源信誉与网络属性（ipinfo.io/widget/demo、proxycheck.io、ip-api.com、ip2location.io）：
   识别住宅 ISP / 移动网络 / 商业宽带 / 机房 Hosting / 租用 ISP 段、VPN/Proxy/Tor/Relay 标记与风险分。
2. 原生 IP vs 跨区广播/租用 IP 判定（IANA RDAP 官方注册机构）：
   通过实际所属 RIR（APNIC/ARIN/RIPE/LACNIC/AFRINIC）与 RDAP 注册国家码比对定位国家，识别跨区广播租用 IP。
3. 6 大有效 DNSBL 黑名单实时核查（经 Cloudflare DoH，彻底避开本机 Fake-IP 干扰）：
   bl.spamcop.net、b.barracudacentral.org、dnsbl-1.uceprotect.net、dnsbl.dronebl.org、all.s5h.net、psbl.surriel.com。
4. PTR 反向 DNS 记录与 Google 搜索实时风控/验证码信号探测（检测当前出口是否触发 429 / sorry captcha）。
5. 透明可解释的 0~100 分制评分与扣分明细、风险护栏及改进建议。

安全只读：绝不读取或输出任何代理客户端密钥、订阅链接或节点密码。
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
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


# ============================================================================
# 1. 常量与映射表
# ============================================================================

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# 均经 RFC 5782 (127.0.0.2) 在 Cloudflare DoH 下实测有效的 DNSBL 列表
# 刻意排除会拒绝公共解析器（返回 127.255.255.254）的 zen.spamhaus.org 与 cbl.abuseat.org
DNSBL_PROVIDERS: tuple[str, ...] = (
    "bl.spamcop.net",
    "b.barracudacentral.org",
    "dnsbl-1.uceprotect.net",
    "dnsbl.dronebl.org",
    "all.s5h.net",
    "psbl.surriel.com",
    "dnsbl.spfbl.net",
)

# 严风控 AI 服务（如 Claude/Anthropic）常见不支持地区，用于底层注册/abuse 归属提示
RESTRICTED_OWNER_REGIONS: set[str] = {"CN", "HK", "MO"}

# 常见租用/转租 IP 段名称关键词
RENTED_BLOCK_KEYWORDS: tuple[str, ...] = ("rent", "lease", "leased", "rental")

# 常见国家/地区码 -> 预期所属 RIR 映射（用于辅助识别跨区广播/租用 IP）
COUNTRY_TO_EXPECTED_RIR: dict[str, str] = {
    # APNIC (亚太)
    "JP": "APNIC", "SG": "APNIC", "HK": "APNIC", "TW": "APNIC", "MO": "APNIC",
    "KR": "APNIC", "CN": "APNIC", "AU": "APNIC", "NZ": "APNIC", "IN": "APNIC",
    "MY": "APNIC", "TH": "APNIC", "VN": "APNIC", "ID": "APNIC", "PH": "APNIC",
    "PK": "APNIC", "BD": "APNIC", "LK": "APNIC", "NP": "APNIC", "KH": "APNIC",
    "MM": "APNIC", "LA": "APNIC", "MN": "APNIC", "BN": "APNIC",
    # ARIN (北美及部分加勒比地区)
    "US": "ARIN", "CA": "ARIN", "PR": "ARIN", "BM": "ARIN", "BS": "ARIN",
    "JM": "ARIN", "KY": "ARIN",
    # RIPE NCC (欧洲、中东、中亚、俄罗斯)
    "GB": "RIPE", "DE": "RIPE", "FR": "RIPE", "NL": "RIPE", "IT": "RIPE",
    "ES": "RIPE", "PT": "RIPE", "CH": "RIPE", "AT": "RIPE", "BE": "RIPE",
    "SE": "RIPE", "NO": "RIPE", "FI": "RIPE", "DK": "RIPE", "IE": "RIPE",
    "PL": "RIPE", "CZ": "RIPE", "HU": "RIPE", "RO": "RIPE", "BG": "RIPE",
    "GR": "RIPE", "TR": "RIPE", "UA": "RIPE", "RU": "RIPE", "BY": "RIPE",
    "LT": "RIPE", "LV": "RIPE", "EE": "RIPE", "SK": "RIPE", "SI": "RIPE",
    "HR": "RIPE", "RS": "RIPE", "MD": "RIPE", "IS": "RIPE", "LU": "RIPE",
    "MT": "RIPE", "CY": "RIPE", "AL": "RIPE", "MK": "RIPE", "BA": "RIPE",
    "IL": "RIPE", "AE": "RIPE", "SA": "RIPE", "QA": "RIPE", "KW": "RIPE",
    "OM": "RIPE", "BH": "RIPE", "JO": "RIPE", "LB": "RIPE", "IQ": "RIPE",
    "IR": "RIPE", "KZ": "RIPE", "UZ": "RIPE", "GE": "RIPE", "AM": "RIPE",
    "AZ": "RIPE",
    # LACNIC (拉美与加勒比)
    "BR": "LACNIC", "MX": "LACNIC", "AR": "LACNIC", "CL": "LACNIC", "CO": "LACNIC",
    "PE": "LACNIC", "VE": "LACNIC", "EC": "LACNIC", "UY": "LACNIC", "PY": "LACNIC",
    "BO": "LACNIC", "CR": "LACNIC", "PA": "LACNIC", "DO": "LACNIC", "GT": "LACNIC",
    # AFRINIC (非洲)
    "ZA": "AFRINIC", "EG": "AFRINIC", "NG": "AFRINIC", "KE": "AFRINIC", "MA": "AFRINIC",
    "TN": "AFRINIC", "DZ": "AFRINIC", "GH": "AFRINIC", "ET": "AFRINIC", "TZ": "AFRINIC",
    "MU": "AFRINIC", "SC": "AFRINIC",
}

RIR_HOST_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("ripe", "RIPE"),
    ("apnic", "APNIC"),
    ("arin", "ARIN"),
    ("lacnic", "LACNIC"),
    ("afrinic", "AFRINIC"),
)


# ============================================================================
# 2. 数据结构
# ============================================================================

@dataclass
class DeductionItem:
    """单条纯净度扣分明细。"""

    reason: str
    points: int  # 负整数，如 -15


@dataclass
class PurityReport:
    """IP 纯净度完整评估报告。"""

    ok: bool
    target_ip: str
    is_current_egress: bool
    status: str  # PASS | WARN | FAIL
    score: int | None
    grade: str  # 极净 (A) | 良好 (B) | 一般 (C) | 偏脏/高危 (D) | 无法评估
    ip_type: str  # 如：原生住宅宽带 (ISP) / 数据中心/机房 IP / 数据中心/机房 IP (租用 ISP 段) / VPN/代理节点 / Tor 出口
    native_status: str  # 原生 IP | 跨区广播/租用 IP | 未知
    native_reason: str
    country: str
    city: str
    asn: str
    as_org: str
    company_name: str
    company_type: str
    rir: str
    rdap_country: str
    rdap_name: str
    ptr_record: str
    proxy_flags: dict[str, Any] = field(default_factory=dict)
    proxycheck_risk: int | None = None
    subnet_devices: int | None = None
    country_votes: dict[str, str] = field(default_factory=dict)
    country_consistent: bool = True
    dnsbl_listed: list[str] = field(default_factory=list)
    dnsbl_clean_count: int = 0
    dnsbl_error_count: int = 0
    dnsbl_details: dict[str, dict[str, Any]] = field(default_factory=dict)
    google_risk: dict[str, Any] = field(default_factory=dict)
    deductions: list[dict[str, Any]] = field(default_factory=list)
    sources_ok: int = 0
    sources_total: int = 4
    source_details: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    recommendations: list[str] = field(default_factory=list)
    ipv6_hint: str = ""
    abuse_country: str = ""
    rdap_registrant_hint: str = ""
    is_rented_block: bool = False
    owner_region_restricted: bool = False
    dynamic_ip_lists: list[str] = field(default_factory=list)
    ipv6_report: dict[str, Any] = field(default_factory=dict)
    error: str = ""


# ============================================================================
# 3. 轻量 HTTP 客户端与本地代理自动发现
# ============================================================================

@dataclass
class _HttpResp:
    ok: bool
    status: int | None
    elapsed_ms: float
    body: str = ""
    final_url: str = ""
    error: str = ""


def _http_get(
    url: str,
    *,
    proxy_url: str | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 8.0,
    max_bytes: int = 262144,
) -> _HttpResp:
    """使用标准库发起 HTTP/HTTPS GET 请求（不读取环境变量，显式控制直连或代理）。"""
    t0 = time.perf_counter()
    proxy_map = {"http": proxy_url, "https": proxy_url} if proxy_url else {}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxy_map))
    req_headers = {"User-Agent": BROWSER_UA}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, method="GET", headers=req_headers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(max_bytes)
            return _HttpResp(
                ok=True,
                status=resp.status,
                elapsed_ms=(time.perf_counter() - t0) * 1000,
                body=raw.decode("utf-8", errors="replace"),
                final_url=resp.geturl(),
            )
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(min(max_bytes, 32768)).decode("utf-8", errors="replace")
        except Exception:
            pass
        return _HttpResp(
            ok=False,
            status=exc.code,
            elapsed_ms=(time.perf_counter() - t0) * 1000,
            body=body,
            final_url=getattr(exc, "url", url) or url,
            error=f"HTTP {exc.code}",
        )
    except (urllib.error.URLError, http.client.HTTPException, ssl.SSLError, TimeoutError, OSError) as exc:
        return _HttpResp(
            ok=False,
            status=None,
            elapsed_ms=(time.perf_counter() - t0) * 1000,
            error=f"{type(exc).__name__}: {exc}",
        )


def _is_public_ipv4(ip_str: str) -> str | None:
    """校验并返回合法公网 IPv4 字符串，否则返回 None。"""
    try:
        addr = ipaddress.ip_address(ip_str.strip())
        if addr.version == 4 and addr.is_global:
            return str(addr)
    except ValueError:
        pass
    return None


def _validate_public_ip(ip_str: str) -> tuple[str | None, int | None]:
    """校验合法公网 IPv4/IPv6，返回 (规范化字符串, 版本号 4/6) 或 (None, None)。"""
    try:
        addr = ipaddress.ip_address(ip_str.strip())
        if addr.is_global:
            return str(addr), addr.version
    except ValueError:
        pass
    return None, None


def detect_local_proxy_url(proxy_port_override: int | None = None) -> tuple[str | None, int, bool]:
    """自动检测本机 Windows 系统代理端口，并验证 127.0.0.1:<port> 是否可达。"""
    port = 7890
    if proxy_port_override is not None:
        port = proxy_port_override
    else:
        try:
            ps = (
                "Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings' "
                "| Select-Object ProxyEnable,ProxyServer | ConvertTo-Json -Compress"
            )
            proc = subprocess.run(
                [shutil.which("pwsh") or shutil.which("powershell") or "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout.strip())
                srv = str(data.get("ProxyServer") or "")
                if ":" in srv and "=" not in srv:
                    port = int(srv.rsplit(":", 1)[-1])
        except Exception:
            pass

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.5):
            return f"http://127.0.0.1:{port}", port, True
    except OSError:
        return None, port, False


def resolve_current_egress_ipv4(proxy_url: str | None, timeout: float = 8.0) -> tuple[str | None, str]:
    """依次尝试多个接口获取当前出口公网 IPv4。"""
    endpoints: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("https://api.ipify.org?format=json", ("ip",)),
        ("https://ipinfo.io/json", ("ip",)),
        ("http://ip-api.com/json/?fields=status,query", ("query",)),
    )
    last_err = ""
    for url, keys in endpoints:
        resp = _http_get(url, proxy_url=proxy_url, headers={"User-Agent": "curl/8.0"}, timeout=timeout)
        if resp.ok and resp.body:
            try:
                data = json.loads(resp.body)
                if isinstance(data, dict):
                    for k in keys:
                        ip = _is_public_ipv4(str(data.get(k) or ""))
                        if ip:
                            return ip, ""
            except json.JSONDecodeError as exc:
                last_err = f"JSON 解析失败: {exc}"
        elif resp.error:
            last_err = f"{url}: {resp.error}"
    return None, last_err or "无法获取当前出口公网 IPv4"


# ============================================================================
# 4. 各纯净度数据源探针
# ============================================================================

def _fetch_ipinfo_widget(ip: str, proxy_url: str | None, timeout: float) -> dict[str, Any]:
    url = f"https://ipinfo.io/widget/demo/{ip}"
    resp = _http_get(
        url,
        proxy_url=proxy_url,
        headers={"Referer": "https://ipinfo.io/", "Accept": "application/json"},
        timeout=timeout,
    )
    if not resp.ok or not resp.body:
        return {"ok": False, "error": resp.error or f"HTTP {resp.status}", "ms": round(resp.elapsed_ms, 1)}
    try:
        raw = json.loads(resp.body)
        data = raw.get("data") if isinstance(raw, dict) else None
        if not isinstance(data, dict) or not data.get("ip"):
            return {"ok": False, "error": "返回结构缺少 data 字段", "ms": round(resp.elapsed_ms, 1)}
        asn_info = data.get("asn") if isinstance(data.get("asn"), dict) else {}
        comp_info = data.get("company") if isinstance(data.get("company"), dict) else {}
        priv_info = data.get("privacy") if isinstance(data.get("privacy"), dict) else {}
        abuse_info = data.get("abuse") if isinstance(data.get("abuse"), dict) else {}
        # 仅保留 abuse 国家码（两位 ISO），绝不记录邮箱、电话或街道地址等 PII。
        abuse_cc = str(abuse_info.get("country") or "").upper()
        if not re.fullmatch(r"[A-Z]{2}", abuse_cc):
            abuse_cc = ""
        return {
            "ok": True,
            "ms": round(resp.elapsed_ms, 1),
            "country": str(data.get("country") or "").upper(),
            "city": str(data.get("city") or ""),
            "region": str(data.get("region") or ""),
            "org": str(data.get("org") or ""),
            "asn": str(asn_info.get("asn") or ""),
            "asn_name": str(asn_info.get("name") or ""),
            "asn_domain": str(asn_info.get("domain") or ""),
            "asn_route": str(asn_info.get("route") or ""),
            "asn_type": str(asn_info.get("type") or "").lower(),
            "company_name": str(comp_info.get("name") or ""),
            "company_domain": str(comp_info.get("domain") or ""),
            "company_type": str(comp_info.get("type") or "").lower(),
            "abuse_country": abuse_cc,
            "privacy": {
                "vpn": bool(priv_info.get("vpn")),
                "proxy": bool(priv_info.get("proxy")),
                "tor": bool(priv_info.get("tor")),
                "relay": bool(priv_info.get("relay")),
                "hosting": bool(priv_info.get("hosting")),
                "service": str(priv_info.get("service") or ""),
            },
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "ms": round(resp.elapsed_ms, 1)}


def _fetch_proxycheck(ip: str, proxy_url: str | None, timeout: float) -> dict[str, Any]:
    url = f"https://proxycheck.io/v2/{ip}?vpn=1&asn=1&risk=1"
    resp = _http_get(url, proxy_url=proxy_url, headers={"Accept": "application/json"}, timeout=timeout)
    if not resp.ok or not resp.body:
        return {"ok": False, "error": resp.error or f"HTTP {resp.status}", "ms": round(resp.elapsed_ms, 1)}
    try:
        raw = json.loads(resp.body)
        if not isinstance(raw, dict) or raw.get("status") not in ("ok", "warning") or not isinstance(raw.get(ip), dict):
            return {
                "ok": False,
                "error": str(raw.get("message") or raw.get("status") or "响应异常"),
                "ms": round(resp.elapsed_ms, 1),
            }
        info = raw[ip]
        devices = info.get("devices") if isinstance(info.get("devices"), dict) else {}
        risk_val = info.get("risk")
        try:
            risk_int = int(risk_val) if risk_val is not None else None
        except (ValueError, TypeError):
            risk_int = None
        subnet_dev = devices.get("subnet")
        try:
            subnet_int = int(subnet_dev) if subnet_dev is not None else None
        except (ValueError, TypeError):
            subnet_int = None
        return {
            "ok": True,
            "ms": round(resp.elapsed_ms, 1),
            "country": str(info.get("isocode") or "").upper(),
            "city": str(info.get("city") or ""),
            "asn": str(info.get("asn") or ""),
            "provider": str(info.get("provider") or ""),
            "organisation": str(info.get("organisation") or ""),
            "risk": risk_int,
            "proxy": str(info.get("proxy") or "").lower() == "yes",
            "type": str(info.get("type") or ""),
            "subnet_devices": subnet_int,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "ms": round(resp.elapsed_ms, 1)}


def _fetch_ip_api(ip: str, proxy_url: str | None, timeout: float) -> dict[str, Any]:
    url = (
        f"http://ip-api.com/json/{ip}"
        "?fields=status,message,country,countryCode,regionName,city,isp,org,as,asname,reverse,mobile,proxy,hosting,query"
    )
    resp = _http_get(url, proxy_url=proxy_url, headers={"User-Agent": "curl/8.0"}, timeout=timeout)
    if not resp.ok or not resp.body:
        return {"ok": False, "error": resp.error or f"HTTP {resp.status}", "ms": round(resp.elapsed_ms, 1)}
    try:
        data = json.loads(resp.body)
        if not isinstance(data, dict) or data.get("status") != "success":
            return {
                "ok": False,
                "error": str(data.get("message") or "ip-api 查询失败"),
                "ms": round(resp.elapsed_ms, 1),
            }
        return {
            "ok": True,
            "ms": round(resp.elapsed_ms, 1),
            "country": str(data.get("countryCode") or "").upper(),
            "city": str(data.get("city") or ""),
            "isp": str(data.get("isp") or ""),
            "org": str(data.get("org") or ""),
            "as": str(data.get("as") or ""),
            "asname": str(data.get("asname") or ""),
            "reverse": str(data.get("reverse") or ""),
            "mobile": bool(data.get("mobile")),
            "proxy": bool(data.get("proxy")),
            "hosting": bool(data.get("hosting")),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "ms": round(resp.elapsed_ms, 1)}


def _fetch_ip2location(ip: str, proxy_url: str | None, timeout: float) -> dict[str, Any]:
    url = f"https://api.ip2location.io/?ip={ip}"
    resp = _http_get(url, proxy_url=proxy_url, headers={"User-Agent": "curl/8.0"}, timeout=timeout)
    if not resp.ok or not resp.body:
        return {"ok": False, "error": resp.error or f"HTTP {resp.status}", "ms": round(resp.elapsed_ms, 1)}
    try:
        data = json.loads(resp.body)
        if not isinstance(data, dict) or not data.get("country_code"):
            return {"ok": False, "error": "ip2location 返回无效结构", "ms": round(resp.elapsed_ms, 1)}
        return {
            "ok": True,
            "ms": round(resp.elapsed_ms, 1),
            "country": str(data.get("country_code") or "").upper(),
            "city": str(data.get("city_name") or ""),
            "asn": str(data.get("asn") or ""),
            "as": str(data.get("as") or ""),
            "is_proxy": bool(data.get("is_proxy")),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "ms": round(resp.elapsed_ms, 1)}


def _extract_rdap_registrant_hint(data: dict[str, Any]) -> tuple[str, str]:
    """从 RDAP entities 提取注册维护者 handle 与可能隐含的国家码（不提取邮箱/电话/地址等 PII）。"""
    handles: list[str] = []
    implied_cc = ""
    entities = data.get("entities")
    if not isinstance(entities, list):
        return "", ""
    for ent in entities:
        if not isinstance(ent, dict):
            continue
        roles = [str(r).lower() for r in (ent.get("roles") or [])]
        handle = str(ent.get("handle") or "").strip()
        if handle and ("registrant" in roles or "administrative" in roles or "technical" in roles):
            handles.append(handle)
        if not implied_cc and handle:
            m = re.match(r"^lir-([a-z]{2})-", handle, re.IGNORECASE)
            if m:
                implied_cc = m.group(1).upper()
    return ", ".join(dict.fromkeys(handles[:2])), implied_cc


def _fetch_rdap(ip: str, proxy_url: str | None, timeout: float) -> dict[str, Any]:
    url = f"https://rdap.org/ip/{ip}"
    resp = _HttpResp(ok=False, status=None, elapsed_ms=0.0, error="未请求")
    for attempt in range(2):
        resp = _http_get(
            url,
            proxy_url=proxy_url,
            headers={"Accept": "application/rdap+json,application/json"},
            timeout=max(timeout, 10.0) if attempt == 0 else timeout,
        )
        if resp.ok and resp.body:
            break
    if not resp.ok or not resp.body:
        return {"ok": False, "error": resp.error or f"HTTP {resp.status}", "ms": round(resp.elapsed_ms, 1)}
    try:
        data = json.loads(resp.body)
        host = (urllib.parse.urlsplit(resp.final_url).hostname or "").lower()
        rir = "UNKNOWN"
        for kw, name in RIR_HOST_KEYWORDS:
            if kw in host:
                rir = name
                break
        reg_hint, implied_cc = _extract_rdap_registrant_hint(data)
        net_name = str(data.get("name") or "")
        net_type = str(data.get("type") or "")
        name_low = f"{net_name} {net_type}".lower()
        is_rented = any(kw in name_low for kw in RENTED_BLOCK_KEYWORDS)
        return {
            "ok": True,
            "ms": round(resp.elapsed_ms, 1),
            "rir": rir,
            "final_host": host,
            "country": str(data.get("country") or "").upper(),
            "name": net_name,
            "type": net_type,
            "handle": str(data.get("handle") or ""),
            "registrant_hint": reg_hint,
            "implied_country": implied_cc,
            "is_rented_block": is_rented,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "ms": round(resp.elapsed_ms, 1)}


def _query_doh_json(qname: str, qtype: str, proxy_url: str | None, timeout: float) -> dict[str, Any]:
    url = f"https://cloudflare-dns.com/dns-query?name={urllib.parse.quote(qname)}&type={qtype}"
    resp = _http_get(
        url,
        proxy_url=proxy_url,
        headers={"Accept": "application/dns-json", "User-Agent": "curl/8.0"},
        timeout=min(timeout, 6.0),
    )
    if not resp.ok or not resp.body:
        return {"ok": False, "error": resp.error or f"HTTP {resp.status}", "ms": round(resp.elapsed_ms, 1)}
    try:
        data = json.loads(resp.body)
        return {"ok": True, "ms": round(resp.elapsed_ms, 1), "data": data}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "ms": round(resp.elapsed_ms, 1)}


def _check_single_dnsbl(rev_ip: str, provider: str, proxy_url: str | None, timeout: float) -> tuple[str, dict[str, Any]]:
    res = _query_doh_json(f"{rev_ip}.{provider}", "A", proxy_url, timeout)
    if not res.get("ok"):
        return provider, {"state": "ERR", "error": res.get("error", ""), "ms": res.get("ms", 0.0)}
    data = res["data"]
    status_code = data.get("Status")
    answers = [
        str(a.get("data"))
        for a in (data.get("Answer") or [])
        if a.get("type") == 1 and a.get("data")
    ]
    # 严格防误报：仅 127.* 且非 127.255.255.*（公共 DNS 拒答码）才判为命中
    valid_hits = [ip for ip in answers if ip.startswith("127.") and not ip.startswith("127.255.255.")]
    if status_code == 0 and valid_hits:
        # dnsbl.spfbl.net 的 127.0.0.4 表示动态/共享 IP 标记，与恶性滥用黑名单区分处理
        if provider == "dnsbl.spfbl.net" and valid_hits == ["127.0.0.4"]:
            return provider, {"state": "DYNAMIC", "answers": valid_hits, "ms": res.get("ms", 0.0)}
        return provider, {"state": "LISTED", "answers": valid_hits, "ms": res.get("ms", 0.0)}
    if status_code in (0, 3):
        return provider, {"state": "CLEAN", "answers": answers, "ms": res.get("ms", 0.0)}
    return provider, {"state": "ERR", "error": f"DNS Status={status_code}", "ms": res.get("ms", 0.0)}


def _fetch_ptr_via_doh(rev_ip: str, proxy_url: str | None, timeout: float) -> str:
    res = _query_doh_json(f"{rev_ip}.in-addr.arpa", "PTR", proxy_url, timeout)
    if not res.get("ok"):
        return ""
    for a in res["data"].get("Answer") or []:
        if a.get("type") == 12 and a.get("data"):
            return str(a["data"]).rstrip(".")
    return ""


def _probe_google_search_risk(proxy_url: str | None, timeout: float) -> dict[str, Any]:
    """检测当前出口访问 Google 搜索是否触发验证码/429 风控。"""
    url = "https://www.google.com/search?q=what+is+my+ip&hl=en"
    resp = _http_get(
        url,
        proxy_url=proxy_url,
        headers={"Accept-Language": "en-US,en;q=0.9"},
        timeout=timeout,
        max_bytes=131072,
    )
    body_low = resp.body.lower() if resp.body else ""
    final_low = resp.final_url.lower()
    captcha_signals = (
        "/sorry/" in final_low
        or "/sorry/index" in body_low
        or "unusual traffic from your computer network" in body_low
        or "g-recaptcha" in body_low
    )
    if resp.status == 429 or captcha_signals:
        return {
            "checked": True,
            "blocked": True,
            "status": resp.status,
            "ms": round(resp.elapsed_ms, 1),
            "reason": "触发 Google 搜索验证码 / 429 风控拦截",
        }
    if resp.status == 200:
        m = re.search(r'<html[^>]+lang="([^"]+)"', resp.body or "", re.IGNORECASE)
        return {
            "checked": True,
            "blocked": False,
            "status": 200,
            "ms": round(resp.elapsed_ms, 1),
            "html_lang": m.group(1) if m else "",
            "reason": "正常放行 (HTTP 200)",
        }
    return {
        "checked": True,
        "blocked": False,
        "status": resp.status,
        "ms": round(resp.elapsed_ms, 1),
        "error": resp.error,
        "reason": f"请求异常 ({resp.error or resp.status})，未判为风控",
    }


# ============================================================================
# 5. 聚合分析与评分引擎
# ============================================================================

def _judge_native_vs_broadcast(
    country: str,
    rdap: dict[str, Any],
    company_type: str,
    asn_type: str,
) -> tuple[str, str]:
    """根据 RDAP 注册机构、国家码与网段名称判定原生 IP vs 跨区广播/租用 IP。"""
    if not rdap.get("ok"):
        return "未知", "RDAP 查询失败，无法判定注册归属"

    rir = rdap.get("rir", "UNKNOWN")
    rdap_cc = rdap.get("country", "")
    is_rented = bool(rdap.get("is_rented_block"))
    expected_rir = COUNTRY_TO_EXPECTED_RIR.get(country, "")

    reasons: list[str] = []
    is_broadcast = False

    if expected_rir and rir != "UNKNOWN" and rir != expected_rir:
        is_broadcast = True
        reasons.append(f"定位国家 {country} 应属 {expected_rir}，但 RDAP 实际注册在 {rir}")

    # RIPE 区域对泛欧段有时标记为 EU，不做误报
    if rdap_cc and rdap_cc != "EU" and country and rdap_cc != country:
        is_broadcast = True
        reasons.append(f"RDAP 注册国家为 {rdap_cc}，与实际出口定位 {country} 不一致")

    if is_broadcast:
        if is_rented:
            reasons.append(f"网段名 {rdap.get('name', '-')} 含租用特征")
        return "跨区广播/租用 IP", "；".join(reasons)

    if is_rented or (asn_type == "hosting" and company_type == "isp"):
        detail = f"网段名 {rdap.get('name', '-')} 含租用特征" if is_rented else "属机房租用 ISP 地址段"
        return "原生定位（租用段）", f"RIR ({rir}) 与注册国家 ({rdap_cc or country or '-'}) 一致，但{detail}"

    return "原生 IP", f"RIR ({rir}) 与定位国家 ({country or rdap_cc or '-'}) 一致"


def _evaluate_ipv6_companion(ipv6_ip: str, proxy_url: str | None, timeout: float) -> dict[str, Any]:
    """并发补充核查伴随出口 IPv6 的机房属性、risk 分与底层 abuse/注册地（Claude 等站点常优先走 IPv6）。"""
    clean_ip, ver = _validate_public_ip(ipv6_ip)
    if not clean_ip or ver != 6:
        return {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        f_info = ex.submit(_fetch_ipinfo_widget, clean_ip, proxy_url, timeout)
        f_pc = ex.submit(_fetch_proxycheck, clean_ip, proxy_url, timeout)
        f_rdap = ex.submit(_fetch_rdap, clean_ip, proxy_url, timeout)
        info = f_info.result()
        pc = f_pc.result()
        rdap = f_rdap.result()

    priv = info.get("privacy") if info.get("ok") else {}
    abuse_cc = str(info.get("abuse_country") or "") if info.get("ok") else ""
    reg_hint = str(rdap.get("registrant_hint") or "") if rdap.get("ok") else ""
    implied_cc = str(rdap.get("implied_country") or "") if rdap.get("ok") else ""
    country = str(info.get("country") or pc.get("country") or "")
    is_hosting = bool(
        priv.get("hosting")
        or (info.get("asn_type") == "hosting")
        or (pc.get("ok") and "hosting" in str(pc.get("type") or "").lower())
    )
    owner_restricted = any(
        cc in RESTRICTED_OWNER_REGIONS for cc in (abuse_cc, implied_cc) if cc
    )
    return {
        "ip": clean_ip,
        "country": country,
        "asn": str(info.get("asn") or pc.get("asn") or ""),
        "hosting": is_hosting,
        "proxy": bool(priv.get("vpn") or priv.get("proxy") or (pc.get("ok") and pc.get("proxy"))),
        "risk": pc.get("risk") if pc.get("ok") else None,
        "rir": rdap.get("rir", "") if rdap.get("ok") else "",
        "rdap_country": rdap.get("country", "") if rdap.get("ok") else "",
        "rdap_name": rdap.get("name", "") if rdap.get("ok") else "",
        "abuse_country": abuse_cc,
        "rdap_registrant_hint": reg_hint,
        "owner_region_restricted": owner_restricted,
    }


def evaluate_ip_purity(
    target_ip: str | None = None,
    *,
    proxy_url: str | None = None,
    timeout: float = 8.0,
    max_workers: int = 8,
    check_google_risk: bool = True,
    is_current_egress: bool | None = None,
    extra_countries: dict[str, str] | None = None,
    ipv6_hint: str = "",
    logger: logging.Logger | None = None,
) -> PurityReport:
    """对目标公网 IPv4（或当前代理/系统栈出口 IPv4）执行全方位纯净度评估。"""
    if is_current_egress is None:
        is_current_egress = target_ip is None
    if target_ip is not None:
        clean_ip, ip_ver = _validate_public_ip(target_ip)
        if not clean_ip or ip_ver is None:
            return PurityReport(
                ok=False,
                target_ip=str(target_ip),
                is_current_egress=False,
                status="FAIL",
                score=None,
                grade="无法评估",
                ip_type="未知",
                native_status="未知",
                native_reason="",
                country="",
                city="",
                asn="",
                as_org="",
                company_name="",
                company_type="",
                rir="",
                rdap_country="",
                rdap_name="",
                ptr_record="",
                summary=f"无效或非公网 IP 地址: {target_ip}",
                error=f"Invalid public IP: {target_ip}",
            )
        ip = clean_ip
    else:
        resolved_ip, err = resolve_current_egress_ipv4(proxy_url, timeout=timeout)
        if not resolved_ip:
            return PurityReport(
                ok=False,
                target_ip="",
                is_current_egress=True,
                status="FAIL",
                score=None,
                grade="无法评估",
                ip_type="未知",
                native_status="未知",
                native_reason="",
                country="",
                city="",
                asn="",
                as_org="",
                company_name="",
                company_type="",
                rir="",
                rdap_country="",
                rdap_name="",
                ptr_record="",
                summary=f"无法获取当前出口公网 IPv4 ({err})",
                recommendations=["检查当前网络或代理节点连通性后重试。"],
                error=err,
            )
        ip = resolved_ip
        ip_ver = 4

    if logger:
        logger.debug("开始评估目标 IPv%d=%s (当前出口=%s, proxy=%s)", ip_ver, ip, is_current_egress, proxy_url or "直连/TUN")

    rev_ip = ".".join(reversed(ip.split("."))) if ip_ver == 4 else ""

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        f_ipinfo = ex.submit(_fetch_ipinfo_widget, ip, proxy_url, timeout)
        f_proxycheck = ex.submit(_fetch_proxycheck, ip, proxy_url, timeout)
        f_ipapi = ex.submit(_fetch_ip_api, ip, proxy_url, timeout)
        f_ip2loc = ex.submit(_fetch_ip2location, ip, proxy_url, timeout)
        f_rdap = ex.submit(_fetch_rdap, ip, proxy_url, timeout)
        f_dnsbl = (
            {
                bl: ex.submit(_check_single_dnsbl, rev_ip, bl, proxy_url, timeout)
                for bl in DNSBL_PROVIDERS
            }
            if ip_ver == 4
            else {}
        )
        f_google = (
            ex.submit(_probe_google_search_risk, proxy_url, timeout)
            if (is_current_egress and check_google_risk)
            else None
        )
        f_v6 = (
            ex.submit(_evaluate_ipv6_companion, ipv6_hint, proxy_url, timeout)
            if (ip_ver == 4 and ipv6_hint and ipv6_hint != ip)
            else None
        )

        ipinfo = f_ipinfo.result()
        proxycheck = f_proxycheck.result()
        ipapi = f_ipapi.result()
        ip2loc = f_ip2loc.result()
        rdap = f_rdap.result()

        dnsbl_details: dict[str, dict[str, Any]] = {}
        for bl, fut in f_dnsbl.items():
            _, res = fut.result()
            dnsbl_details[bl] = res

        if f_google is not None:
            google_risk = f_google.result()
        else:
            google_risk = {
                "checked": False,
                "blocked": False,
                "reason": "指定 --ip 离线查询模式或按参数跳过",
            }
        ipv6_report = f_v6.result() if f_v6 is not None else {}

    # PTR 反向解析：优先复用 ip-api，缺失时再用 DoH 补查（仅 IPv4）
    ptr_record = ipapi.get("reverse", "") if ipapi.get("ok") else ""
    if not ptr_record and ip_ver == 4:
        ptr_record = _fetch_ptr_via_doh(rev_ip, proxy_url, timeout)

    # 统计核心信誉源成功数（ipinfo / proxycheck / ip-api / ip2location）
    core_sources = (ipinfo, proxycheck, ipapi, ip2loc)
    sources_ok = sum(1 for s in core_sources if s.get("ok"))

    if sources_ok == 0 and not rdap.get("ok"):
        return PurityReport(
            ok=False,
            target_ip=ip,
            is_current_egress=is_current_egress,
            status="WARN",
            score=None,
            grade="无法评估",
            ip_type="未知",
            native_status="未知",
            native_reason="所有外部信誉数据源均请求失败",
            country="",
            city="",
            asn="",
            as_org="",
            company_name="",
            company_type="",
            rir="",
            rdap_country="",
            rdap_name="",
            ptr_record=ptr_record,
            dnsbl_details=dnsbl_details,
            google_risk=google_risk,
            sources_ok=0,
            sources_total=4,
            source_details={
                "ipinfo": ipinfo,
                "proxycheck": proxycheck,
                "ip_api": ipapi,
                "ip2location": ip2loc,
                "rdap": rdap,
            },
            summary=f"IP={ip}，所有信誉数据源请求失败，无法评估纯净度",
            recommendations=["当前节点可能无法连通外部信誉接口，建议检查代理连通性或稍后重试。"],
            ipv6_hint=ipv6_hint,
        )

    # 汇总基础画像字段
    country_votes: dict[str, str] = {}
    if ipinfo.get("ok") and ipinfo.get("country"):
        country_votes["ipinfo"] = ipinfo["country"]
    if proxycheck.get("ok") and proxycheck.get("country"):
        country_votes["proxycheck"] = proxycheck["country"]
    if ipapi.get("ok") and ipapi.get("country"):
        country_votes["ip_api"] = ipapi["country"]
    if ip2loc.get("ok") and ip2loc.get("country"):
        country_votes["ip2location"] = ip2loc["country"]
    if extra_countries:
        for k, v in extra_countries.items():
            if v and v != "未知":
                country_votes[k] = str(v).upper()

    unique_countries = sorted(set(country_votes.values()))
    country_consistent = len(unique_countries) <= 1

    # 主定位国家（优先 ipinfo -> proxycheck -> ip-api -> ip2loc）
    country = (
        ipinfo.get("country")
        or proxycheck.get("country")
        or ipapi.get("country")
        or ip2loc.get("country")
        or (unique_countries[0] if unique_countries else "")
    )
    city = ipinfo.get("city") or proxycheck.get("city") or ipapi.get("city") or ip2loc.get("city") or ""
    asn = ipinfo.get("asn") or proxycheck.get("asn") or (ipapi.get("as", "").split()[0] if ipapi.get("as") else "") or (f"AS{ip2loc.get('asn')}" if ip2loc.get("asn") else "")
    as_org = ipinfo.get("asn_name") or proxycheck.get("provider") or ipapi.get("isp") or ip2loc.get("as") or ""
    company_name = ipinfo.get("company_name") or proxycheck.get("organisation") or ipapi.get("org") or ""
    company_type = ipinfo.get("company_type") or ""
    asn_type = ipinfo.get("asn_type") or ""

    # 汇总代理/机房标记
    priv = ipinfo.get("privacy") if ipinfo.get("ok") else {}
    is_tor = bool(priv.get("tor"))
    vpn_proxy_sources: list[str] = []
    if priv.get("vpn") or priv.get("proxy") or priv.get("relay"):
        vpn_proxy_sources.append("ipinfo")
    if proxycheck.get("ok") and proxycheck.get("proxy"):
        vpn_proxy_sources.append("proxycheck")
    if ipapi.get("ok") and ipapi.get("proxy"):
        vpn_proxy_sources.append("ip-api")
    if ip2loc.get("ok") and ip2loc.get("is_proxy"):
        vpn_proxy_sources.append("ip2location")

    is_hosting = bool(
        priv.get("hosting")
        or asn_type == "hosting"
        or (ipapi.get("ok") and ipapi.get("hosting"))
        or (proxycheck.get("ok") and "hosting" in str(proxycheck.get("type", "")).lower())
    )
    is_mobile = bool((ipapi.get("ok") and ipapi.get("mobile")) or asn_type == "mobile" or company_type == "mobile")
    is_business = bool(asn_type == "business" or company_type == "business" or asn_type == "education" or company_type == "education")

    if is_tor:
        ip_type = "Tor 匿名出口"
    elif len(vpn_proxy_sources) >= 2:
        ip_type = "已知 VPN/商业代理节点 (多源实锤)"
    elif len(vpn_proxy_sources) == 1:
        ip_type = f"疑似 VPN/代理节点 ({vpn_proxy_sources[0]} 标记)"
    elif is_hosting and company_type == "isp":
        ip_type = "数据中心/机房 IP (租用 ISP 段)"
    elif is_hosting:
        ip_type = "数据中心/机房 IP (Hosting)"
    elif is_mobile:
        ip_type = "移动蜂窝网络 (Mobile)"
    elif is_business:
        ip_type = "商业宽带/教育网 (Business)"
    elif company_type == "isp" or asn_type == "isp":
        ip_type = "原生住宅宽带 (Residential ISP)"
    else:
        ip_type = "未知网络类型"

    native_status, native_reason = _judge_native_vs_broadcast(country, rdap, company_type, asn_type)

    dnsbl_listed = [bl for bl, st in dnsbl_details.items() if st.get("state") == "LISTED"]
    dynamic_ip_lists = [bl for bl, st in dnsbl_details.items() if st.get("state") == "DYNAMIC"]
    dnsbl_clean_count = sum(1 for st in dnsbl_details.values() if st.get("state") == "CLEAN")
    dnsbl_error_count = sum(1 for st in dnsbl_details.values() if st.get("state") == "ERR")

    abuse_country = str(ipinfo.get("abuse_country") or "") if ipinfo.get("ok") else ""
    rdap_registrant_hint = str(rdap.get("registrant_hint") or "") if rdap.get("ok") else ""
    rdap_implied_cc = str(rdap.get("implied_country") or "") if rdap.get("ok") else ""
    is_rented_block = bool(rdap.get("is_rented_block")) if rdap.get("ok") else False
    owner_region_restricted = any(
        cc in RESTRICTED_OWNER_REGIONS for cc in (abuse_country, rdap_implied_cc) if cc
    ) or bool(ipv6_report.get("owner_region_restricted"))

    proxycheck_risk = proxycheck.get("risk") if proxycheck.get("ok") else None
    subnet_devices = proxycheck.get("subnet_devices") if proxycheck.get("ok") else None

    # ------------------------------------------------------------------------
    # 透明可解释的扣分模型（基础分 100）
    # ------------------------------------------------------------------------
    deductions: list[DeductionItem] = []

    if is_tor:
        deductions.append(DeductionItem("被识别为 Tor 匿名出口", -50))
    elif len(vpn_proxy_sources) >= 2:
        deductions.append(DeductionItem(f"多源标记为 VPN/Proxy ({', '.join(vpn_proxy_sources)})", -35))
    elif len(vpn_proxy_sources) == 1:
        deductions.append(DeductionItem(f"单源标记为 VPN/Proxy ({vpn_proxy_sources[0]})", -25))
    elif is_hosting:
        deductions.append(DeductionItem("属于数据中心/机房 IP (非住宅家宽)", -15))
    elif is_business:
        deductions.append(DeductionItem("属于商业宽带/教育网 IP", -5))

    if proxycheck_risk is not None:
        if proxycheck_risk >= 66:
            pts = -10 if vpn_proxy_sources else -20
            deductions.append(DeductionItem(f"proxycheck 风险分过高 ({proxycheck_risk}/100)", pts))
        elif proxycheck_risk >= 33:
            pts = -5 if vpn_proxy_sources else -10
            deductions.append(DeductionItem(f"proxycheck 中等风险分 ({proxycheck_risk}/100)", pts))
        elif proxycheck_risk >= 15 and not vpn_proxy_sources:
            deductions.append(DeductionItem(f"proxycheck 轻度风险分 ({proxycheck_risk}/100)", -5))

    if native_status == "跨区广播/租用 IP":
        deductions.append(DeductionItem(f"跨区广播/租用 IP ({native_reason})", -10))
    elif owner_region_restricted and country not in RESTRICTED_OWNER_REGIONS:
        src_hint = []
        if abuse_country in RESTRICTED_OWNER_REGIONS:
            src_hint.append(f"主出口 abuse={abuse_country}")
        if rdap_implied_cc in RESTRICTED_OWNER_REGIONS:
            src_hint.append(f"主出口 RDAP 维护={rdap_implied_cc}")
        if ipv6_report.get("owner_region_restricted"):
            v6_cc = ipv6_report.get("abuse_country") or "受限区"
            src_hint.append(f"伴随 IPv6 归属={v6_cc}")
        deductions.append(DeductionItem(f"底层注册/维护主体含受限地区 ({', '.join(src_hint)})", -5))

    if not country_consistent:
        votes_str = ", ".join(f"{k}={v}" for k, v in sorted(country_votes.items()))
        deductions.append(DeductionItem(f"多源定位国家存在分歧 ({votes_str})", -10))

    if dnsbl_listed:
        bl_pts = -min(45, 15 * len(dnsbl_listed))
        deductions.append(DeductionItem(f"命中 {len(dnsbl_listed)} 个 DNSBL 黑名单 ({', '.join(dnsbl_listed)})", bl_pts))
    if dynamic_ip_lists:
        deductions.append(DeductionItem(f"被标记为动态/共享 IP ({', '.join(dynamic_ip_lists)})", -5))

    if google_risk.get("checked") and google_risk.get("blocked"):
        deductions.append(DeductionItem("Google 搜索触发验证码/429 风控拦截", -25))

    if subnet_devices is not None and subnet_devices >= 50:
        deductions.append(DeductionItem(f"同 /24 网段活跃代理设备密集 ({subnet_devices} 台)", -5))

    raw_score = 100 + sum(d.points for d in deductions)
    score = max(0, min(100, raw_score))

    if score >= 85:
        grade = "极净 (A)"
    elif score >= 70:
        grade = "良好 (B)"
    elif score >= 50:
        grade = "一般 (C)"
    else:
        grade = "偏脏/高危 (D)"

    hard_warn = bool(dnsbl_listed or google_risk.get("blocked") or is_tor or vpn_proxy_sources)
    status = "PASS" if (score >= 70 and not hard_warn) else "WARN"

    # 改进建议
    recs: list[str] = []
    if is_tor or len(vpn_proxy_sources) >= 2:
        recs.append("当前节点 IP 被多个数据库实锤为公共 VPN/代理出口，注册或登录高风控账号（Google/Claude/PayPal 等）易触发验证或封控，建议更换低复用/家宽节点。")
    elif vpn_proxy_sources:
        recs.append(f"当前节点被 {vpn_proxy_sources[0]} 标记为代理/VPN 出口，重要账号操作建议优先观察或切换更纯净的节点。")
    if dnsbl_listed:
        recs.append(f"当前节点 IP 已进入 {len(dnsbl_listed)} 个 DNSBL 垃圾/滥用黑名单（{', '.join(dnsbl_listed)}），建议立即切换其他出口节点。")
    if google_risk.get("blocked"):
        recs.append("当前出口访问 Google 搜索已触发验证码/429 拦截，说明同出口近期请求过载或风控较重，建议切换节点。")
    if not country_consistent:
        recs.append("多源地理库或 Google/Cloudflare 地区判定不一致（典型如跨区广播刚迁移尚未同步），若遇流媒体或 AI 服务地区受限请换原生段节点。")
    if owner_region_restricted and country not in RESTRICTED_OWNER_REGIONS:
        recs.append("当前节点主定位为支持地区，但底层 abuse/RDAP 注册维护归属包含受限地区（CN/HK/MO），部分严风控 AI 服务（如 Claude）可能结合底层归属触发额外验证。")
    if subnet_devices is not None and 10 <= subnet_devices < 50:
        recs.append(f"同 /24 网段存在 {subnet_devices} 台活跃共享设备，高风控账号（如 Claude/Google）有连坐验证风险。")
    if is_hosting and score >= 70 and not hard_warn:
        # 机房但干净时不必强制警告，仅给出客观提示放在报告中即可
        pass

    bl_total_txt = f"{len(dnsbl_listed)}/{len(DNSBL_PROVIDERS)}" if ip_ver == 4 else "跳过(IPv6)"
    summary = (
        f"IP={ip} ({country or '未知'} {city}) | 评分 {score}/100 [{grade}] | "
        f"{ip_type} | {native_status} | "
        f"黑名单 {bl_total_txt} | "
        f"Google风控={'拦截' if google_risk.get('blocked') else ('正常' if google_risk.get('checked') else '跳过')}"
    )

    return PurityReport(
        ok=True,
        target_ip=ip,
        is_current_egress=is_current_egress,
        status=status,
        score=score,
        grade=grade,
        ip_type=ip_type,
        native_status=native_status,
        native_reason=native_reason,
        country=country,
        city=city,
        asn=asn,
        as_org=as_org,
        company_name=company_name,
        company_type=company_type,
        rir=rdap.get("rir", ""),
        rdap_country=rdap.get("country", ""),
        rdap_name=rdap.get("name", ""),
        ptr_record=ptr_record,
        proxy_flags={
            "vpn": bool(priv.get("vpn")),
            "proxy": bool(vpn_proxy_sources),
            "tor": is_tor,
            "relay": bool(priv.get("relay")),
            "hosting": is_hosting,
            "mobile": is_mobile,
            "marked_by": vpn_proxy_sources,
        },
        proxycheck_risk=proxycheck_risk,
        subnet_devices=subnet_devices,
        country_votes=country_votes,
        country_consistent=country_consistent,
        dnsbl_listed=dnsbl_listed,
        dnsbl_clean_count=dnsbl_clean_count,
        dnsbl_error_count=dnsbl_error_count,
        dnsbl_details=dnsbl_details,
        google_risk=google_risk,
        deductions=[asdict(d) for d in deductions],
        sources_ok=sources_ok,
        sources_total=4,
        source_details={
            "ipinfo": ipinfo,
            "proxycheck": proxycheck,
            "ip_api": ipapi,
            "ip2location": ip2loc,
            "rdap": rdap,
        },
        summary=summary,
        recommendations=recs,
        ipv6_hint=ipv6_hint,
        abuse_country=abuse_country,
        rdap_registrant_hint=rdap_registrant_hint,
        is_rented_block=is_rented_block,
        owner_region_restricted=owner_region_restricted,
        dynamic_ip_lists=dynamic_ip_lists,
        ipv6_report=ipv6_report,
    )


def format_purity_lines(report: PurityReport, verbose: bool = False) -> list[str]:
    """将 PurityReport 格式化为可读文本行（供 CLI 打印或写入日志）。"""
    lines: list[str] = []
    if not report.ok and report.score is None:
        lines.append(f"  目标 IPv4       : {report.target_ip or '获取失败'}")
        lines.append(f"  评估状态        : [{report.status}] {report.summary}")
        return lines

    loc = f"{report.country or '未知'} {report.city}".strip()
    target_ver = 6 if ":" in report.target_ip else 4
    lines.append(f"  目标公网 IPv{target_ver}   : {report.target_ip} ({loc})")
    if report.ipv6_hint:
        v6r = report.ipv6_report or {}
        if v6r:
            v6_extra = (
                f" | 地区={v6r.get('country') or '-'} | Hosting={v6r.get('hosting')} "
                f"| risk={v6r.get('risk') if v6r.get('risk') is not None else '-'} "
                f"| abuse={v6r.get('abuse_country') or '-'} | RDAP={v6r.get('rdap_name') or '-'}"
            )
            lines.append(f"  伴随出口 IPv6   : {report.ipv6_hint}{v6_extra}")
        else:
            lines.append(f"  伴随出口 IPv6   : {report.ipv6_hint}")
    lines.append(f"  纯净度总评      : {report.score}/100  [{report.grade}]  (状态: {report.status}, 有效数据源 {report.sources_ok}/{report.sources_total})")
    lines.append(f"  IP 类型画像     : {report.ip_type}")
    lines.append(f"  原生/广播判定   : {report.native_status} ({report.native_reason})")
    lines.append(f"  ASN / 持有组织  : {report.asn or '-'} {report.as_org or '-'} | 持有公司: {report.company_name or '-'} ({report.company_type or '-'})")
    owner_flag = " [含受限地区]" if report.owner_region_restricted else ""
    lines.append(
        f"  RDAP / PTR      : RIR={report.rir or '-'}, RDAP国家={report.rdap_country or '-'}, "
        f"abuse国家={report.abuse_country or '-'}{owner_flag}, 网段名={report.rdap_name or '-'} | PTR={report.ptr_record or '无'}"
    )
    if report.rdap_registrant_hint:
        lines.append(f"  RDAP 维护标识   : {report.rdap_registrant_hint}")

    risk_str = f"{report.proxycheck_risk}/100" if report.proxycheck_risk is not None else "未知"
    sub_str = f"{report.subnet_devices} 台" if report.subnet_devices is not None else "未知"
    marked = ",".join(report.proxy_flags.get("marked_by") or []) or "无"
    lines.append(f"  代理与风险信号  : VPN/Proxy标记={marked} | Tor={report.proxy_flags.get('tor')} | Hosting={report.proxy_flags.get('hosting')} | proxycheck风险={risk_str} | 同/24设备={sub_str}")

    if target_ver == 6:
        lines.append("  DNSBL 黑名单    : 已跳过 (DNSBL 主要覆盖 IPv4)")
    elif report.dnsbl_listed:
        dyn_txt = f"；动态IP标记: {', '.join(report.dynamic_ip_lists)}" if report.dynamic_ip_lists else ""
        lines.append(f"  DNSBL 黑名单    : 命中 {len(report.dnsbl_listed)} 个 -> {', '.join(report.dnsbl_listed)}{dyn_txt}")
    else:
        dyn_txt = f"；动态IP标记: {', '.join(report.dynamic_ip_lists)}" if report.dynamic_ip_lists else ""
        lines.append(f"  DNSBL 黑名单    : 全部干净 (通过 {report.dnsbl_clean_count}/{len(DNSBL_PROVIDERS)}，异常 {report.dnsbl_error_count}){dyn_txt}")

    gr = report.google_risk
    if gr.get("checked"):
        g_state = "拦截/需验证码" if gr.get("blocked") else "正常放行"
        lines.append(f"  Google 实时风控 : {g_state} ({gr.get('reason', '')}, {gr.get('ms', 0)} ms)")
    else:
        lines.append(f"  Google 实时风控 : 已跳过 ({gr.get('reason', '')})")

    if report.country_votes:
        votes = ", ".join(f"{k}={v}" for k, v in sorted(report.country_votes.items()))
        lines.append(f"  多源国家一致性  : {'一致' if report.country_consistent else '存在分歧'} ({votes})")

    if report.deductions:
        lines.append("  扣分明细:")
        for d in report.deductions:
            lines.append(f"    {d['points']:+d} 分 | {d['reason']}")
    else:
        lines.append("  扣分明细: 无扣分（满分状态）")

    if verbose:
        lines.append("  [DEBUG] 各 DNSBL 明细:")
        for bl, st in report.dnsbl_details.items():
            lines.append(f"    - {bl:<25s}: {st.get('state')} ({st.get('ms')} ms) {st.get('answers') or st.get('error', '')}")

    return lines


# ============================================================================
# 6. 独立 CLI 入口
# ============================================================================

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="检测当前代理节点（或指定公网 IPv4）的 IP 纯净度、原生属性、黑名单与 Google 风控状态"
    )
    parser.add_argument("--ip", type=str, default=None, help="可选：指定待检测的公网 IPv4 或 IPv6（不指定则自动探测当前出口）")
    parser.add_argument("--proxy-port", type=int, default=None, help="手动指定本地代理端口（默认自动从系统代理推导，缺省 7890）")
    parser.add_argument("--direct", action="store_true", help="强制走默认系统网络栈/TUN，不使用显式本地 HTTP 代理端口")
    parser.add_argument("--timeout", type=float, default=8.0, help="单次 HTTP 请求超时秒数（默认 8.0）")
    parser.add_argument("--skip-google-risk", action="store_true", help="跳过 Google 搜索实时风控/验证码探测")
    parser.add_argument("-v", "--verbose", action="store_true", help="显示各数据源与 DNSBL 详细调试信息")
    parser.add_argument("--json-out", type=Path, default=None, help="可选：导出结构化 JSON 报告的路径")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    t0 = time.perf_counter()
    args = parse_args(argv)

    proxy_url: str | None = None
    if not args.direct:
        proxy_url, port, reachable = detect_local_proxy_url(args.proxy_port)
        mode_desc = f"显式代理 127.0.0.1:{port}" if reachable else f"默认系统栈/TUN（127.0.0.1:{port} 未监听）"
    else:
        mode_desc = "默认系统栈/TUN (--direct)"

    print("=" * 72)
    print(f"节点 IP 纯净度检测 | 探测通道: {mode_desc}")
    print("=" * 72)

    report = evaluate_ip_purity(
        target_ip=args.ip,
        proxy_url=proxy_url,
        timeout=args.timeout,
        check_google_risk=not args.skip_google_risk,
    )

    for line in format_purity_lines(report, verbose=args.verbose):
        print(line)

    if report.recommendations:
        print("-" * 72)
        print(f"改进建议 ({len(report.recommendations)} 条):")
        for idx, rec in enumerate(report.recommendations, 1):
            print(f"  {idx}. {rec}")

    elapsed = time.perf_counter() - t0
    print("-" * 72)
    print(f"检测完成，总耗时 {elapsed:.2f} s | 综合结论: [{report.status}] {report.summary}")

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
            "duration_seconds": round(elapsed, 2),
            "probe_channel": mode_desc,
            "report": asdict(report),
        }
        args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON 报告已保存至: {args.json_out}")

    return 1 if report.status == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
