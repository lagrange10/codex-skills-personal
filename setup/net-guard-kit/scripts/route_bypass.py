"""Windows 物理路由旁路引擎（纯 Python 3.10+ 标准库，数据驱动，100% 非持久可逆）。

核心原理：
- Clash for Windows TUN (auto-route) 注入的全局路由最长前缀仅为 /8（如 1.0.0.0/8、8.0.0.0/5）。
- 利用 Windows IPv4 最长前缀匹配（LPM），将经过严格校验的国内应用/游戏真实服务器网段
  （前缀长度 [12, 32]，默认 /16）写入非持久 ActiveStore 路由并指向当前活跃物理网卡默认网关，
  使 UDP 游戏包在 tcpip.sys 路由层 100% 物理绕过 WinTun / gVisor，直接走物理网卡 MTU 1500 硬直连，
  同时完全不影响海外防送中代理链路。

安全与可逆铁律：
1. Fail-Closed CIDR 安全闸门：拒绝过宽段（< /12）、非公网/保留/Fake-IP 段，以及与 Google /
   Cloudflare / OpenAI / Anthropic / GitHub / Riot 国际服等海外敏感锚点存在 overlaps() 的网段。
2. 仅写非持久 ActiveStore 路由（绝不写 PersistentStore / route -p），重启自然清零；
   --clear 一键移除所有受管路由并清空启用状态。
3. 严禁读取、记录或输出任何 Clash secret、订阅 URL 或节点服务器地址；
   状态文件仅存于 %LOCALAPPDATA%\\net-guard-kit\\route_bypass_state.json，临时摘要放 %TEMP%\\net-guard-kit-logs\\。
4. 所有 PowerShell 子进程均采用 UTF-16LE -EncodedCommand + UTF-8 输出前缀 + 容错解码 + CREATE_NO_WINDOW，
   彻底免疫中文网卡名（如“以太网”）在 UAC 提权控制台乱码。
"""

from __future__ import annotations

import argparse
import base64
import collections
import concurrent.futures
import csv
import ctypes
import ctypes.wintypes
import datetime
import ipaddress
import json
import locale
import os
import re
import socket
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr is not None and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


# ============================================================================
# 1. 常量与 Fail-Closed CIDR 安全闸门定义
# ============================================================================

STATE_SCHEMA_VERSION = 1
DEFAULT_REGISTRY_PATH = Path(__file__).resolve().with_name("direct_apps.json")
TASK_NAME = "NetGuardKit-Route-Bypass"
BYPASS_ROUTE_METRIC = 5

MIN_BYPASS_PREFIX_LEN = 12
MAX_BYPASS_PREFIX_LEN = 32

_APP_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_LOL_DOMAIN_RE = re.compile(r"\b([a-z0-9-]+\.lol\.qq\.com)\b", re.IGNORECASE)

# 非公网 / 保留 / Fake-IP 拦截表（Fail-Closed）
NON_PUBLIC_NETWORKS: tuple[tuple[str, ipaddress.IPv4Network], ...] = (
    ("未指定/本网段 (0.0.0.0/8)", ipaddress.IPv4Network("0.0.0.0/8")),
    ("RFC1918 私网 (10.0.0.0/8)", ipaddress.IPv4Network("10.0.0.0/8")),
    ("CGNAT 共享地址 (100.64.0.0/10)", ipaddress.IPv4Network("100.64.0.0/10")),
    ("本地回环 (127.0.0.0/8)", ipaddress.IPv4Network("127.0.0.0/8")),
    ("链路本地 (169.254.0.0/16)", ipaddress.IPv4Network("169.254.0.0/16")),
    ("RFC1918 私网 (172.16.0.0/12)", ipaddress.IPv4Network("172.16.0.0/12")),
    ("IETF 协议保留 (192.0.0.0/24)", ipaddress.IPv4Network("192.0.0.0/24")),
    ("文档测试网段 TEST-NET-1 (192.0.2.0/24)", ipaddress.IPv4Network("192.0.2.0/24")),
    ("RFC1918 私网 (192.168.0.0/16)", ipaddress.IPv4Network("192.168.0.0/16")),
    ("Benchmark / Clash Fake-IP (198.18.0.0/15)", ipaddress.IPv4Network("198.18.0.0/15")),
    ("文档测试网段 TEST-NET-2 (198.51.100.0/24)", ipaddress.IPv4Network("198.51.100.0/24")),
    ("文档测试网段 TEST-NET-3 (203.0.113.0/24)", ipaddress.IPv4Network("203.0.113.0/24")),
    ("组播地址 (224.0.0.0/4)", ipaddress.IPv4Network("224.0.0.0/4")),
    ("保留/广播地址 (240.0.0.0/4)", ipaddress.IPv4Network("240.0.0.0/4")),
)

# 海外敏感服务与国际服锚点拦截表（Fail-Closed，严禁与任何旁路 CIDR 存在 overlaps）
OVERSEAS_PROTECTED_NETWORKS: tuple[tuple[str, ipaddress.IPv4Network], ...] = (
    # Google / Google DNS / GCP
    ("Google Public DNS", ipaddress.IPv4Network("8.8.8.8/32")),
    ("Google Public DNS", ipaddress.IPv4Network("8.8.4.4/32")),
    ("Google Core", ipaddress.IPv4Network("142.250.0.0/15")),
    ("Google Core", ipaddress.IPv4Network("172.217.0.0/16")),
    ("Google Core", ipaddress.IPv4Network("216.58.192.0/19")),
    ("Google Cloud", ipaddress.IPv4Network("34.0.0.0/9")),
    ("Google Cloud", ipaddress.IPv4Network("35.184.0.0/13")),
    # Cloudflare
    ("Cloudflare DNS", ipaddress.IPv4Network("1.1.1.1/32")),
    ("Cloudflare DNS", ipaddress.IPv4Network("1.0.0.1/32")),
    ("Cloudflare Edge", ipaddress.IPv4Network("104.16.0.0/12")),
    ("Cloudflare Edge", ipaddress.IPv4Network("162.159.0.0/16")),
    ("Cloudflare Edge", ipaddress.IPv4Network("162.158.0.0/15")),
    ("Cloudflare Edge", ipaddress.IPv4Network("172.64.0.0/13")),
    # Anthropic / OpenAI
    ("Anthropic / Claude", ipaddress.IPv4Network("160.79.104.0/23")),
    ("OpenAI", ipaddress.IPv4Network("23.98.142.176/28")),
    # GitHub
    ("GitHub", ipaddress.IPv4Network("140.82.112.0/20")),
    ("GitHub", ipaddress.IPv4Network("192.30.252.0/22")),
    ("GitHub Pages", ipaddress.IPv4Network("185.199.108.0/22")),
    ("GitHub Edge", ipaddress.IPv4Network("20.27.177.113/32")),
    ("GitHub Edge", ipaddress.IPv4Network("20.205.243.166/32")),
    # Riot 国际服 / VALORANT 常见探针与核心段
    ("Riot 国际服", ipaddress.IPv4Network("104.160.131.0/24")),
    ("Riot 国际服", ipaddress.IPv4Network("104.160.141.0/24")),
    ("Riot 国际服", ipaddress.IPv4Network("104.160.142.0/24")),
    ("Riot 国际服", ipaddress.IPv4Network("104.160.152.0/24")),
    ("Riot 国际服", ipaddress.IPv4Network("162.249.72.0/21")),
    ("Riot 国际服", ipaddress.IPv4Network("192.207.0.0/16")),
)

# 虚拟网卡排除关键词（复用并扩展 tune_udp_gaming.py 规则）
VIRTUAL_ADAPTER_KEYWORDS: tuple[str, ...] = (
    "clash",
    "mihomo",
    "wintun",
    "sing-tun",
    "tun",
    "vmware",
    "vmnet",
    "vethernet",
    "wsl",
    "hyper-v",
    "virtual",
    "bluetooth",
    "蓝牙",
    "loopback",
    "tailscale",
    "zerotier",
    "wireguard",
    "tap-windows",
    "radmin",
    "hamachi",
    "npcap",
)

WIRELESS_ADAPTER_KEYWORDS: tuple[str, ...] = (
    "wi-fi",
    "wifi",
    "wireless",
    "wlan",
    "802.11",
    "ax200",
    "ax201",
    "ax210",
    "ax211",
    "rz616",
    "mt7921",
    "mt7922",
)


@dataclass(frozen=True)
class BypassAppTemplate:
    """支持物理路由旁路的应用模板数据模型。"""

    id: str
    name: str
    category: str
    description: str
    bypass_cidrs: tuple[str, ...]
    probe_domains: tuple[str, ...] = ()
    bypass_cidr_notes: dict[str, str] | None = None
    source: str = ""


@dataclass(frozen=True)
class PhysicalGateway:
    """当前活跃物理网卡及其 IPv4 默认网关。"""

    adapter_name: str
    interface_index: int
    next_hop: str
    route_metric: int = 0
    interface_metric: int = 0
    link_speed: str = ""
    interface_description: str = ""
    status: str = "Up"


# ============================================================================
# 2. 路径、编码、命令执行与基础工具
# ============================================================================


def _safe_print(*args: Any, **kwargs: Any) -> None:
    if sys.stdout is not None:
        print(*args, **kwargs)


def _safe_err(*args: Any, **kwargs: Any) -> None:
    stream = sys.stderr if sys.stderr is not None else sys.stdout
    if stream is not None:
        print(*args, file=stream, **kwargs)


def default_state_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "net-guard-kit" / "route_bypass_state.json"


def default_temp_log_dir() -> Path:
    return Path(tempfile.gettempdir()) / "net-guard-kit-logs"


def _decode_console_bytes(raw: bytes | None) -> str:
    if not raw:
        return ""
    for enc in ("utf-8-sig", "utf-8", locale.getpreferredencoding(False) or "gbk", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _no_window_flags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def run_cmd(cmd: list[str], timeout: int = 25) -> tuple[int, str, str]:
    try:
        kwargs: dict[str, Any] = {
            "capture_output": True,
            "timeout": timeout,
        }
        if os.name == "nt":
            kwargs["creationflags"] = _no_window_flags()
        proc = subprocess.run(cmd, **kwargs)
        return (
            proc.returncode,
            _decode_console_bytes(proc.stdout).strip(),
            _decode_console_bytes(proc.stderr).strip(),
        )
    except subprocess.TimeoutExpired:
        return 124, "", f"命令执行超时 (>{timeout}s): {' '.join(cmd)}"
    except OSError as exc:
        return 127, "", f"无法执行命令 {' '.join(cmd)}: {exc}"


def encode_powershell_command(script: str) -> str:
    """为 PowerShell 脚本注入 UTF-8 输出前缀并编码为 UTF-16LE Base64（-EncodedCommand）。"""
    utf8_prefix = (
        "$utf8 = New-Object System.Text.UTF8Encoding($false); "
        "[Console]::InputEncoding = $utf8; "
        "[Console]::OutputEncoding = $utf8; "
        "$OutputEncoding = $utf8; "
    )
    return base64.b64encode((utf8_prefix + script).encode("utf-16-le")).decode("ascii")


def run_ps(script: str, timeout: int = 25) -> tuple[int, str, str]:
    encoded = encode_powershell_command(script)
    return run_cmd(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
        timeout=timeout,
    )


def run_ps_json(script: str, timeout: int = 25, expect_list: bool = False) -> tuple[bool, Any, str]:
    rc, out, err = run_ps(script, timeout=timeout)
    if not out:
        return (rc == 0), ([] if expect_list else {}), err
    try:
        data = json.loads(out)
    except json.JSONDecodeError as exc:
        return False, ([] if expect_list else {}), f"JSONDecodeError: {exc}"
    if expect_list and isinstance(data, dict):
        data = [data]
    return True, data, err


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        ps = (
            "([Security.Principal.WindowsPrincipal]"
            "[Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole("
            "[Security.Principal.WindowsBuiltInRole]::Administrator)"
        )
        _, out, _ = run_ps(ps, timeout=10)
        return out.strip().lower() == "true"


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def parse_csv_tokens(raw: str | None) -> list[str]:
    if not raw:
        return []
    seen: set[str] = set()
    items: list[str] = []
    for part in raw.split(","):
        tok = part.strip()
        if tok and tok.lower() not in seen:
            seen.add(tok.lower())
            items.append(tok)
    return items


def _find_pythonw() -> str:
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe":
        return str(py)
    cand = py.with_name("pythonw.exe")
    return str(cand) if cand.exists() else str(py)


# ============================================================================
# 3. Fail-Closed CIDR 安全闸门与模板库加载
# ============================================================================


def validate_bypass_cidr(raw_cidr: str) -> ipaddress.IPv4Network:
    """Fail-Closed 校验旁路 IPv4 CIDR，任一违规立即抛出 ValueError。

    规则：
    1. 必须是合法标准 IPv4 CIDR（ipaddress.ip_network(..., strict=False)），拒绝 IPv6；
    2. 前缀长度必须在 [12, 32] 之间（拒绝 /8, /10, /11 等过宽网段）；
    3. 拒绝任何非公网/私网/回环/链路本地/CGNAT/Fake-IP/组播/保留网段；
    4. 拒绝与内置海外敏感服务/国际服锚点网段存在 overlaps()。
    """
    if not isinstance(raw_cidr, str):
        raise ValueError(f"CIDR 必须为字符串，收到: {type(raw_cidr).__name__}")
    cleaned = raw_cidr.strip()
    if not cleaned:
        raise ValueError("CIDR 不能为空")
    if "/" not in cleaned:
        raise ValueError(f"CIDR 必须显式包含前缀长度（如 x.x.0.0/16）: {cleaned!r}")
    try:
        net = ipaddress.ip_network(cleaned, strict=False)
    except ValueError as exc:
        raise ValueError(f"非法 CIDR 格式 {cleaned!r}: {exc}") from exc

    if not isinstance(net, ipaddress.IPv4Network):
        raise ValueError(f"仅支持 IPv4 旁路 CIDR，拒绝 IPv6: {cleaned!r}")

    if not (MIN_BYPASS_PREFIX_LEN <= net.prefixlen <= MAX_BYPASS_PREFIX_LEN):
        raise ValueError(
            f"CIDR 前缀长度 /{net.prefixlen} 超出安全范围 [/{MIN_BYPASS_PREFIX_LEN}, /{MAX_BYPASS_PREFIX_LEN}]"
            f"（Fail-Closed 拒绝过宽网段）: {net}"
        )

    for reason, bad_net in NON_PUBLIC_NETWORKS:
        if net.overlaps(bad_net):
            raise ValueError(f"CIDR {net} 与非公网/保留段重叠 [{reason}]（Fail-Closed 拒绝）")

    if (
        net.is_private
        or net.is_loopback
        or net.is_link_local
        or net.is_multicast
        or net.is_reserved
        or net.is_unspecified
        or not net.is_global
    ):
        raise ValueError(f"CIDR {net} 非公网可路由段（Fail-Closed 拒绝）")

    for label, overseas_net in OVERSEAS_PROTECTED_NETWORKS:
        if net.overlaps(overseas_net):
            raise ValueError(
                f"CIDR {net} 与海外敏感保护段 {overseas_net} ({label}) 存在重叠（Fail-Closed 拒绝）"
            )

    return net


def is_valid_bypass_cidr(raw_cidr: str) -> tuple[bool, str]:
    """返回 (是否通过校验, 规范化 CIDR 或拒绝原因)。"""
    try:
        net = validate_bypass_cidr(raw_cidr)
        return True, str(net)
    except ValueError as exc:
        return False, str(exc)


def representative_ip_for_cidr(cidr: str) -> str:
    """为指定 IPv4 CIDR 选择一个用于 Find-NetRoute 探测的代表 IP。"""
    net = ipaddress.IPv4Network(cidr, strict=False)
    if net.prefixlen >= 31:
        return str(net.network_address)
    return str(net.network_address + 1)


def _as_str_tuple(raw: Any, field: str, app_id: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise ValueError(f"模板 {app_id!r} 字段 {field!r} 必须为字符串数组")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        s = item.strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return tuple(out)


def _load_single_bypass_registry(path: Path) -> list[BypassAppTemplate]:
    if not path.exists():
        raise FileNotFoundError(f"模板库文件不存在: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("apps"), list):
        raise ValueError(f"模板库 {path} 格式无效：顶层必须包含 'apps' 数组")

    templates: list[BypassAppTemplate] = []
    for idx, item in enumerate(data["apps"]):
        if not isinstance(item, dict):
            raise ValueError(f"模板库 {path} 第 {idx} 项不是对象")
        raw_cidrs = item.get("bypass_cidrs")
        if raw_cidrs is None:
            continue
        app_id = str(item.get("id", "")).strip()
        if not _APP_ID_RE.match(app_id):
            raise ValueError(f"模板库 {path} 第 {idx} 项包含非法 ID: {app_id!r}")
        cidr_tokens = _as_str_tuple(raw_cidrs, "bypass_cidrs", app_id)
        if not cidr_tokens:
            continue

        norm_cidrs: list[str] = []
        seen_cidrs: set[str] = set()
        for raw_c in cidr_tokens:
            net = validate_bypass_cidr(raw_c)
            norm = str(net)
            if norm not in seen_cidrs:
                seen_cidrs.add(norm)
                norm_cidrs.append(norm)

        probe_domains = _as_str_tuple(item.get("probe_domains"), "probe_domains", app_id)
        raw_notes = item.get("bypass_cidr_notes")
        notes: dict[str, str] = {}
        if isinstance(raw_notes, dict):
            for k, v in raw_notes.items():
                if isinstance(k, str) and isinstance(v, str):
                    notes[k.strip()] = v.strip()

        templates.append(
            BypassAppTemplate(
                id=app_id,
                name=str(item.get("name", app_id)).strip() or app_id,
                category=str(item.get("category", "app-cn")).strip() or "app-cn",
                description=str(item.get("description", "")).strip(),
                bypass_cidrs=tuple(norm_cidrs),
                probe_domains=probe_domains,
                bypass_cidr_notes=notes or None,
                source=path.name,
            )
        )
    return templates


def load_bypass_registry(
    extra_registries: list[Path] | None = None,
    builtin_path: Path = DEFAULT_REGISTRY_PATH,
    include_builtin: bool = True,
) -> dict[str, BypassAppTemplate]:
    """加载声明了 bypass_cidrs 的应用模板；支持 --registry 覆盖或追加。"""
    registry: dict[str, BypassAppTemplate] = {}
    files: list[Path] = []
    if include_builtin:
        files.append(builtin_path)
    if extra_registries:
        files.extend(extra_registries)
    for path in files:
        for tpl in _load_single_bypass_registry(path):
            registry[tpl.id] = tpl
    return registry


# ============================================================================
# 4. 动态物理默认网卡与网关解析（离线纯函数 + Windows 实时探测）
# ============================================================================


def is_virtual_adapter(row: dict[str, Any]) -> bool:
    """判断网卡是否为虚拟网卡（Clash/WinTun/VMware/WSL/Hyper-V/Bluetooth 等）。"""
    text = f"{row.get('Name', '')} {row.get('InterfaceDescription', '')}".lower()
    if any(k in text for k in VIRTUAL_ADAPTER_KEYWORDS):
        return True
    pnp = str(row.get("PnPDeviceID") or "").upper()
    if pnp.startswith(("ROOT\\", "SWD\\WINTUN\\", "BTH\\")):
        return True
    if row.get("ConnectorPresent") is False:
        return True
    return False


def is_wireless_adapter(row: dict[str, Any]) -> bool:
    media = f"{row.get('MediaType', '')} {row.get('PhysicalMediaType', '')}".lower()
    if "802.11" in media or "wireless" in media:
        return True
    text = f"{row.get('Name', '')} {row.get('InterfaceDescription', '')}".lower()
    return any(k in text for k in WIRELESS_ADAPTER_KEYWORDS)


def _is_valid_gateway_ipv4(ip_str: str | None) -> bool:
    if not ip_str:
        return False
    try:
        addr = ipaddress.IPv4Address(ip_str.strip())
    except ValueError:
        return False
    if addr.is_unspecified or addr.is_loopback or addr.is_multicast:
        return False
    # 排除 Clash Fake-IP 段（如 198.18.0.2）
    if addr in ipaddress.IPv4Network("198.18.0.0/15"):
        return False
    return True


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def select_physical_gateway(
    adapters: list[dict[str, Any]],
    default_routes: list[dict[str, Any]],
    adapter_override: str | None = None,
) -> PhysicalGateway | None:
    """从网卡快照与 IPv4 默认路由 (0.0.0.0/0) 中选出跃点最低的活跃物理网卡及默认网关。"""
    adapter_by_idx: dict[int, dict[str, Any]] = {}
    for row in adapters:
        idx = _safe_int(row.get("InterfaceIndex"), -1)
        if idx >= 0:
            adapter_by_idx[idx] = row

    override_low = adapter_override.strip().lower() if adapter_override else None
    candidates: list[tuple[tuple[int, int, int, int, int, int], PhysicalGateway]] = []

    for rt in default_routes:
        prefix = str(rt.get("DestinationPrefix") or "0.0.0.0/0").strip()
        if prefix != "0.0.0.0/0":
            continue
        next_hop = str(rt.get("NextHop") or "").strip()
        if not _is_valid_gateway_ipv4(next_hop):
            continue

        if_idx = _safe_int(rt.get("InterfaceIndex"), -1)
        if if_idx < 0:
            continue
        ad = adapter_by_idx.get(if_idx)
        alias = str(rt.get("InterfaceAlias") or (ad.get("Name") if ad else "") or "").strip()

        if override_low is not None:
            ad_name = str((ad.get("Name") if ad else alias) or "").strip()
            if ad_name.lower() != override_low and alias.lower() != override_low:
                continue
        else:
            if ad is None:
                # 若无适配器元数据，按别名关键词兜底过滤虚拟网卡
                if any(k in alias.lower() for k in VIRTUAL_ADAPTER_KEYWORDS):
                    continue
            else:
                if is_virtual_adapter(ad):
                    continue

        status = str((ad.get("Status") if ad else "Up") or "Up").strip()
        status_rank = 0 if status.lower() == "up" else 1
        # 默认未传 --adapter 时仅接受活跃（Up）物理网卡
        if override_low is None and status_rank != 0:
            continue

        route_metric = _safe_int(rt.get("RouteMetric"), 0)
        iface_metric = _safe_int(rt.get("InterfaceMetric"), 0)
        total_metric = route_metric + iface_metric
        wired_rank = 1 if (ad is not None and is_wireless_adapter(ad)) else 0

        gw = PhysicalGateway(
            adapter_name=str((ad.get("Name") if ad else alias) or f"if{if_idx}"),
            interface_index=if_idx,
            next_hop=next_hop,
            route_metric=route_metric,
            interface_metric=iface_metric,
            link_speed=str((ad.get("LinkSpeed") if ad else "") or ""),
            interface_description=str((ad.get("InterfaceDescription") if ad else "") or ""),
            status=status,
        )
        sort_key = (status_rank, total_metric, route_metric, iface_metric, wired_rank, if_idx)
        candidates.append((sort_key, gw))

    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[0][1]


def probe_adapters_and_default_routes() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """单次 PowerShell 调用获取全部网卡与 IPv4 默认路由 (0.0.0.0/0)。"""
    ps = (
        "$adapters = @(Get-NetAdapter -ErrorAction SilentlyContinue | Select-Object "
        "Name, InterfaceDescription, InterfaceIndex, Status, LinkSpeed, MediaType, "
        "PhysicalMediaType, ConnectorPresent, PnPDeviceID); "
        "$routes = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' "
        "-ErrorAction SilentlyContinue | Select-Object DestinationPrefix, InterfaceIndex, "
        "InterfaceAlias, NextHop, RouteMetric, InterfaceMetric, PolicyStore); "
        "[PSCustomObject]@{ adapters = $adapters; default_routes = $routes } | ConvertTo-Json -Depth 4 -Compress"
    )
    ok, data, _ = run_ps_json(ps, timeout=25, expect_list=False)
    if not ok or not isinstance(data, dict):
        return [], []
    adapters = data.get("adapters") or []
    routes = data.get("default_routes") or []
    if isinstance(adapters, dict):
        adapters = [adapters]
    if isinstance(routes, dict):
        routes = [routes]
    return adapters, routes


def resolve_physical_gateway(adapter_override: str | None = None) -> PhysicalGateway | None:
    """实时解析当前活跃物理网卡与默认网关。"""
    adapters, routes = probe_adapters_and_default_routes()
    return select_physical_gateway(adapters, routes, adapter_override=adapter_override)


# ============================================================================
# 5. 状态持久化（%LOCALAPPDATA%\net-guard-kit\route_bypass_state.json）
# ============================================================================


def empty_state() -> dict[str, Any]:
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "enabled_apps": [],
        "extra_cidrs": [],
        "adapter_override": None,
        "adapter_name": None,
        "interface_index": None,
        "next_hop": None,
        "managed_cidrs": [],
        "updated_at": None,
    }


def load_state(state_path: Path) -> dict[str, Any]:
    if not state_path.exists():
        return empty_state()
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return empty_state()
    except (OSError, json.JSONDecodeError):
        return empty_state()
    merged = empty_state()
    merged.update(raw)
    merged["enabled_apps"] = [str(x).strip() for x in (merged.get("enabled_apps") or []) if str(x).strip()]
    merged["extra_cidrs"] = [str(x).strip() for x in (merged.get("extra_cidrs") or []) if str(x).strip()]
    merged["managed_cidrs"] = [str(x).strip() for x in (merged.get("managed_cidrs") or []) if str(x).strip()]
    return merged


def save_state(state_path: Path, state: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(state)
    payload["schema_version"] = STATE_SCHEMA_VERSION
    payload["updated_at"] = payload.get("updated_at") or datetime.datetime.now().isoformat(timespec="seconds")
    state_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


# ============================================================================
# 6. probe_domains 动态感知 + 路由计划构建
# ============================================================================


def resolve_probe_domains_to_cidrs(
    domains: list[str] | tuple[str, ...],
    *,
    existing_cidrs: set[str] | None = None,
    max_workers: int = 8,
) -> dict[str, Any]:
    """并行只读 DNS 解析模板 probe_domains，将新发现的公网 IP 归纳为合规 /16 推荐段。

    任何解析失败均安静跳过，不阻断主流程；所有新发现 /16 均强制通过 validate_bypass_cidr 校验。
    """
    unique_domains = list(dict.fromkeys(d.strip().lower() for d in domains if d and d.strip()))
    if not unique_domains:
        return {"resolved": {}, "discovered_cidrs": [], "rejected": []}

    existing_nets = [ipaddress.IPv4Network(c, strict=False) for c in (existing_cidrs or set())]

    def _lookup(host: str) -> tuple[str, list[str]]:
        try:
            infos = socket.getaddrinfo(host, 443, socket.AF_INET)
            addrs = sorted({info[4][0] for info in infos})
            return host, addrs
        except OSError:
            return host, []

    resolved: dict[str, list[str]] = {}
    discovered: list[str] = []
    discovered_seen: set[str] = set()
    rejected: list[dict[str, str]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(unique_domains))) as pool:
        for host, addrs in pool.map(_lookup, unique_domains):
            if not addrs:
                continue
            resolved[host] = addrs
            for ip_str in addrs:
                try:
                    ip_obj = ipaddress.IPv4Address(ip_str)
                except ValueError:
                    continue
                if any(ip_obj in net for net in existing_nets):
                    continue
                cand_cidr = str(ipaddress.IPv4Network(f"{ip_str}/16", strict=False))
                if cand_cidr in discovered_seen:
                    continue
                ok, res = is_valid_bypass_cidr(cand_cidr)
                if ok:
                    discovered_seen.add(res)
                    discovered.append(res)
                    existing_nets.append(ipaddress.IPv4Network(res, strict=False))
                else:
                    rejected.append({"domain": host, "ip": ip_str, "candidate": cand_cidr, "reason": res})

    return {
        "resolved": resolved,
        "discovered_cidrs": discovered,
        "rejected": rejected,
    }


def collect_target_cidrs(
    app_ids: list[str],
    registry: dict[str, BypassAppTemplate],
    extra_cidrs: list[str] | None = None,
    *,
    include_probe_domains: bool = True,
) -> tuple[list[str], dict[str, str], dict[str, Any]]:
    """汇总并 Fail-Closed 校验所有目标 CIDR，返回 (去重保序 CIDR 列表, 来源映射, probe_domains 报告)。"""
    ordered: list[str] = []
    sources: dict[str, str] = {}
    probe_domains: list[str] = []

    for app_id in app_ids:
        tpl = registry.get(app_id)
        if tpl is None:
            available = ", ".join(sorted(registry.keys())) or "<无>"
            raise ValueError(f"未找到声明了 bypass_cidrs 的模板 {app_id!r}（可用模板: {available}）")
        for cidr in tpl.bypass_cidrs:
            norm = str(validate_bypass_cidr(cidr))
            if norm not in sources:
                ordered.append(norm)
                sources[norm] = f"template:{app_id}"
        probe_domains.extend(tpl.probe_domains)

    for raw_extra in extra_cidrs or []:
        norm = str(validate_bypass_cidr(raw_extra))
        if norm not in sources:
            ordered.append(norm)
            sources[norm] = "extra-cidr"

    probe_report: dict[str, Any] = {"resolved": {}, "discovered_cidrs": [], "rejected": []}
    if include_probe_domains and probe_domains:
        probe_report = resolve_probe_domains_to_cidrs(probe_domains, existing_cidrs=set(ordered))
        for disc in probe_report["discovered_cidrs"]:
            norm = str(validate_bypass_cidr(disc))
            if norm not in sources:
                ordered.append(norm)
                sources[norm] = "probe-domain"

    return ordered, sources, probe_report


def build_apply_route_plan(
    *,
    app_ids: list[str],
    extra_cidrs: list[str],
    target_cidrs: list[str],
    sources: dict[str, str],
    gateway: PhysicalGateway,
    previous_state: dict[str, Any],
    mode: str = "apply",
    adapter_override: str | None = None,
) -> dict[str, Any]:
    """构建非持久物理路由同步计划（纯函数，易于离线单测）。"""
    prev_managed = [str(c).strip() for c in (previous_state.get("managed_cidrs") or []) if str(c).strip()]
    target_set = set(target_cidrs)
    stale_cidrs = [c for c in prev_managed if c not in target_set]

    return {
        "mode": mode,
        "enabled_apps": list(app_ids),
        "extra_cidrs": [str(validate_bypass_cidr(c)) for c in extra_cidrs],
        "adapter_override": adapter_override,
        "gateway": asdict(gateway),
        "policy_store": "ActiveStore",
        "route_metric": BYPASS_ROUTE_METRIC,
        "remove_stale_cidrs": stale_cidrs,
        "upsert_cidrs": list(target_cidrs),
        "sources": dict(sources),
        "needs_admin": True,
    }


def build_clear_route_plan(
    state: dict[str, Any],
    registry: dict[str, BypassAppTemplate] | None = None,
) -> dict[str, Any]:
    """构建 --clear 清理计划（纯函数）。"""
    cidrs: list[str] = []
    seen: set[str] = set()

    for raw in state.get("managed_cidrs") or []:
        ok, norm = is_valid_bypass_cidr(str(raw))
        if ok and norm not in seen:
            seen.add(norm)
            cidrs.append(norm)

    if registry:
        for app_id in state.get("enabled_apps") or []:
            tpl = registry.get(app_id)
            if not tpl:
                continue
            for c in tpl.bypass_cidrs:
                ok, norm = is_valid_bypass_cidr(c)
                if ok and norm not in seen:
                    seen.add(norm)
                    cidrs.append(norm)

    for raw in state.get("extra_cidrs") or []:
        ok, norm = is_valid_bypass_cidr(str(raw))
        if ok and norm not in seen:
            seen.add(norm)
            cidrs.append(norm)

    return {
        "mode": "clear",
        "policy_store": "ActiveStore",
        "remove_cidrs": cidrs,
        "previous_enabled_apps": list(state.get("enabled_apps") or []),
        "needs_admin": bool(cidrs),
    }


# ============================================================================
# 7. 非持久 ActiveStore 路由读写与 Find-NetRoute 实测验证
# ============================================================================


def build_apply_routes_ps_script(plan: dict[str, Any]) -> str:
    """生成批量同步 ActiveStore 非持久路由的 PowerShell 脚本（纯函数，绝不使用 PersistentStore）。"""
    gw = plan["gateway"]
    if_idx = int(gw["interface_index"])
    next_hop = str(ipaddress.IPv4Address(gw["next_hop"]))
    metric = int(plan.get("route_metric", BYPASS_ROUTE_METRIC))

    stale_list = [str(validate_bypass_cidr(c)) for c in plan.get("remove_stale_cidrs") or []]
    upsert_list = [str(validate_bypass_cidr(c)) for c in plan.get("upsert_cidrs") or []]

    stale_ps = "@(" + ", ".join(_ps_quote(c) for c in stale_list) + ")"
    upsert_ps = "@(" + ", ".join(_ps_quote(c) for c in upsert_list) + ")"

    return (
        "$results = New-Object System.Collections.ArrayList; "
        f"$stale = {stale_ps}; "
        "foreach ($c in $stale) { "
        "  try { "
        "    $ex = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix $c -PolicyStore ActiveStore -ErrorAction SilentlyContinue); "
        "    if ($ex.Count -gt 0) { "
        "      Remove-NetRoute -AddressFamily IPv4 -DestinationPrefix $c -PolicyStore ActiveStore -Confirm:$false -ErrorAction Stop; "
        "      [void]$results.Add([PSCustomObject]@{ action='remove_stale'; cidr=$c; ok=$true; message='已清理旧受管路由' }); "
        "    } "
        "  } catch { "
        "    [void]$results.Add([PSCustomObject]@{ action='remove_stale'; cidr=$c; ok=$false; message=$_.Exception.Message }); "
        "  } "
        "} "
        f"$targets = {upsert_ps}; "
        "foreach ($c in $targets) { "
        "  try { "
        "    $old = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix $c -PolicyStore ActiveStore -ErrorAction SilentlyContinue); "
        "    if ($old.Count -gt 0) { "
        "      Remove-NetRoute -AddressFamily IPv4 -DestinationPrefix $c -PolicyStore ActiveStore -Confirm:$false -ErrorAction SilentlyContinue; "
        "    } "
        f"    New-NetRoute -AddressFamily IPv4 -DestinationPrefix $c -InterfaceIndex {if_idx} "
        f"-NextHop {_ps_quote(next_hop)} -RouteMetric {metric} -PolicyStore ActiveStore -ErrorAction Stop | Out-Null; "
        f"    [void]$results.Add([PSCustomObject]@{{ action='upsert'; cidr=$c; ok=$true; message='已写入 ActiveStore -> if={if_idx} gw={next_hop}' }}); "
        "  } catch { "
        "    [void]$results.Add([PSCustomObject]@{ action='upsert'; cidr=$c; ok=$false; message=$_.Exception.Message }); "
        "  } "
        "} "
        "$results | ConvertTo-Json -Depth 4 -Compress"
    )


def build_clear_routes_ps_script(cidrs: list[str]) -> str:
    """生成批量移除受管 ActiveStore 非持久路由的 PowerShell 脚本。"""
    safe_list = [str(validate_bypass_cidr(c)) for c in cidrs]
    arr_ps = "@(" + ", ".join(_ps_quote(c) for c in safe_list) + ")"
    return (
        "$results = New-Object System.Collections.ArrayList; "
        f"$targets = {arr_ps}; "
        "foreach ($c in $targets) { "
        "  try { "
        "    $ex = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix $c -PolicyStore ActiveStore -ErrorAction SilentlyContinue); "
        "    if ($ex.Count -gt 0) { "
        "      Remove-NetRoute -AddressFamily IPv4 -DestinationPrefix $c -PolicyStore ActiveStore -Confirm:$false -ErrorAction Stop; "
        "      [void]$results.Add([PSCustomObject]@{ action='remove'; cidr=$c; ok=$true; removed=$ex.Count; message='已移除 ActiveStore 受管路由' }); "
        "    } else { "
        "      [void]$results.Add([PSCustomObject]@{ action='remove'; cidr=$c; ok=$true; removed=0; message='路由表无此条目（已干净）' }); "
        "    } "
        "  } catch { "
        "    [void]$results.Add([PSCustomObject]@{ action='remove'; cidr=$c; ok=$false; removed=0; message=$_.Exception.Message }); "
        "  } "
        "} "
        "$results | ConvertTo-Json -Depth 4 -Compress"
    )


def execute_apply_route_plan(plan: dict[str, Any]) -> dict[str, Any]:
    ps = build_apply_routes_ps_script(plan)
    ok, data, err = run_ps_json(ps, timeout=45, expect_list=True)
    if not ok:
        return {
            "ok": False,
            "succeeded": 0,
            "failed": len(plan.get("upsert_cidrs") or []),
            "results": [{"action": "batch", "cidr": "*", "ok": False, "message": err or "PowerShell 执行失败"}],
        }
    rows = data if isinstance(data, list) else []
    succeeded = sum(1 for r in rows if r.get("ok"))
    failed = sum(1 for r in rows if not r.get("ok"))
    return {
        "ok": failed == 0,
        "succeeded": succeeded,
        "failed": failed,
        "results": rows,
    }


def execute_clear_route_plan(plan: dict[str, Any]) -> dict[str, Any]:
    cidrs = plan.get("remove_cidrs") or []
    if not cidrs:
        return {"ok": True, "succeeded": 0, "failed": 0, "results": []}
    ps = build_clear_routes_ps_script(cidrs)
    ok, data, err = run_ps_json(ps, timeout=45, expect_list=True)
    if not ok:
        return {
            "ok": False,
            "succeeded": 0,
            "failed": len(cidrs),
            "results": [{"action": "clear", "cidr": "*", "ok": False, "message": err or "PowerShell 执行失败"}],
        }
    rows = data if isinstance(data, list) else []
    succeeded = sum(1 for r in rows if r.get("ok"))
    failed = sum(1 for r in rows if not r.get("ok"))
    return {
        "ok": failed == 0,
        "succeeded": succeeded,
        "failed": failed,
        "results": rows,
    }


def verify_routes_with_find_netroute(
    cidrs: list[str],
    physical_gateway: PhysicalGateway | None = None,
) -> list[dict[str, Any]]:
    """对每条 CIDR 的代表 IP 运行 Find-NetRoute，实测是否真正命中物理网卡而非 Clash TUN。"""
    if not cidrs:
        return []
    pairs: list[tuple[str, str]] = []
    for raw in cidrs:
        ok, norm = is_valid_bypass_cidr(raw)
        if not ok:
            continue
        pairs.append((norm, representative_ip_for_cidr(norm)))
    if not pairs:
        return []

    items_ps = "@(" + ", ".join(
        f"@{{ cidr={_ps_quote(c)}; ip={_ps_quote(ip)} }}" for c, ip in pairs
    ) + ")"
    ps = (
        "$out = New-Object System.Collections.ArrayList; "
        f"$items = {items_ps}; "
        "foreach ($it in $items) { "
        "  $rt = Find-NetRoute -RemoteIPAddress $it.ip -ErrorAction SilentlyContinue | "
        "    Where-Object { $_.PSObject.Properties['DestinationPrefix'] } | Select-Object -First 1; "
        "  if ($rt) { "
        "    [void]$out.Add([PSCustomObject]@{ "
        "      cidr=$it.cidr; sample_ip=$it.ip; "
        "      matched_prefix=$rt.DestinationPrefix; "
        "      interface_index=[int]$rt.InterfaceIndex; "
        "      interface_alias=$rt.InterfaceAlias; "
        "      next_hop=$rt.NextHop; "
        "      route_metric=[int]$rt.RouteMetric "
        "    }); "
        "  } else { "
        "    [void]$out.Add([PSCustomObject]@{ "
        "      cidr=$it.cidr; sample_ip=$it.ip; matched_prefix=$null; "
        "      interface_index=$null; interface_alias=$null; next_hop=$null; route_metric=$null "
        "    }); "
        "  } "
        "} "
        "$out | ConvertTo-Json -Depth 4 -Compress"
    )
    ok, data, _ = run_ps_json(ps, timeout=35, expect_list=True)
    if not ok or not isinstance(data, list):
        return [
            {
                "cidr": c,
                "sample_ip": ip,
                "matched_prefix": None,
                "interface_index": None,
                "interface_alias": None,
                "next_hop": None,
                "route_metric": None,
                "hits_physical": False,
            }
            for c, ip in pairs
        ]

    enriched: list[dict[str, Any]] = []
    for row in data:
        alias = str(row.get("interface_alias") or "")
        next_hop = str(row.get("next_hop") or "")
        if_idx = row.get("interface_index")
        is_virtual_hit = (
            any(k in alias.lower() for k in VIRTUAL_ADAPTER_KEYWORDS)
            or not _is_valid_gateway_ipv4(next_hop)
        )
        if physical_gateway is not None:
            hits_phys = (
                if_idx == physical_gateway.interface_index
                and next_hop == physical_gateway.next_hop
                and not is_virtual_hit
            )
        else:
            hits_phys = bool(alias) and not is_virtual_hit
        enriched.append(
            {
                "cidr": row.get("cidr"),
                "sample_ip": row.get("sample_ip"),
                "matched_prefix": row.get("matched_prefix"),
                "interface_index": if_idx,
                "interface_alias": alias,
                "next_hop": next_hop,
                "route_metric": row.get("route_metric"),
                "hits_physical": hits_phys,
            }
        )
    return enriched


# ============================================================================
# 8. Windows 计划任务管理（NetGuardKit-Route-Bypass）
# ============================================================================


def build_task_command(
    action: str,
    *,
    script_path: Path | None = None,
    pythonw_path: str | None = None,
    state_file: Path | None = None,
) -> list[str]:
    """构造 Windows 计划任务 schtasks 命令列表（纯函数，便于单测）。"""
    if action == "install":
        py_exec = pythonw_path or _find_pythonw()
        target_script = str((script_path or Path(__file__)).resolve())
        tr_args = [py_exec, target_script, "--sync", "--no-uac"]
        if state_file is not None:
            tr_args.extend(["--state-file", str(state_file)])
        tr_cmd = subprocess.list2cmdline(tr_args)
        return [
            "schtasks",
            "/Create",
            "/TN",
            TASK_NAME,
            "/SC",
            "ONLOGON",
            "/DELAY",
            "0000:30",
            "/RL",
            "HIGHEST",
            "/F",
            "/TR",
            tr_cmd,
        ]
    if action == "uninstall":
        return ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]
    if action == "query":
        return ["schtasks", "/Query", "/TN", TASK_NAME, "/V", "/FO", "LIST"]
    raise ValueError(f"不支持的计划任务动作: {action!r}")


def query_scheduled_task() -> dict[str, Any]:
    """只读查询 NetGuardKit-Route-Bypass 计划任务安装状态。"""
    ps = (
        f"$t = Get-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -ErrorAction SilentlyContinue; "
        "if (-not $t) { "
        "  [PSCustomObject]@{ installed=$false; name=$null; state=$null; run_level=$null; execute=$null; arguments=$null } | ConvertTo-Json -Compress "
        "} else { "
        "  $act = $t.Actions | Select-Object -First 1; "
        "  [PSCustomObject]@{ "
        "    installed=$true; "
        "    name=$t.TaskName; "
        "    state=[string]$t.State; "
        "    run_level=[string]$t.Principal.RunLevel; "
        "    execute=$act.Execute; "
        "    arguments=$act.Arguments "
        "  } | ConvertTo-Json -Compress "
        "}"
    )
    ok, data, err = run_ps_json(ps, timeout=15, expect_list=False)
    if ok and isinstance(data, dict) and "installed" in data:
        return data
    # 兜底：Get-ScheduledTask 不可用时回退 schtasks /Query
    rc, _, _ = run_cmd(build_task_command("query"), timeout=15)
    return {
        "installed": rc == 0,
        "name": TASK_NAME if rc == 0 else None,
        "state": "Ready" if rc == 0 else None,
        "run_level": None,
        "execute": None,
        "arguments": None,
        "error": err or None,
    }


def install_scheduled_task(state_file: Path | None = None) -> tuple[bool, str]:
    """安装或更新 NetGuardKit-Route-Bypass 计划任务（开机登录后延迟 30s 最高权限无窗运行 --sync）。"""
    cmd = build_task_command("install", state_file=state_file)
    rc, out, err = run_cmd(cmd, timeout=20)
    if rc != 0:
        return False, f"创建计划任务 {TASK_NAME} 失败 (rc={rc}): {err or out}"
    # 兼容笔记本电池供电启动：放宽电池限制（失败不阻断）
    ps_battery = (
        f"$t = Get-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -ErrorAction SilentlyContinue; "
        "if ($t) { "
        "  $t.Settings.DisallowStartIfOnBatteries = $false; "
        "  $t.Settings.StopIfGoingOnBatteries = $false; "
        "  Set-ScheduledTask -InputObject $t -ErrorAction SilentlyContinue | Out-Null; "
        "}"
    )
    run_ps(ps_battery, timeout=15)
    return True, f"已安装计划任务 {TASK_NAME}（登录后延迟 30 秒，RL HIGHEST 无窗口执行 --sync）"


def uninstall_scheduled_task() -> tuple[bool, str]:
    status = query_scheduled_task()
    if not status.get("installed"):
        return True, f"计划任务 {TASK_NAME} 未安装（无需卸载）"
    rc, out, err = run_cmd(build_task_command("uninstall"), timeout=20)
    if rc != 0:
        return False, f"卸载计划任务 {TASK_NAME} 失败 (rc={rc}): {err or out}"
    return True, f"已卸载计划任务 {TASK_NAME}"


# ============================================================================
# 9. --probe-lol-logs 纯只读对局日志探查与覆盖率分析
# ============================================================================


def discover_lol_logs_dirs() -> list[Path]:
    """自动探测常见盘符下的国服 LOL GameLogs 目录。"""
    rel_candidates = (
        Path("WeGameApps") / "英雄联盟" / "Game" / "Logs" / "GameLogs",
        Path("Program Files") / "WeGameApps" / "英雄联盟" / "Game" / "Logs" / "GameLogs",
        Path("Program Files (x86)") / "WeGameApps" / "英雄联盟" / "Game" / "Logs" / "GameLogs",
        Path("英雄联盟") / "Game" / "Logs" / "GameLogs",
        Path("Riot Games") / "League of Legends" / "Logs" / "GameLogs",
    )
    found: list[Path] = []
    seen: set[str] = set()
    for drive in ("C", "D", "E", "F", "G", "H"):
        root = Path(f"{drive}:\\")
        if not root.exists():
            continue
        for rel in rel_candidates:
            cand = root / rel
            if cand.is_dir():
                key = os.path.normcase(str(cand.resolve()))
                if key not in seen:
                    seen.add(key)
                    found.append(cand)
    return found


def _classify_non_public_ip(ip_obj: ipaddress.IPv4Address) -> str | None:
    for reason, bad_net in NON_PUBLIC_NETWORKS:
        if ip_obj in bad_net:
            return reason
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    ):
        return "非公网地址"
    return None


def _extract_peer_ips_from_file(path: Path) -> tuple[collections.Counter[str], collections.Counter[str]]:
    """从单个 LOL 日志文件提取 peer_address IPv4 计数与 lol.qq.com 域名计数。"""
    ips: collections.Counter[str] = collections.Counter()
    domains: collections.Counter[str] = collections.Counter()
    name_low = path.name.lower()

    try:
        if name_low.endswith(".csv"):
            with path.open("r", encoding="utf-8", errors="ignore", newline="") as f:
                reader = csv.DictReader(f)
                fields = reader.fieldnames or []
                peer_cols = [c for c in fields if "peer_address" in c.lower()]
                if not peer_cols:
                    return ips, domains
                for row in reader:
                    for col in peer_cols:
                        raw = (row.get(col) or "").strip()
                        if not raw:
                            continue
                        host = raw.split(":", 1)[0].strip()
                        try:
                            ipaddress.IPv4Address(host)
                            ips[host] += 1
                        except ValueError:
                            pass
            return ips, domains

        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ips, domains

    for line in text.splitlines():
        for m in _LOL_DOMAIN_RE.finditer(line):
            domains[m.group(1).lower()] += 1
        low = line.lower()
        if "peer_address" in low:
            for m in re.finditer(r"peer_address[\"'=\s:,]+(\d{1,3}(?:\.\d{1,3}){3})", line, re.IGNORECASE):
                try:
                    ipaddress.IPv4Address(m.group(1))
                    ips[m.group(1)] += 1
                except ValueError:
                    pass
        elif "netlog" in name_low:
            m = re.match(r"^\s*\d+(?:\.\d+)?\s*,\s*(\d{1,3}(?:\.\d{1,3}){3})\s*,", line)
            if m:
                try:
                    ipaddress.IPv4Address(m.group(1))
                    ips[m.group(1)] += 1
                except ValueError:
                    pass
    return ips, domains


def probe_lol_logs(
    logs_dir: Path,
    bypass_cidrs: tuple[str, ...] | list[str],
    *,
    probe_domains: tuple[str, ...] | list[str] = (),
    enable_dns_probe: bool = True,
) -> dict[str, Any]:
    """扫描 LOL GameLogs 目录并计算当前 bypass_cidrs 对历史对局公网 IP 的覆盖率。"""
    if not logs_dir.exists() or not logs_dir.is_dir():
        raise FileNotFoundError(f"LOL 日志目录不存在: {logs_dir}")

    networks = [ipaddress.IPv4Network(str(validate_bypass_cidr(c)), strict=False) for c in bypass_cidrs]
    total_samples: collections.Counter[str] = collections.Counter()
    ip_files: dict[str, set[str]] = collections.defaultdict(set)
    domains_counter: collections.Counter[str] = collections.Counter()

    files_scanned = 0
    netstats_files = 0
    for path in sorted(logs_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in (".csv", ".txt", ".log"):
            continue
        files_scanned += 1
        if path.name.lower().endswith("_netstats.csv"):
            netstats_files += 1
        file_ips, file_doms = _extract_peer_ips_from_file(path)
        for ip_s, cnt in file_ips.items():
            total_samples[ip_s] += cnt
            ip_files[ip_s].add(path.name)
        domains_counter.update(file_doms)

    covered_ips: list[dict[str, Any]] = []
    uncovered_ips: list[dict[str, Any]] = []
    skipped_non_public: list[dict[str, Any]] = []
    recommended_map: dict[str, dict[str, Any]] = {}

    for ip_s, samples in total_samples.most_common():
        ip_obj = ipaddress.IPv4Address(ip_s)
        non_pub_reason = _classify_non_public_ip(ip_obj)
        if non_pub_reason is not None:
            skipped_non_public.append(
                {
                    "ip": ip_s,
                    "samples": samples,
                    "files": len(ip_files[ip_s]),
                    "reason": non_pub_reason,
                }
            )
            continue

        matched_cidr = next((str(net) for net in networks if ip_obj in net), None)
        if matched_cidr is not None:
            covered_ips.append(
                {
                    "ip": ip_s,
                    "samples": samples,
                    "files": len(ip_files[ip_s]),
                    "matched_cidr": matched_cidr,
                }
            )
        else:
            rec_cidr = str(ipaddress.IPv4Network(f"{ip_s}/16", strict=False))
            safe_ok, safe_msg = is_valid_bypass_cidr(rec_cidr)
            uncovered_ips.append(
                {
                    "ip": ip_s,
                    "samples": samples,
                    "files": len(ip_files[ip_s]),
                    "recommended_cidr": rec_cidr,
                    "safe": safe_ok,
                    "safety_note": "OK" if safe_ok else safe_msg,
                }
            )
            if rec_cidr not in recommended_map:
                recommended_map[rec_cidr] = {
                    "cidr": rec_cidr,
                    "safe": safe_ok,
                    "safety_note": "OK" if safe_ok else safe_msg,
                    "sample_ips": [],
                }
            recommended_map[rec_cidr]["sample_ips"].append(ip_s)

    public_total = len(covered_ips) + len(uncovered_ips)
    covered_samples = sum(x["samples"] for x in covered_ips)
    public_samples = covered_samples + sum(x["samples"] for x in uncovered_ips)
    ip_coverage_pct = round((len(covered_ips) / public_total) * 100.0, 2) if public_total else 100.0
    sample_coverage_pct = round((covered_samples / public_samples) * 100.0, 2) if public_samples else 100.0

    # 结合历史日志出现的域名与模板 probe_domains 做可选实时 DNS 核对
    dns_probe_report: dict[str, Any] = {"resolved": {}, "discovered_cidrs": [], "rejected": []}
    if enable_dns_probe:
        all_probe_doms = list(dict.fromkeys([*probe_domains, *domains_counter.keys()]))
        if all_probe_doms:
            dns_probe_report = resolve_probe_domains_to_cidrs(
                all_probe_doms,
                existing_cidrs={str(n) for n in networks},
            )

    return {
        "logs_dir": str(logs_dir),
        "files_scanned": files_scanned,
        "netstats_files": netstats_files,
        "public_ip_count": public_total,
        "covered_ip_count": len(covered_ips),
        "uncovered_ip_count": len(uncovered_ips),
        "ip_coverage_pct": ip_coverage_pct,
        "sample_coverage_pct": sample_coverage_pct,
        "covered_ips": covered_ips,
        "uncovered_ips": uncovered_ips,
        "skipped_non_public_ips": skipped_non_public,
        "recommended_cidrs": list(recommended_map.values()),
        "observed_domains": dict(domains_counter.most_common(20)),
        "dns_probe": dns_probe_report,
    }


# ============================================================================
# 10. 标准 Windows UAC 提权（ShellExecuteExW runas + 摘要 JSON 回读）
# ============================================================================


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.wintypes.DWORD),
        ("fMask", ctypes.wintypes.ULONG),
        ("hwnd", ctypes.wintypes.HWND),
        ("lpVerb", ctypes.wintypes.LPCWSTR),
        ("lpFile", ctypes.wintypes.LPCWSTR),
        ("lpParameters", ctypes.wintypes.LPCWSTR),
        ("lpDirectory", ctypes.wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", ctypes.wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", ctypes.wintypes.LPCWSTR),
        ("hkeyClass", ctypes.wintypes.HKEY),
        ("dwHotKey", ctypes.wintypes.DWORD),
        ("hIcon", ctypes.wintypes.HANDLE),
        ("hProcess", ctypes.wintypes.HANDLE),
    ]


def run_elevated_self(
    argv: list[str],
    summary_path: Path,
    *,
    state_path: Path | None = None,
) -> tuple[int, dict[str, Any] | None, str]:
    """通过标准 Windows UAC (ShellExecuteExW runas) 提权执行自身，等待结束并回读摘要 JSON。"""
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    if summary_path.exists():
        try:
            summary_path.unlink()
        except OSError:
            pass

    extra: list[str] = []
    if state_path is not None and "--state-file" not in argv:
        extra.extend(["--state-file", str(state_path)])

    child_args = [str(Path(__file__).resolve()), *argv, *extra, "--elevated-summary", str(summary_path)]
    params = subprocess.list2cmdline(child_args)

    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    SW_HIDE = 0
    INFINITE = 0xFFFFFFFF

    sei = _SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(_SHELLEXECUTEINFOW)
    sei.fMask = SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = sys.executable
    sei.lpParameters = params
    sei.lpDirectory = str(Path.cwd())
    sei.nShow = SW_HIDE

    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = ctypes.wintypes.BOOL

    ok = shell32.ShellExecuteExW(ctypes.byref(sei))
    if not ok:
        err_code = ctypes.GetLastError()
        if err_code == 1223:
            return 1, None, "用户取消了 Windows UAC 提权授权。"
        return 1, None, f"ShellExecuteExW 提权失败 (Win32 Error={err_code})"

    exit_code = ctypes.wintypes.DWORD(1)
    if sei.hProcess:
        try:
            kernel32.WaitForSingleObject(sei.hProcess, INFINITE)
            kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(exit_code))
        finally:
            kernel32.CloseHandle(sei.hProcess)

    summary_data: dict[str, Any] | None = None
    if summary_path.exists():
        try:
            summary_data = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            summary_data = None
    return int(exit_code.value), summary_data, ""


# ============================================================================
# 11. 控制台可读报告输出
# ============================================================================


def print_list_report(registry: dict[str, BypassAppTemplate]) -> None:
    _safe_print("=" * 72)
    _safe_print(f"支持物理路由旁路的应用模板（共 {len(registry)} 个）")
    _safe_print("=" * 72)
    if not registry:
        _safe_print("  未发现声明了 bypass_cidrs 的模板。")
        return
    for tpl in registry.values():
        _safe_print(f"- {tpl.id:<16} | {tpl.name} [{tpl.category}] (来源: {tpl.source})")
        if tpl.description:
            _safe_print(f"    说明        : {tpl.description}")
        _safe_print(f"    bypass_cidrs: {len(tpl.bypass_cidrs)} 条 ({', '.join(tpl.bypass_cidrs[:6])}{' ...' if len(tpl.bypass_cidrs) > 6 else ''})")
        if tpl.probe_domains:
            _safe_print(f"    probe_domains: {len(tpl.probe_domains)} 个 ({', '.join(tpl.probe_domains[:4])}{' ...' if len(tpl.probe_domains) > 4 else ''})")


def print_status_report(payload: dict[str, Any]) -> None:
    _safe_print("=" * 72)
    _safe_print("Windows 物理路由旁路引擎状态检查（纯只读）")
    _safe_print("=" * 72)

    gw = payload.get("gateway")
    if gw:
        _safe_print(
            f"[物理默认网卡] {gw['adapter_name']} (ifIndex={gw['interface_index']}) | "
            f"默认网关={gw['next_hop']} | 跃点={gw['route_metric']}+{gw['interface_metric']} | "
            f"速率={gw.get('link_speed') or '未知'}"
        )
        if gw.get("interface_description"):
            _safe_print(f"               {gw['interface_description']}")
    else:
        _safe_print("[物理默认网卡] 未检测到可用的活跃物理网卡默认网关（可通过 --adapter 指定）")

    task = payload.get("scheduled_task") or {}
    if task.get("installed"):
        _safe_print(
            f"[计划任务]     已安装 {task.get('name')} | 状态={task.get('state')} | "
            f"权限={task.get('run_level') or '未知'}"
        )
    else:
        _safe_print(f"[计划任务]     未安装 ({TASK_NAME}) — 可执行 --install-task 开启开机自动同步")

    st = payload.get("state") or {}
    enabled_apps = st.get("enabled_apps") or []
    extra_cidrs = st.get("extra_cidrs") or []
    managed_cidrs = st.get("managed_cidrs") or []
    _safe_print(f"[状态文件]     {payload.get('state_path')}")
    _safe_print(f"[已启用模板]   {', '.join(enabled_apps) if enabled_apps else '<无>'}")
    if extra_cidrs:
        _safe_print(f"[附加 CIDR]    {', '.join(extra_cidrs)}")
    _safe_print(f"[受管 CIDR 数] {len(managed_cidrs)} 条 (最后同步: {st.get('updated_at') or '从未'})")

    verifications = payload.get("route_verification") or []
    if verifications:
        hit_cnt = sum(1 for v in verifications if v.get("hits_physical"))
        _safe_print("-" * 72)
        _safe_print(f"[Find-NetRoute 实测选路] {hit_cnt}/{len(verifications)} 条命中物理网卡（绕过 Clash TUN）:")
        for v in verifications:
            tag = "PHYS" if v.get("hits_physical") else "TUN!"
            _safe_print(
                f"  [{tag}] {str(v.get('cidr')):<18} (探测 {str(v.get('sample_ip')):<15}) -> "
                f"命中 {str(v.get('matched_prefix') or '无'):<16} | 网卡={v.get('interface_alias') or '无'} "
                f"| 下一跳={v.get('next_hop') or '无'}"
            )


def print_plan_preview(plan: dict[str, Any], state_path: Path) -> None:
    mode = plan.get("mode", "apply")
    _safe_print("=" * 72)
    _safe_print(f"[预览 --dry-run] 物理路由旁路计划 (模式={mode}, PolicyStore={plan.get('policy_store', 'ActiveStore')})")
    _safe_print("=" * 72)
    if mode == "clear":
        rem = plan.get("remove_cidrs") or []
        _safe_print(f"  待清理受管非持久路由: {len(rem)} 条")
        for c in rem:
            _safe_print(f"    - Remove-NetRoute {c} (ActiveStore)")
        _safe_print(f"  状态文件将重置为空: {state_path}")
        return

    gw = plan["gateway"]
    _safe_print(
        f"  目标物理网关: {gw['adapter_name']} (ifIndex={gw['interface_index']}) -> "
        f"NextHop={gw['next_hop']} | Metric={plan.get('route_metric', BYPASS_ROUTE_METRIC)} (非持久 ActiveStore)"
    )
    _safe_print(f"  启用模板    : {', '.join(plan.get('enabled_apps') or []) or '<无>'}")
    if plan.get("extra_cidrs"):
        _safe_print(f"  附加 CIDR   : {', '.join(plan['extra_cidrs'])}")
    stale = plan.get("remove_stale_cidrs") or []
    if stale:
        _safe_print(f"  清理旧残留  : {len(stale)} 条 ({', '.join(stale)})")
    upserts = plan.get("upsert_cidrs") or []
    sources = plan.get("sources") or {}
    _safe_print(f"  写入旁路路由: {len(upserts)} 条:")
    for c in upserts:
        _safe_print(f"    + {c:<18} -> {gw['adapter_name']} ({gw['next_hop']}) [{sources.get(c, '')}]")
    _safe_print(f"  状态持久化  : {state_path}")


def print_execution_report(payload: dict[str, Any]) -> None:
    mode = payload.get("mode")
    _safe_print("=" * 72)
    if mode in ("install-task", "uninstall-task"):
        tag = "OK" if payload.get("ok") else "FAIL"
        _safe_print(f"[{tag}] {payload.get('message')}")
        return

    ex = payload.get("execution") or {}
    _safe_print(
        f"执行完成 (模式={mode}): 成功 {ex.get('succeeded', 0)} 项，失败 {ex.get('failed', 0)} 项"
    )
    _safe_print("=" * 72)
    for item in ex.get("results") or []:
        tag = "OK  " if item.get("ok") else "FAIL"
        _safe_print(f"  [{tag}] {item.get('action', ''):<12} {str(item.get('cidr', '')):<18} {item.get('message', '')}")

    verifications = payload.get("route_verification") or []
    if verifications:
        hit_cnt = sum(1 for v in verifications if v.get("hits_physical"))
        _safe_print("-" * 72)
        _safe_print(f"[写后回读 Find-NetRoute 验证] {hit_cnt}/{len(verifications)} 条已真实命中物理网卡:")
        for v in verifications:
            if not v.get("hits_physical"):
                _safe_print(
                    f"  [WARN] {v.get('cidr')} ({v.get('sample_ip')}) 仍命中 {v.get('interface_alias')} ({v.get('next_hop')})"
                )
    if payload.get("state_path"):
        _safe_print(f"[状态文件] {payload['state_path']}")


def print_probe_lol_logs_report(report: dict[str, Any], template: BypassAppTemplate) -> None:
    _safe_print("=" * 72)
    _safe_print("国服 LOL 历史对局日志 peer_address 物理旁路覆盖率探查（纯只读）")
    _safe_print("=" * 72)
    _safe_print(f"  日志目录     : {report['logs_dir']}")
    _safe_print(f"  扫描文件     : {report['files_scanned']} 个（其中 netstats.csv: {report['netstats_files']} 局）")
    _safe_print(f"  参考模板     : {template.id}（当前声明 {len(template.bypass_cidrs)} 条 bypass_cidrs）")
    _safe_print(
        f"  公网 IP 覆盖 : {report['covered_ip_count']}/{report['public_ip_count']} "
        f"({report['ip_coverage_pct']:.2f}%) | 采样行权重覆盖: {report['sample_coverage_pct']:.2f}%"
    )

    if report["covered_ips"]:
        _safe_print("-" * 72)
        _safe_print("  [已覆盖公网对局服务器 IP]:")
        for row in report["covered_ips"]:
            _safe_print(
                f"    OK   {row['ip']:<16} | 命中 {row['matched_cidr']:<16} | "
                f"对局文件={row['files']} | 采样行={row['samples']}"
            )

    if report["uncovered_ips"]:
        _safe_print("-" * 72)
        _safe_print("  [未覆盖公网对局服务器 IP]:")
        for row in report["uncovered_ips"]:
            safe_tag = "安全推荐" if row["safe"] else f"安全拦截: {row['safety_note']}"
            _safe_print(
                f"    MISS {row['ip']:<16} | 建议 {row['recommended_cidr']:<16} ({safe_tag}) | "
                f"对局文件={row['files']} | 采样行={row['samples']}"
            )
    else:
        _safe_print("  [结论] 历史日志中全部真实公网对局 IP 均已被当前 bypass_cidrs 100% 覆盖！")

    if report["skipped_non_public_ips"]:
        _safe_print("-" * 72)
        _safe_print("  [已跳过非公网/Fake-IP 记录（历史代理污染证据，不计入公网覆盖率）]:")
        for row in report["skipped_non_public_ips"]:
            _safe_print(
                f"    SKIP {row['ip']:<16} | 原因={row['reason']} | 对局文件={row['files']} | 采样行={row['samples']}"
            )

    dns_probe = report.get("dns_probe") or {}
    if dns_probe.get("resolved"):
        _safe_print("-" * 72)
        _safe_print(f"  [实时 probe_domains DNS 解析] 已解析 {len(dns_probe['resolved'])} 个对局域名:")
        for dom, addrs in sorted(dns_probe["resolved"].items()):
            _safe_print(f"    {dom:<28} -> {', '.join(addrs)}")
        if dns_probe.get("discovered_cidrs"):
            _safe_print(f"  [DNS 新发现未覆盖安全 /16] {', '.join(dns_probe['discovered_cidrs'])}")
        else:
            _safe_print("  [DNS 覆盖核验] 实时解析到的全部公网对局 IP 均已被当前 bypass_cidrs 覆盖。")


# ============================================================================
# 12. CLI 入口与主流程
# ============================================================================


def _emit_json_outputs(payload: dict[str, Any], json_out: Path | None, elevated_summary: Path | None) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(text, encoding="utf-8")
    if elevated_summary is not None:
        elevated_summary.parent.mkdir(parents=True, exist_ok=True)
        elevated_summary.write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Windows 物理路由旁路引擎（纯非持久 ActiveStore LPM 路由，绕过 WinTun 硬直连国内游戏/应用）"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="列出模板库中声明了 bypass_cidrs 的应用模板")
    mode.add_argument("--status", action="store_true", help="查看活跃物理网关、受管路由、计划任务与 Find-NetRoute 实测选路（默认）")
    mode.add_argument("--apply", type=str, metavar="IDS", help="应用指定模板的物理旁路路由（逗号分隔，如 lol-cn）")
    mode.add_argument("--sync", action="store_true", help="读取已保存启用状态，按当前最新物理网关幂等重建非持久路由")
    mode.add_argument("--clear", action="store_true", help="清除全部受管非持久路由并清空启用列表（100%% 可逆）")
    mode.add_argument("--install-task", action="store_true", help=f"安装 Windows 开机登录自动同步计划任务 ({TASK_NAME})")
    mode.add_argument("--uninstall-task", action="store_true", help=f"卸载 Windows 计划任务 ({TASK_NAME})")
    mode.add_argument("--probe-lol-logs", action="store_true", help="纯只读扫描本机 LOL GameLogs 提取历史 peer_address 并统计覆盖率")

    parser.add_argument("--dry-run", action="store_true", help="仅预览执行计划，不修改本机路由表或计划任务")
    parser.add_argument("--extra-cidr", type=str, default=None, help="额外附加的旁路 IPv4 CIDR，逗号分隔（经 Fail-Closed 严格校验）")
    parser.add_argument("--adapter", type=str, default=None, help="手动覆盖物理网卡名称（默认自动选择跃点最低的活跃物理网卡）")
    parser.add_argument("--registry", type=Path, action="append", default=None, help="追加或覆盖应用模板 JSON 文件（可多次传入）")
    parser.add_argument("--logs-dir", type=Path, default=None, help="配合 --probe-lol-logs 手动指定 LOL GameLogs 目录")
    parser.add_argument("--no-probe-domains", action="store_true", help="跳过 probe_domains 实时 DNS 探测（仅使用静态 bypass_cidrs）")
    parser.add_argument("--no-uac", action="store_true", help="非管理员时不触发 UAC 弹窗，直接返回非零退出码")
    parser.add_argument("--json-out", type=Path, default=None, help="导出结构化 JSON 报告路径")
    parser.add_argument("--state-file", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--elevated-summary", type=Path, default=None, help=argparse.SUPPRESS)

    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    args = parser.parse_args(raw_argv)
    state_path = args.state_file or default_state_path()

    try:
        registry = load_bypass_registry(extra_registries=args.registry)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        _safe_err(f"[错误] 加载模板库失败: {exc}")
        return 2

    # 1. --list
    if args.list:
        print_list_report(registry)
        payload = {
            "mode": "list",
            "templates": [asdict(t) for t in registry.values()],
        }
        _emit_json_outputs(payload, args.json_out, args.elevated_summary)
        return 0

    # 2. --probe-lol-logs（纯只读）
    if args.probe_lol_logs:
        lol_tpl = registry.get("lol-cn")
        if lol_tpl is None:
            _safe_err("[错误] 模板库中未找到 lol-cn 模板的 bypass_cidrs。")
            return 2
        target_dir = args.logs_dir
        if target_dir is None:
            found_dirs = discover_lol_logs_dirs()
            if not found_dirs:
                _safe_err("[错误] 未自动发现 LOL GameLogs 目录，请使用 --logs-dir 手动指定。")
                return 1
            target_dir = found_dirs[0]
        try:
            report = probe_lol_logs(
                target_dir,
                lol_tpl.bypass_cidrs,
                probe_domains=lol_tpl.probe_domains,
                enable_dns_probe=not args.no_probe_domains,
            )
        except (FileNotFoundError, ValueError) as exc:
            _safe_err(f"[错误] 探查 LOL 日志失败: {exc}")
            return 1
        print_probe_lol_logs_report(report, lol_tpl)
        payload = {"mode": "probe-lol-logs", "template_id": lol_tpl.id, "report": report}
        _emit_json_outputs(payload, args.json_out, args.elevated_summary)
        return 0

    # 3. --install-task / --uninstall-task
    if args.install_task or args.uninstall_task:
        action = "install" if args.install_task else "uninstall"
        cmd = build_task_command(action, state_file=args.state_file)
        if args.dry_run:
            _safe_print("=" * 72)
            _safe_print(f"[预览 --dry-run] 计划任务操作 ({action}): {TASK_NAME}")
            _safe_print("=" * 72)
            _safe_print(f"  命令: {subprocess.list2cmdline(cmd)}")
            payload = {"mode": f"{action}-task-dry-run", "task_name": TASK_NAME, "command": cmd}
            _emit_json_outputs(payload, args.json_out, args.elevated_summary)
            return 0

        if not is_admin():
            if args.no_uac:
                msg = f"管理计划任务 {TASK_NAME} 需要管理员权限（已启用 --no-uac）。"
                _safe_err(f"[错误] {msg}")
                _emit_json_outputs({"mode": f"{action}-task", "ok": False, "error": msg}, args.json_out, args.elevated_summary)
                return 1
            _safe_print(f"当前非管理员权限，即将弹出 Windows UAC 授权窗口执行计划任务 ({action})，请点击「是」确认...")
            summary_file = default_temp_log_dir() / f"route_bypass_task_{action}_{os.getpid()}.json"
            rc, summary_data, err = run_elevated_self(raw_argv, summary_file, state_path=state_path)
            if err:
                _safe_err(f"[错误] {err}")
                return rc or 1
            if summary_data:
                print_execution_report(summary_data)
                _emit_json_outputs(summary_data, args.json_out, None)
            return rc

        ok, msg = install_scheduled_task(state_file=args.state_file) if args.install_task else uninstall_scheduled_task()
        payload = {
            "mode": f"{action}-task",
            "ok": ok,
            "task_name": TASK_NAME,
            "message": msg,
            "scheduled_task": query_scheduled_task(),
        }
        print_execution_report(payload)
        _emit_json_outputs(payload, args.json_out, args.elevated_summary)
        return 0 if ok else 1

    # 4. --clear
    if args.clear:
        st = load_state(state_path)
        plan = build_clear_route_plan(st, registry=registry)
        if args.dry_run:
            print_plan_preview(plan, state_path)
            _emit_json_outputs({"mode": "clear-dry-run", "state_path": str(state_path), "plan": plan}, args.json_out, args.elevated_summary)
            return 0

        if plan["needs_admin"] and not is_admin():
            if args.no_uac:
                msg = "清理系统 ActiveStore 路由需要管理员权限（已启用 --no-uac）。"
                _safe_err(f"[错误] {msg}")
                _emit_json_outputs({"mode": "clear", "ok": False, "error": msg}, args.json_out, args.elevated_summary)
                return 1
            _safe_print("当前非管理员权限，即将弹出 Windows UAC 授权窗口清理受管路由，请点击「是」确认...")
            summary_file = default_temp_log_dir() / f"route_bypass_clear_{os.getpid()}.json"
            rc, summary_data, err = run_elevated_self(raw_argv, summary_file, state_path=state_path)
            if err:
                _safe_err(f"[错误] {err}")
                return rc or 1
            if summary_data:
                print_execution_report(summary_data)
                _emit_json_outputs(summary_data, args.json_out, None)
            return rc

        exec_res = execute_clear_route_plan(plan)
        if exec_res["ok"]:
            new_st = empty_state()
            new_st["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
            save_state(state_path, new_st)
        payload = {
            "mode": "clear",
            "ok": exec_res["ok"],
            "state_path": str(state_path),
            "plan": plan,
            "execution": exec_res,
        }
        print_execution_report(payload)
        _emit_json_outputs(payload, args.json_out, args.elevated_summary)
        return 0 if exec_res["ok"] else 1

    # 5. --apply / --sync
    if args.apply is not None or args.sync:
        st = load_state(state_path)
        is_sync = bool(args.sync)
        if is_sync:
            app_ids = list(st.get("enabled_apps") or [])
            extra_cidrs = list(st.get("extra_cidrs") or [])
            adapter_override = args.adapter or st.get("adapter_override")
            if not app_ids and not extra_cidrs:
                payload = {
                    "mode": "sync",
                    "ok": True,
                    "skipped": True,
                    "reason": "状态文件中无已启用的旁路模板或附加 CIDR，安静退出。",
                    "state_path": str(state_path),
                }
                _emit_json_outputs(payload, args.json_out, args.elevated_summary)
                return 0
        else:
            app_ids = parse_csv_tokens(args.apply)
            extra_cidrs = parse_csv_tokens(args.extra_cidr)
            adapter_override = args.adapter
            if not app_ids and not extra_cidrs:
                _safe_err("[错误] --apply 至少需要指定一个模板 ID 或 --extra-cidr。")
                return 2

        try:
            target_cidrs, sources, probe_report = collect_target_cidrs(
                app_ids,
                registry,
                extra_cidrs=extra_cidrs,
                include_probe_domains=not args.no_probe_domains,
            )
        except ValueError as exc:
            _safe_err(f"[错误] CIDR / 模板校验失败（Fail-Closed 拒绝）: {exc}")
            _emit_json_outputs({"mode": "sync" if is_sync else "apply", "ok": False, "error": str(exc)}, args.json_out, args.elevated_summary)
            return 2

        gateway = resolve_physical_gateway(adapter_override=adapter_override)
        if gateway is None:
            msg = (
                f"未找到匹配的物理网卡默认网关 (adapter_override={adapter_override!r})"
                if adapter_override
                else "未找到可用的活跃物理网卡 IPv4 默认网关（已自动排除 Clash/WinTun/VMware/WSL 等虚拟网卡）。"
            )
            _safe_err(f"[错误] {msg}")
            _emit_json_outputs({"mode": "sync" if is_sync else "apply", "ok": False, "error": msg}, args.json_out, args.elevated_summary)
            return 1

        plan = build_apply_route_plan(
            app_ids=app_ids,
            extra_cidrs=extra_cidrs,
            target_cidrs=target_cidrs,
            sources=sources,
            gateway=gateway,
            previous_state=st,
            mode="sync" if is_sync else "apply",
            adapter_override=adapter_override,
        )

        if args.dry_run:
            print_plan_preview(plan, state_path)
            payload = {
                "mode": f"{plan['mode']}-dry-run",
                "state_path": str(state_path),
                "plan": plan,
                "probe_domains": probe_report,
            }
            _emit_json_outputs(payload, args.json_out, args.elevated_summary)
            return 0

        if not is_admin():
            if args.no_uac:
                msg = "写入系统 ActiveStore 物理旁路路由需要管理员权限（已启用 --no-uac）。"
                _safe_err(f"[错误] {msg}")
                _emit_json_outputs({"mode": plan["mode"], "ok": False, "error": msg}, args.json_out, args.elevated_summary)
                return 1
            _safe_print("当前非管理员权限，即将弹出 Windows UAC 授权窗口写入非持久物理旁路路由，请点击「是」确认...")
            summary_file = default_temp_log_dir() / f"route_bypass_{plan['mode']}_{os.getpid()}.json"
            rc, summary_data, err = run_elevated_self(raw_argv, summary_file, state_path=state_path)
            if err:
                _safe_err(f"[错误] {err}")
                return rc or 1
            if summary_data:
                print_execution_report(summary_data)
                _emit_json_outputs(summary_data, args.json_out, None)
            return rc

        exec_res = execute_apply_route_plan(plan)
        succeeded_cidrs = [
            r["cidr"] for r in exec_res.get("results") or [] if r.get("action") == "upsert" and r.get("ok")
        ]
        new_state = {
            "schema_version": STATE_SCHEMA_VERSION,
            "enabled_apps": list(app_ids),
            "extra_cidrs": plan["extra_cidrs"],
            "adapter_override": adapter_override,
            "adapter_name": gateway.adapter_name,
            "interface_index": gateway.interface_index,
            "next_hop": gateway.next_hop,
            "managed_cidrs": succeeded_cidrs,
            "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        save_state(state_path, new_state)

        verification = verify_routes_with_find_netroute(succeeded_cidrs, physical_gateway=gateway)
        all_verified = bool(verification) and all(v.get("hits_physical") for v in verification)
        payload = {
            "mode": plan["mode"],
            "ok": exec_res["ok"] and all_verified,
            "state_path": str(state_path),
            "plan": plan,
            "execution": exec_res,
            "route_verification": verification,
            "probe_domains": probe_report,
        }
        print_execution_report(payload)
        _emit_json_outputs(payload, args.json_out, args.elevated_summary)
        return 0 if payload["ok"] else 1

    # 6. 默认：--status（纯只读）
    st = load_state(state_path)
    adapter_override = args.adapter or st.get("adapter_override")
    gateway = resolve_physical_gateway(adapter_override=adapter_override)
    task_info = query_scheduled_task()

    # 若状态中有受管 CIDR 则逐一 Find-NetRoute 实测；若状态有已启用模板则取合集
    verify_cidrs: list[str] = list(st.get("managed_cidrs") or [])
    if not verify_cidrs and (st.get("enabled_apps") or st.get("extra_cidrs")):
        try:
            verify_cidrs, _, _ = collect_target_cidrs(
                st.get("enabled_apps") or [],
                registry,
                extra_cidrs=st.get("extra_cidrs") or [],
                include_probe_domains=False,
            )
        except ValueError:
            verify_cidrs = []

    verifications = verify_routes_with_find_netroute(verify_cidrs, physical_gateway=gateway) if verify_cidrs else []
    payload = {
        "mode": "status",
        "state_path": str(state_path),
        "gateway": asdict(gateway) if gateway else None,
        "scheduled_task": task_info,
        "state": st,
        "route_verification": verifications,
    }
    print_status_report(payload)
    _emit_json_outputs(payload, args.json_out, args.elevated_summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
