"""Windows UDP 游戏网络与防污染加固工具（纯 Python 3.10+ 标准库，100% 可逆）。

核心设计原则：
1. 数据驱动：将加固策略拆分为独立规则组（udp_stack / nic / smhnr / drivers / autostart），
   网卡高级属性、加速器驱动画像与规则目标均集中声明，便于跨品牌网卡复用与扩展。
2. 首次原始基线永不覆盖：首次执行 --apply 时将原始状态持久化至
   %LOCALAPPDATA%\\net-guard-kit\\udp_gaming_backup.json；后续分批或重复应用时仅对
   之前未备份过的组/网卡属性/服务增量合入，保留最早基线，支持 --restore 一键还原。
3. 严守安全边界：
   - 严禁读取、记录或输出任何 Clash secret、订阅 URL 或节点服务器地址。
   - 严禁删除任何 .sys 驱动或用户软件文件（仅安全调整服务 Start 启动类型与备份注册表项）。
   - 涉及系统网络栈、网卡属性、HKLM 注册表或服务修改时，若非管理员则通过标准 Windows
     UAC（ShellExecuteExW runas）请求授权并回读执行摘要，绝不绕过系统权限控制。
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import ctypes.wintypes
import datetime
import json
import locale
import os
import re
import subprocess
import sys
import tempfile
import winreg
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


# ============================================================================
# 1. 数据驱动规则与常量定义
# ============================================================================

ALL_GROUPS: tuple[str, ...] = ("udp_stack", "nic", "smhnr", "drivers", "autostart")
ADMIN_REQUIRED_GROUPS: frozenset[str] = frozenset({"udp_stack", "nic", "smhnr", "drivers"})

BACKUP_SCHEMA_VERSION = 1

VIRTUAL_ADAPTER_KEYWORDS: tuple[str, ...] = (
    "clash",
    "mihomo",
    "wintun",
    "sing-tun",
    "tun",
    "vmware",
    "vmnet",
    "vethernet",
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

GIGABIT_CAPABLE_KEYWORDS: tuple[str, ...] = (
    "2.5gbe",
    "2.5g",
    "5gbe",
    "10gbe",
    "10g",
    "gbe",
    "gigabit",
    "1000",
    "rtl8125",
    "rtl8111",
    "i225",
    "i226",
    "i219",
)


@dataclass(frozen=True)
class NicPropertyRule:
    """单条网卡高级属性优化规则。"""

    keyword: str
    target_value: str
    label: str
    reason: str


# 数据驱动的物理有线网卡高级属性目标表：运行时会动态与网卡实际支持的属性求交集
NIC_ADVANCED_RULES: tuple[NicPropertyRule, ...] = (
    NicPropertyRule("*UDPChecksumOffloadIPv4", "0", "UDP 硬件校验和 (IPv4)", "减少驱动/硬件对 UDP 包的异常校验卸载干扰"),
    NicPropertyRule("*UDPChecksumOffloadIPv6", "0", "UDP 硬件校验和 (IPv6)", "减少 IPv6 UDP 硬件校验卸载干扰"),
    NicPropertyRule("EnableGreenEthernet", "0", "环保节能 (Green Ethernet)", "防止网卡低负载节能降频与突发抖动"),
    NicPropertyRule("GigaLite", "0", "Gigabit Lite", "防止链路自动降速至 100Mbps 或协商异常"),
    NicPropertyRule("PowerSavingMode", "0", "节能模式 (Power Saving Mode)", "关闭 Realtek 私有节能模式以稳定微突发"),
    NicPropertyRule("*SelectiveSuspend", "0", "选择性挂起 (Selective Suspend)", "防止空闲挂起引发唤醒延迟尖峰"),
    NicPropertyRule("*FlowControl", "0", "流控制 (Flow Control)", "避免 PAUSE 帧造成实时 UDP 游戏卡顿"),
    NicPropertyRule("*InterruptModeration", "0", "中断调整 (Interrupt Moderation)", "关闭合包等待以降低 UDP 尾延迟"),
)

SMHNR_SUBKEY = r"SOFTWARE\Policies\Microsoft\Windows NT\DNSClient"
SMHNR_VALUE_NAME = "DisableSmartNameResolution"
SMHNR_TARGET_VALUE = 1

HKCU_RUN_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
HKLM_RUN_SUBKEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"
HKLM_WOW64_RUN_SUBKEY = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
SERVICES_BASE_SUBKEY = r"SYSTEM\CurrentControlSet\Services"

SERVICE_START_LABELS: dict[int, str] = {
    0: "Boot (0)",
    1: "System (1)",
    2: "Auto (2)",
    3: "Manual (3)",
    4: "Disabled (4)",
}


@dataclass(frozen=True)
class AcceleratorDriverProfile:
    """已知第三方加速器/WFP 内核驱动与关联服务画像（用于只读识别与僵尸检测）。"""

    family: str
    display_name: str
    driver_services: tuple[str, ...]
    companion_services: tuple[str, ...]
    autostart_keywords: tuple[str, ...]


KNOWN_ACCELERATOR_PROFILES: tuple[AcceleratorDriverProfile, ...] = (
    AcceleratorDriverProfile(
        family="xunyou",
        display_name="迅游加速器 (XunYou)",
        driver_services=("XunYouFilter",),
        companion_services=("XYProtectService",),
        autostart_keywords=("xunyou",),
    ),
    AcceleratorDriverProfile(
        family="leigod",
        display_name="雷神加速器 (LeiGod)",
        driver_services=("nfwfp",),
        companion_services=("leigod_service", "LeiGodService"),
        autostart_keywords=("leigod",),
    ),
    AcceleratorDriverProfile(
        family="uu",
        display_name="网易 UU 加速器",
        driver_services=("uuwfp", "NetEaseUUFilter"),
        companion_services=("UUService",),
        autostart_keywords=("uu.exe", "netease\\uu"),
    ),
    AcceleratorDriverProfile(
        family="biubiu",
        display_name="biubiu 加速器",
        driver_services=("biubiuwfp",),
        companion_services=("biubiuService",),
        autostart_keywords=("biubiu",),
    ),
)

CLASH_AUTOSTART_PREFERRED_NAMES: tuple[str, ...] = (
    "clash for windows",
    "clash verge",
    "mihomo party",
)

HIVE_MAP: dict[str, int] = {
    "HKCU": winreg.HKEY_CURRENT_USER,
    "HKLM": winreg.HKEY_LOCAL_MACHINE,
}


# ============================================================================
# 2. 路径、命令执行与注册表基础工具
# ============================================================================


def default_backup_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "net-guard-kit" / "udp_gaming_backup.json"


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


def run_cmd(cmd: list[str], timeout: int = 20) -> tuple[int, str, str]:
    try:
        kwargs: dict[str, Any] = {
            "capture_output": True,
            "timeout": timeout,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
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


def run_ps(script: str, timeout: int = 20) -> tuple[int, str, str]:
    utf8_prefix = (
        "$utf8 = New-Object System.Text.UTF8Encoding($false); "
        "[Console]::InputEncoding = $utf8; "
        "[Console]::OutputEncoding = $utf8; "
        "$OutputEncoding = $utf8; "
    )
    encoded = base64.b64encode((utf8_prefix + script).encode("utf-16-le")).decode("ascii")
    return run_cmd(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
        timeout=timeout,
    )


def run_ps_json(script: str, timeout: int = 20, expect_list: bool = False) -> tuple[bool, Any, str]:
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
        ps = "([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)"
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


# ============================================================================
# 3. 纯解析与业务判断函数（离线可完整单测）
# ============================================================================


def _normalize_toggle_token(raw: str) -> str | None:
    tok = raw.strip().lower()
    if tok in ("enabled", "enable", "on", "true", "1", "已启用", "启用", "开启", "打开"):
        return "enabled"
    if tok in ("disabled", "disable", "off", "false", "0", "已禁用", "禁用", "关闭"):
        return "disabled"
    return None


def parse_netsh_udp_global(text: str) -> dict[str, str | None]:
    """解析中文/英文 Windows `netsh int udp show global` 输出中的 URO 与 USO 状态。"""
    uro: str | None = None
    uso: str | None = None
    for line in text.splitlines():
        if ":" not in line and "：" not in line:
            continue
        sep = ":" if ":" in line else "："
        key_raw, val_raw = line.split(sep, 1)
        key = re.sub(r"\s+", " ", key_raw).strip().lower()
        val = _normalize_toggle_token(val_raw)
        if val is None:
            continue
        if (
            "receive offload" in key
            or "receive side coalescing" in key
            or "uro" in key
            or "接收卸载" in key
            or "接收端合并" in key
            or "接收合并" in key
        ):
            uro = val
        elif (
            "send offload" in key
            or "uso" in key
            or "发送卸载" in key
            or "发送分段卸载" in key
        ):
            uso = val
    return {"uro": uro, "uso": uso}


def parse_link_speed_mbps(link_speed: str | None) -> float | None:
    """将 PowerShell Get-NetAdapter 的 LinkSpeed 字符串解析为 Mbps 数值。"""
    if not link_speed:
        return None
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGT]?bps)\s*$", str(link_speed), re.IGNORECASE)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).lower()
    factor = {
        "bps": 1e-6,
        "kbps": 1e-3,
        "mbps": 1.0,
        "gbps": 1000.0,
        "tbps": 1_000_000.0,
    }.get(unit)
    return round(val * factor, 3) if factor is not None else None


def is_virtual_adapter(row: dict[str, Any]) -> bool:
    text = f"{row.get('Name', '')} {row.get('InterfaceDescription', '')}".lower()
    if any(k in text for k in VIRTUAL_ADAPTER_KEYWORDS):
        return True
    pnp = str(row.get("PnPDeviceID") or "").upper()
    if pnp.startswith(("ROOT\\", "SWD\\WINTUN\\", "BTH\\")):
        return True
    return False


def is_wireless_adapter(row: dict[str, Any]) -> bool:
    media = f"{row.get('MediaType', '')} {row.get('PhysicalMediaType', '')}".lower()
    if "802.11" in media or "wireless" in media:
        return True
    text = f"{row.get('Name', '')} {row.get('InterfaceDescription', '')}".lower()
    return any(k in text for k in WIRELESS_ADAPTER_KEYWORDS)


def is_gigabit_capable_adapter(row: dict[str, Any]) -> bool:
    text = f"{row.get('Name', '')} {row.get('InterfaceDescription', '')}".lower()
    return any(k in text for k in GIGABIT_CAPABLE_KEYWORDS)


def select_target_physical_adapter(
    adapters: list[dict[str, Any]],
    adapter_override: str | None = None,
) -> dict[str, Any] | None:
    """选择目标物理有线网卡：优先显式指定 -> 活跃物理有线网卡 -> 其他活跃物理网卡。"""
    if adapter_override:
        target_low = adapter_override.strip().lower()
        for row in adapters:
            if str(row.get("Name") or "").strip().lower() == target_low:
                return row
        return None

    physical = [
        row
        for row in adapters
        if not is_virtual_adapter(row)
        and (row.get("ConnectorPresent") is not False)
    ]
    up_wired = [
        row
        for row in physical
        if str(row.get("Status") or "").lower() == "up" and not is_wireless_adapter(row)
    ]
    if up_wired:
        return up_wired[0]

    up_any = [row for row in physical if str(row.get("Status") or "").lower() == "up"]
    if up_any:
        return up_any[0]

    wired_any = [row for row in physical if not is_wireless_adapter(row)]
    return wired_any[0] if wired_any else (physical[0] if physical else None)


def normalize_registry_value(raw: Any) -> str | None:
    """将 Get-NetAdapterAdvancedProperty 的 RegistryValue 统一归一化为单字符串。"""
    if raw is None:
        return None
    if isinstance(raw, list):
        if not raw:
            return None
        return str(raw[0]).strip()
    return str(raw).strip()


def compute_nic_property_changes(
    existing_props: list[dict[str, Any]],
    rules: tuple[NicPropertyRule, ...] = NIC_ADVANCED_RULES,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """对比网卡实际支持的属性与规则表，返回 (待改项, 已达标项, 本网卡不支持项)。"""
    by_kw: dict[str, dict[str, Any]] = {}
    for prop in existing_props:
        kw = str(prop.get("RegistryKeyword") or "").strip()
        if kw:
            by_kw[kw.lower()] = prop

    changes: list[dict[str, Any]] = []
    already_ok: list[dict[str, Any]] = []
    unsupported: list[str] = []

    for rule in rules:
        found = by_kw.get(rule.keyword.lower())
        if not found:
            unsupported.append(rule.keyword)
            continue
        cur_val = normalize_registry_value(found.get("RegistryValue"))
        entry = {
            "keyword": str(found.get("RegistryKeyword") or rule.keyword),
            "display_name": str(found.get("DisplayName") or rule.label),
            "display_value": str(found.get("DisplayValue") or ""),
            "current_value": cur_val,
            "target_value": rule.target_value,
            "reason": rule.reason,
        }
        if cur_val != rule.target_value:
            changes.append(entry)
        else:
            already_ok.append(entry)
    return changes, already_ok, unsupported


def extract_executable_path(command: str) -> str:
    """从注册表 Run 或服务 ImagePath 命令字符串中提取主可执行文件路径。"""
    s = (command or "").strip()
    if not s:
        return ""
    if s.startswith('"'):
        end = s.find('"', 1)
        if end > 1:
            return os.path.expandvars(s[1:end].strip())
    # 兼容 Windows 无引号带空格的 exe/sys 路径（如 F:\App\Riot Games\...\foo.exe --flag）
    m = re.match(r'^(.+?\.(?:exe|sys|bat|cmd|com|msc))(?:\s|$)', s, re.IGNORECASE)
    if m:
        return os.path.expandvars(m.group(1).strip().strip('"'))
    first = s.split()[0].strip('"')
    return os.path.expandvars(first)


def resolve_service_image_path(image_path: str) -> Path | None:
    """将 Windows 服务 ImagePath 解析为可核验存在性的本地文件路径。"""
    raw = (image_path or "").strip()
    if not raw:
        return None
    if raw.startswith(r"\??\\"):
        raw = raw[4:]
    elif raw.lower().startswith(r"\systemroot\\"):
        windir = os.environ.get("SystemRoot") or r"C:\Windows"
        raw = windir + raw[len(r"\systemroot") :]

    exe = extract_executable_path(raw)
    if not exe:
        return None
    low = exe.lower()
    if low.startswith(("system32\\", "syswow64\\")):
        windir = os.environ.get("SystemRoot") or r"C:\Windows"
        return Path(windir) / exe
    return Path(exe)


def find_duplicate_clash_autostarts(
    entries: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """识别 HKCU Run 中指向同一可执行文件的重复 Clash 自启项，返回分组与保留/移除建议。"""
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in entries:
        name = str(item.get("name") or "")
        val = str(item.get("value") or "")
        exe = extract_executable_path(val)
        if not exe:
            continue
        if "clash" not in name.lower() and "clash" not in exe.lower():
            continue
        norm_exe = os.path.normcase(os.path.normpath(exe))
        groups.setdefault(norm_exe, []).append(item)

    duplicates: list[dict[str, Any]] = []
    for norm_exe, items in sorted(groups.items()):
        if len(items) < 2:
            continue

        def _keep_rank(it: dict[str, Any]) -> tuple[int, int, str]:
            nm = str(it.get("name") or "").strip().lower()
            pref_idx = (
                CLASH_AUTOSTART_PREFERRED_NAMES.index(nm)
                if nm in CLASH_AUTOSTART_PREFERRED_NAMES
                else 99
            )
            is_reverse_dns = 1 if re.match(r"^[a-z0-9_-]+\.[a-z0-9_.-]+$", nm) else 0
            return (pref_idx, is_reverse_dns, nm)

        ordered = sorted(items, key=_keep_rank)
        duplicates.append(
            {
                "executable": norm_exe,
                "keep": ordered[0],
                "remove": ordered[1:],
            }
        )
    return duplicates


def analyze_accelerator_drivers(
    services_map: dict[str, dict[str, Any]],
    autostart_entries: list[dict[str, Any]],
    *,
    extra_disable_services: list[str] | None = None,
    extra_manual_services: list[str] | None = None,
    profiles: tuple[AcceleratorDriverProfile, ...] = KNOWN_ACCELERATOR_PROFILES,
) -> dict[str, Any]:
    """根据已采集的服务与自启项快照，识别僵尸内核驱动、失效服务、残留自启与按需调整目标。"""
    detected_drivers: list[dict[str, Any]] = []
    auto_disable_services: dict[str, dict[str, Any]] = {}
    stale_autostarts: list[dict[str, Any]] = []

    svc_lookup = {k.lower(): (k, v) for k, v in services_map.items()}

    for prof in profiles:
        present_drivers = [svc_lookup[s.lower()] for s in prof.driver_services if s.lower() in svc_lookup]
        present_companions = [svc_lookup[s.lower()] for s in prof.companion_services if s.lower() in svc_lookup]
        matched_autostarts = [
            entry
            for entry in autostart_entries
            if any(
                kw in str(entry.get("name") or "").lower() or kw in str(entry.get("value") or "").lower()
                for kw in prof.autostart_keywords
            )
        ]

        if not present_drivers and not present_companions:
            continue

        missing_companions = [
            name for name, info in present_companions if info.get("image_exists") is False
        ]
        missing_autostarts = [
            entry for entry in matched_autostarts if entry.get("exe_exists") is False
        ]
        has_existing_companion = any(info.get("image_exists") is True for _, info in present_companions)
        has_existing_autostart = any(entry.get("exe_exists") is True for entry in matched_autostarts)

        # 僵尸判定：存在关联服务或自启项明确指向磁盘上已不存在的主程序，且没有存活的同族主程序
        is_zombie = bool(missing_companions or missing_autostarts) and not has_existing_companion and not has_existing_autostart

        for drv_name, drv_info in present_drivers:
            item = {
                "service": drv_name,
                "family": prof.family,
                "display_name": prof.display_name,
                "start": drv_info.get("start"),
                "start_label": SERVICE_START_LABELS.get(drv_info.get("start", -1), str(drv_info.get("start"))),
                "running": bool(drv_info.get("running")),
                "image_path": drv_info.get("image_path") or "",
                "image_exists": drv_info.get("image_exists"),
                "is_zombie": is_zombie,
                "missing_companions": missing_companions,
            }
            detected_drivers.append(item)
            if is_zombie:
                auto_disable_services[drv_name.lower()] = {
                    "service": drv_name,
                    "current_start": drv_info.get("start"),
                    "target_start": 4,
                    "running": bool(drv_info.get("running")),
                    "reason": f"{prof.display_name} 主程序/关联服务文件已丢失，属于僵尸内核驱动",
                }

        if is_zombie:
            for comp_name, comp_info in present_companions:
                if comp_info.get("image_exists") is False:
                    auto_disable_services[comp_name.lower()] = {
                        "service": comp_name,
                        "current_start": comp_info.get("start"),
                        "target_start": 4,
                        "running": bool(comp_info.get("running")),
                        "reason": f"{prof.display_name} 失效服务（ImagePath 文件已不存在）",
                    }
            for entry in missing_autostarts:
                stale_autostarts.append(
                    {
                        **entry,
                        "reason": f"{prof.display_name} 残留失效自启项（可执行文件已不存在）",
                    }
                )

    # 合并用户显式传入的 --disable-services
    disable_actions: dict[str, dict[str, Any]] = dict(auto_disable_services)
    missing_requested_services: list[str] = []
    for req in extra_disable_services or []:
        found = svc_lookup.get(req.lower())
        if not found:
            missing_requested_services.append(req)
            continue
        svc_name, info = found
        disable_actions[svc_name.lower()] = {
            "service": svc_name,
            "current_start": info.get("start"),
            "target_start": 4,
            "running": bool(info.get("running")),
            "reason": "用户通过 --disable-services 显式指定禁用",
        }

    # 处理用户显式传入的 --manual-services（如 nfwfp）
    manual_actions: dict[str, dict[str, Any]] = {}
    for req in extra_manual_services or []:
        found = svc_lookup.get(req.lower())
        if not found:
            missing_requested_services.append(req)
            continue
        svc_name, info = found
        # 若用户同时传了 manual，优先尊重明确指定的 manual
        disable_actions.pop(svc_name.lower(), None)
        manual_actions[svc_name.lower()] = {
            "service": svc_name,
            "current_start": info.get("start"),
            "target_start": 3,
            "running": bool(info.get("running")),
            "reason": "按需启动 (Start=3 Manual)，保留软件可用且避免开机常驻内核 WFP",
        }

    service_changes = [
        act
        for act in list(disable_actions.values()) + list(manual_actions.values())
        if act.get("current_start") != act.get("target_start")
    ]
    already_ok_services = [
        act
        for act in list(disable_actions.values()) + list(manual_actions.values())
        if act.get("current_start") == act.get("target_start")
    ]

    return {
        "detected_drivers": detected_drivers,
        "service_changes": service_changes,
        "already_ok_services": already_ok_services,
        "stale_autostarts": stale_autostarts,
        "missing_requested_services": missing_requested_services,
    }


# ============================================================================
# 4. 备份持久化与增量合并（首次原始基线永不覆盖）
# ============================================================================


def load_backup(backup_path: Path) -> dict[str, Any] | None:
    if not backup_path.exists():
        return None
    try:
        data = json.loads(backup_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def merge_backup_snapshot(
    existing: dict[str, Any] | None,
    new_groups: dict[str, Any],
    *,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """将本次待变更组的原始状态增量合入备份字典；已备份过的最早原始值绝不覆盖。"""
    ts = now_iso or datetime.datetime.now().isoformat(timespec="seconds")
    if isinstance(existing, dict) and isinstance(existing.get("groups"), dict):
        merged: dict[str, Any] = json.loads(json.dumps(existing))
        merged["updated_at"] = ts
    else:
        merged = {
            "schema_version": BACKUP_SCHEMA_VERSION,
            "created_at": ts,
            "updated_at": ts,
            "groups": {},
        }

    groups = merged.setdefault("groups", {})

    # 1. udp_stack：组级保留最早基线
    if "udp_stack" in new_groups and "udp_stack" not in groups:
        snap = dict(new_groups["udp_stack"])
        snap.setdefault("captured_at", ts)
        groups["udp_stack"] = snap

    # 2. smhnr：组级保留最早基线
    if "smhnr" in new_groups and "smhnr" not in groups:
        snap = dict(new_groups["smhnr"])
        snap.setdefault("captured_at", ts)
        groups["smhnr"] = snap

    # 3. nic：按 网卡 -> 属性 粒度增量合入，不覆盖已有原始值
    if "nic" in new_groups:
        nic_dest = groups.setdefault("nic", {"captured_at": ts, "adapters": {}})
        adapters_dest = nic_dest.setdefault("adapters", {})
        for adapter_name, adapter_snap in (new_groups["nic"].get("adapters") or {}).items():
            if adapter_name not in adapters_dest:
                adapters_dest[adapter_name] = json.loads(json.dumps(adapter_snap))
                continue
            cur_ad = adapters_dest[adapter_name]
            props_dest = cur_ad.setdefault("properties", {})
            for kw, orig_val in (adapter_snap.get("properties") or {}).items():
                if kw not in props_dest:
                    props_dest[kw] = orig_val
            if "power_management" in adapter_snap and not cur_ad.get("power_management"):
                cur_ad["power_management"] = json.loads(json.dumps(adapter_snap["power_management"]))

    # 4. drivers：按 服务名 / (hive, subkey, name) 增量合入，不覆盖最早原始 Start 或自启值
    if "drivers" in new_groups:
        drv_dest = groups.setdefault(
            "drivers",
            {"captured_at": ts, "services": {}, "stale_autostarts": []},
        )
        svcs_dest = drv_dest.setdefault("services", {})
        for svc_name, svc_snap in (new_groups["drivers"].get("services") or {}).items():
            if svc_name not in svcs_dest:
                svcs_dest[svc_name] = json.loads(json.dumps(svc_snap))
        stale_dest: list[dict[str, Any]] = drv_dest.setdefault("stale_autostarts", [])
        existing_keys = {
            (e.get("hive"), str(e.get("subkey") or "").lower(), str(e.get("name") or "").lower())
            for e in stale_dest
        }
        for entry in new_groups["drivers"].get("stale_autostarts") or []:
            key = (entry.get("hive"), str(entry.get("subkey") or "").lower(), str(entry.get("name") or "").lower())
            if key not in existing_keys:
                stale_dest.append(json.loads(json.dumps(entry)))
                existing_keys.add(key)

    # 5. autostart：按 (hive, subkey, name) 增量合入
    if "autostart" in new_groups:
        auto_dest = groups.setdefault("autostart", {"captured_at": ts, "removed_entries": []})
        rem_dest: list[dict[str, Any]] = auto_dest.setdefault("removed_entries", [])
        existing_keys = {
            (e.get("hive"), str(e.get("subkey") or "").lower(), str(e.get("name") or "").lower())
            for e in rem_dest
        }
        for entry in new_groups["autostart"].get("removed_entries") or []:
            key = (entry.get("hive"), str(entry.get("subkey") or "").lower(), str(entry.get("name") or "").lower())
            if key not in existing_keys:
                rem_dest.append(json.loads(json.dumps(entry)))
                existing_keys.add(key)

    return merged


def save_backup(backup_path: Path, data: dict[str, Any]) -> None:
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ============================================================================
# 5. 系统只读探测层（无任何写副作用）
# ============================================================================


def probe_udp_stack() -> dict[str, Any]:
    rc, out, err = run_cmd(["netsh", "int", "udp", "show", "global"], timeout=15)
    parsed = parse_netsh_udp_global(out) if out else {"uro": None, "uso": None}
    return {
        "ok": rc == 0 and (parsed["uro"] is not None or parsed["uso"] is not None),
        "uro": parsed["uro"],
        "uso": parsed["uso"],
        "error": err if rc != 0 else "",
    }


def probe_all_adapters() -> list[dict[str, Any]]:
    ps = (
        "Get-NetAdapter | Select-Object Name,InterfaceDescription,Status,LinkSpeed,"
        "MediaType,PhysicalMediaType,ConnectorPresent,PnPDeviceID | ConvertTo-Json -Compress"
    )
    ok, data, _ = run_ps_json(ps, timeout=15, expect_list=True)
    return data if ok and isinstance(data, list) else []


def probe_nic_group(adapter_override: str | None = None) -> dict[str, Any]:
    adapters = probe_all_adapters()
    target = select_target_physical_adapter(adapters, adapter_override=adapter_override)
    if not target:
        return {
            "found": False,
            "adapter_override": adapter_override,
            "adapter": None,
            "properties": [],
            "power_management": {},
            "changes": [],
            "already_ok": [],
            "unsupported": [],
            "link_speed_mbps": None,
            "speed_degraded": False,
        }

    nic_name = str(target.get("Name") or "")
    pnp_id = str(target.get("PnPDeviceID") or "")
    quoted_name = _ps_quote(nic_name)
    quoted_pnp = _ps_quote(pnp_id + "*") if pnp_id else "''"

    ps = (
        f"$props = @(Get-NetAdapterAdvancedProperty -Name {quoted_name} -ErrorAction SilentlyContinue "
        "| Select-Object RegistryKeyword,DisplayName,DisplayValue,RegistryValue); "
        f"$pm = Get-NetAdapterPowerManagement -Name {quoted_name} -ErrorAction SilentlyContinue "
        "| Select-Object Name,AllowComputerToTurnOffDevice,WakeOnMagicPacket,WakeOnPattern,DeviceSleepOnDisconnect; "
        f"$wmi = if ({_ps_quote(pnp_id)}) {{ "
        f"Get-CimInstance -Namespace root/wmi -ClassName MSPower_DeviceEnable -ErrorAction SilentlyContinue "
        f"| Where-Object {{ $_.InstanceName -like {quoted_pnp} }} "
        "| Select-Object -First 1 InstanceName,Enable } else { $null }; "
        "[PSCustomObject]@{ Props=$props; PM=$pm; WMI=$wmi } | ConvertTo-Json -Depth 4 -Compress"
    )
    ok, payload, err = run_ps_json(ps, timeout=20, expect_list=False)
    props = payload.get("Props") if (ok and isinstance(payload, dict)) else []
    if isinstance(props, dict):
        props = [props]
    elif not isinstance(props, list):
        props = []

    pm_raw = payload.get("PM") if (ok and isinstance(payload, dict) and isinstance(payload.get("PM"), dict)) else {}
    wmi_raw = payload.get("WMI") if (ok and isinstance(payload, dict) and isinstance(payload.get("WMI"), dict)) else {}

    allow_off = pm_raw.get("AllowComputerToTurnOffDevice")
    allow_off_str = str(allow_off).strip() if allow_off not in (None, "") else None
    wmi_instance = str(wmi_raw.get("InstanceName") or "").strip() or None
    wmi_enable = wmi_raw.get("Enable") if isinstance(wmi_raw.get("Enable"), bool) else None

    changes, already_ok, unsupported = compute_nic_property_changes(props)
    speed_mbps = parse_link_speed_mbps(target.get("LinkSpeed"))
    speed_degraded = bool(
        speed_mbps is not None
        and 0 < speed_mbps <= 100.0
        and is_gigabit_capable_adapter(target)
        and not is_wireless_adapter(target)
    )

    pm_needs_change = bool(
        (allow_off_str and allow_off_str.lower() == "enabled")
        or (wmi_instance and wmi_enable is True)
    )

    return {
        "found": True,
        "adapter_override": adapter_override,
        "adapter": {
            "name": nic_name,
            "description": str(target.get("InterfaceDescription") or ""),
            "status": str(target.get("Status") or ""),
            "link_speed": str(target.get("LinkSpeed") or ""),
            "pnp_device_id": pnp_id,
        },
        "properties_count": len(props),
        "changes": changes,
        "already_ok": already_ok,
        "unsupported": unsupported,
        "power_management": {
            "allow_computer_to_turn_off": allow_off_str,
            "wmi_instance_name": wmi_instance,
            "wmi_enable": wmi_enable,
            "needs_change": pm_needs_change,
        },
        "link_speed_mbps": speed_mbps,
        "speed_degraded": speed_degraded,
        "error": err if not ok else "",
    }


def probe_smhnr() -> dict[str, Any]:
    key_existed = False
    value_existed = False
    orig_val: int | None = None
    orig_type: int | None = None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SMHNR_SUBKEY, 0, winreg.KEY_READ) as key:
            key_existed = True
            try:
                val, typ = winreg.QueryValueEx(key, SMHNR_VALUE_NAME)
                value_existed = True
                orig_val = int(val) if isinstance(val, int) else None
                orig_type = int(typ)
            except FileNotFoundError:
                pass
    except FileNotFoundError:
        pass
    except OSError as exc:
        return {
            "key_existed": False,
            "value_existed": False,
            "current_value": None,
            "original_type": None,
            "needs_change": True,
            "error": str(exc),
        }

    return {
        "key_existed": key_existed,
        "value_existed": value_existed,
        "current_value": orig_val,
        "original_type": orig_type,
        "target_value": SMHNR_TARGET_VALUE,
        "needs_change": orig_val != SMHNR_TARGET_VALUE,
        "error": "",
    }


def _read_run_key_entries(hive_name: str, subkey: str) -> list[dict[str, Any]]:
    hive = HIVE_MAP[hive_name]
    entries: list[dict[str, Any]] = []
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
            idx = 0
            while True:
                try:
                    name, val, typ = winreg.EnumValue(key, idx)
                    idx += 1
                except OSError:
                    break
                val_str = str(val)
                exe = extract_executable_path(val_str)
                exe_exists = Path(exe).exists() if exe and (":" in exe or exe.startswith("\\\\")) else None
                entries.append(
                    {
                        "hive": hive_name,
                        "subkey": subkey,
                        "name": name,
                        "value": val_str,
                        "value_type": int(typ),
                        "executable": exe,
                        "exe_exists": exe_exists,
                    }
                )
    except OSError:
        return []
    return entries


def _probe_service_running_states(service_names: list[str]) -> dict[str, bool]:
    if not service_names:
        return {}
    states: dict[str, bool] = {}
    for svc in service_names:
        rc, out, _ = run_cmd(["sc", "query", svc], timeout=8)
        if rc == 0 and out:
            states[svc.lower()] = ("RUNNING" in out.upper()) or (": 4 " in out)
        else:
            states[svc.lower()] = False
    return states


def probe_services_snapshot(target_names: list[str]) -> dict[str, dict[str, Any]]:
    """只读采集目标服务在注册表中的 Start / ImagePath 与当前运行状态。"""
    found: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    for name in target_names:
        low = name.lower()
        if low in seen:
            continue
        seen.add(low)
        subkey = f"{SERVICES_BASE_SUBKEY}\\{name}"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_READ) as key:
                def _q(vname: str, default: Any = None) -> Any:
                    try:
                        val, _ = winreg.QueryValueEx(key, vname)
                        return val
                    except FileNotFoundError:
                        return default

                start_val = _q("Start")
                image_path = str(_q("ImagePath", "") or "")
                resolved = resolve_service_image_path(image_path)
                img_exists = resolved.exists() if resolved is not None else None
                found[name] = {
                    "service": name,
                    "start": int(start_val) if isinstance(start_val, int) else None,
                    "type": _q("Type"),
                    "display_name": str(_q("DisplayName", name) or name),
                    "image_path": image_path,
                    "resolved_path": str(resolved) if resolved else "",
                    "image_exists": img_exists,
                    "running": False,
                }
        except OSError:
            continue

    running_map = _probe_service_running_states(list(found.keys()))
    for svc_name, info in found.items():
        info["running"] = running_map.get(svc_name.lower(), False)
    return found


def probe_drivers_group(
    *,
    disable_services: list[str] | None = None,
    manual_services: list[str] | None = None,
) -> dict[str, Any]:
    candidate_svcs: list[str] = []
    for prof in KNOWN_ACCELERATOR_PROFILES:
        candidate_svcs.extend(prof.driver_services)
        candidate_svcs.extend(prof.companion_services)
    candidate_svcs.extend(disable_services or [])
    candidate_svcs.extend(manual_services or [])

    services_map = probe_services_snapshot(candidate_svcs)
    all_runs = (
        _read_run_key_entries("HKCU", HKCU_RUN_SUBKEY)
        + _read_run_key_entries("HKLM", HKLM_RUN_SUBKEY)
        + _read_run_key_entries("HKLM", HKLM_WOW64_RUN_SUBKEY)
    )
    analysis = analyze_accelerator_drivers(
        services_map,
        all_runs,
        extra_disable_services=disable_services,
        extra_manual_services=manual_services,
    )
    analysis["services_snapshot"] = services_map
    return analysis


def probe_autostart_group() -> dict[str, Any]:
    hkcu_entries = _read_run_key_entries("HKCU", HKCU_RUN_SUBKEY)
    duplicates = find_duplicate_clash_autostarts(hkcu_entries)
    remove_entries = [entry for grp in duplicates for entry in grp["remove"]]
    return {
        "total_hkcu_run": len(hkcu_entries),
        "duplicate_groups": duplicates,
        "remove_entries": remove_entries,
        "needs_change": len(remove_entries) > 0,
    }


def collect_full_state(
    groups: list[str],
    *,
    adapter_override: str | None = None,
    disable_services: list[str] | None = None,
    manual_services: list[str] | None = None,
) -> dict[str, Any]:
    state: dict[str, Any] = {}
    if "udp_stack" in groups:
        state["udp_stack"] = probe_udp_stack()
    if "nic" in groups:
        state["nic"] = probe_nic_group(adapter_override=adapter_override)
    if "smhnr" in groups:
        state["smhnr"] = probe_smhnr()
    if "drivers" in groups:
        state["drivers"] = probe_drivers_group(
            disable_services=disable_services,
            manual_services=manual_services,
        )
    if "autostart" in groups:
        state["autostart"] = probe_autostart_group()
    return state


# ============================================================================
# 6. 计划生成（用于 --dry-run / --apply / --restore 与备份快照提取）
# ============================================================================


def build_apply_plan(state: dict[str, Any], groups: list[str]) -> dict[str, Any]:
    """根据当前探测状态生成结构化变更计划与首次备份快照。"""
    plan_groups: dict[str, list[dict[str, Any]]] = {}
    backup_seed: dict[str, Any] = {}
    needs_admin = False
    reboot_hints: list[str] = []

    if "udp_stack" in groups and "udp_stack" in state:
        u = state["udp_stack"]
        acts: list[dict[str, Any]] = []
        for field_name, label in (("uro", "URO (Receive Offload)"), ("uso", "USO (Send Offload)")):
            cur = u.get(field_name)
            if cur is not None and cur != "disabled":
                acts.append(
                    {
                        "action": "set_udp_global",
                        "param": field_name,
                        "label": label,
                        "from": cur,
                        "to": "disabled",
                    }
                )
        if acts:
            needs_admin = True
            backup_seed["udp_stack"] = {"uro": u.get("uro"), "uso": u.get("uso")}
        plan_groups["udp_stack"] = acts

    if "nic" in groups and "nic" in state:
        n = state["nic"]
        acts = []
        if n.get("found"):
            ad = n["adapter"]
            nic_name = ad["name"]
            props_bak: dict[str, str | None] = {}
            for ch in n.get("changes") or []:
                acts.append(
                    {
                        "action": "set_nic_property",
                        "adapter": nic_name,
                        "keyword": ch["keyword"],
                        "display_name": ch["display_name"],
                        "from": ch["current_value"],
                        "to": ch["target_value"],
                    }
                )
                props_bak[ch["keyword"]] = ch["current_value"]

            pm = n.get("power_management") or {}
            pm_bak: dict[str, Any] = {}
            if pm.get("needs_change"):
                if pm.get("allow_computer_to_turn_off") and str(pm["allow_computer_to_turn_off"]).lower() == "enabled":
                    acts.append(
                        {
                            "action": "set_nic_power_mgmt",
                            "adapter": nic_name,
                            "from": pm["allow_computer_to_turn_off"],
                            "to": "Disabled",
                        }
                    )
                    pm_bak["allow_computer_to_turn_off"] = pm["allow_computer_to_turn_off"]
                if pm.get("wmi_instance_name") and pm.get("wmi_enable") is True:
                    acts.append(
                        {
                            "action": "set_wmi_power_enable",
                            "adapter": nic_name,
                            "instance_name": pm["wmi_instance_name"],
                            "from": True,
                            "to": False,
                        }
                    )
                    pm_bak["wmi_instance_name"] = pm["wmi_instance_name"]
                    pm_bak["wmi_enable"] = True

            if acts:
                needs_admin = True
                backup_seed["nic"] = {
                    "adapters": {
                        nic_name: {
                            "pnp_device_id": ad.get("pnp_device_id", ""),
                            "properties": props_bak,
                            "power_management": pm_bak,
                        }
                    }
                }
        plan_groups["nic"] = acts

    if "smhnr" in groups and "smhnr" in state:
        s = state["smhnr"]
        acts = []
        if s.get("needs_change"):
            acts.append(
                {
                    "action": "set_smhnr",
                    "subkey": SMHNR_SUBKEY,
                    "name": SMHNR_VALUE_NAME,
                    "from": s.get("current_value"),
                    "to": SMHNR_TARGET_VALUE,
                }
            )
            needs_admin = True
            backup_seed["smhnr"] = {
                "key_existed": bool(s.get("key_existed")),
                "value_existed": bool(s.get("value_existed")),
                "original_value": s.get("current_value"),
                "original_type": s.get("original_type"),
            }
        plan_groups["smhnr"] = acts

    if "drivers" in groups and "drivers" in state:
        d = state["drivers"]
        acts = []
        svcs_bak: dict[str, Any] = {}
        stale_bak: list[dict[str, Any]] = []
        for ch in d.get("service_changes") or []:
            acts.append(
                {
                    "action": "set_service_start",
                    "service": ch["service"],
                    "from": ch["current_start"],
                    "to": ch["target_start"],
                    "running": bool(ch.get("running")),
                    "reason": ch.get("reason", ""),
                }
            )
            svcs_bak[ch["service"]] = {"original_start": ch["current_start"]}
            if ch.get("running"):
                reboot_hints.append(
                    f"服务/驱动 {ch['service']} 当前处于运行状态，修改 Start 后建议重启 Windows 以彻底卸载内存中的内核驱动"
                )
        for st in d.get("stale_autostarts") or []:
            acts.append(
                {
                    "action": "remove_reg_value",
                    "hive": st["hive"],
                    "subkey": st["subkey"],
                    "name": st["name"],
                    "value": st["value"],
                    "reason": st.get("reason", ""),
                }
            )
            stale_bak.append(
                {
                    "hive": st["hive"],
                    "subkey": st["subkey"],
                    "name": st["name"],
                    "value": st["value"],
                    "value_type": st["value_type"],
                }
            )
        if acts:
            needs_admin = True
            backup_seed["drivers"] = {"services": svcs_bak, "stale_autostarts": stale_bak}
        plan_groups["drivers"] = acts

    if "autostart" in groups and "autostart" in state:
        a = state["autostart"]
        acts = []
        rem_bak: list[dict[str, Any]] = []
        for entry in a.get("remove_entries") or []:
            acts.append(
                {
                    "action": "remove_reg_value",
                    "hive": entry["hive"],
                    "subkey": entry["subkey"],
                    "name": entry["name"],
                    "value": entry["value"],
                    "reason": "重复 Clash 自启项，仅保留规范项",
                }
            )
            rem_bak.append(
                {
                    "hive": entry["hive"],
                    "subkey": entry["subkey"],
                    "name": entry["name"],
                    "value": entry["value"],
                    "value_type": entry["value_type"],
                }
            )
        if acts:
            backup_seed["autostart"] = {"removed_entries": rem_bak}
        plan_groups["autostart"] = acts

    total_actions = sum(len(v) for v in plan_groups.values())
    return {
        "mode": "apply",
        "groups": plan_groups,
        "total_actions": total_actions,
        "needs_admin": needs_admin,
        "backup_seed": backup_seed,
        "reboot_hints": reboot_hints,
    }


def build_restore_plan(backup: dict[str, Any], groups: list[str]) -> dict[str, Any]:
    """根据持久化备份生成结构化一键还原计划。"""
    bak_groups = backup.get("groups") or {}
    plan_groups: dict[str, list[dict[str, Any]]] = {}
    needs_admin = False

    if "udp_stack" in groups and isinstance(bak_groups.get("udp_stack"), dict):
        u = bak_groups["udp_stack"]
        acts: list[dict[str, Any]] = []
        for param, label in (("uro", "URO (Receive Offload)"), ("uso", "USO (Send Offload)")):
            if u.get(param) in ("enabled", "disabled"):
                acts.append(
                    {
                        "action": "set_udp_global",
                        "param": param,
                        "label": label,
                        "to": u[param],
                    }
                )
        if acts:
            needs_admin = True
        plan_groups["udp_stack"] = acts

    if "nic" in groups and isinstance(bak_groups.get("nic"), dict):
        acts = []
        for nic_name, ad_snap in (bak_groups["nic"].get("adapters") or {}).items():
            for kw, orig_val in (ad_snap.get("properties") or {}).items():
                if orig_val is not None:
                    acts.append(
                        {
                            "action": "set_nic_property",
                            "adapter": nic_name,
                            "keyword": kw,
                            "to": str(orig_val),
                        }
                    )
            pm = ad_snap.get("power_management") or {}
            if pm.get("allow_computer_to_turn_off"):
                acts.append(
                    {
                        "action": "set_nic_power_mgmt",
                        "adapter": nic_name,
                        "to": str(pm["allow_computer_to_turn_off"]),
                    }
                )
            if pm.get("wmi_instance_name") and isinstance(pm.get("wmi_enable"), bool):
                acts.append(
                    {
                        "action": "set_wmi_power_enable",
                        "adapter": nic_name,
                        "instance_name": pm["wmi_instance_name"],
                        "to": pm["wmi_enable"],
                    }
                )
        if acts:
            needs_admin = True
        plan_groups["nic"] = acts

    if "smhnr" in groups and isinstance(bak_groups.get("smhnr"), dict):
        s = bak_groups["smhnr"]
        acts = [
            {
                "action": "restore_smhnr",
                "subkey": SMHNR_SUBKEY,
                "name": SMHNR_VALUE_NAME,
                "key_existed": bool(s.get("key_existed")),
                "value_existed": bool(s.get("value_existed")),
                "original_value": s.get("original_value"),
                "original_type": s.get("original_type"),
            }
        ]
        needs_admin = True
        plan_groups["smhnr"] = acts

    if "drivers" in groups and isinstance(bak_groups.get("drivers"), dict):
        d = bak_groups["drivers"]
        acts = []
        for svc_name, svc_snap in (d.get("services") or {}).items():
            if svc_snap.get("original_start") is not None:
                acts.append(
                    {
                        "action": "set_service_start",
                        "service": svc_name,
                        "to": int(svc_snap["original_start"]),
                        "reason": "还原服务原始 Start 启动类型",
                    }
                )
        for st in d.get("stale_autostarts") or []:
            acts.append(
                {
                    "action": "restore_reg_value",
                    "hive": st["hive"],
                    "subkey": st["subkey"],
                    "name": st["name"],
                    "value": st["value"],
                    "value_type": int(st.get("value_type", winreg.REG_SZ)),
                }
            )
        if acts:
            needs_admin = True
        plan_groups["drivers"] = acts

    if "autostart" in groups and isinstance(bak_groups.get("autostart"), dict):
        a = bak_groups["autostart"]
        acts = [
            {
                "action": "restore_reg_value",
                "hive": entry["hive"],
                "subkey": entry["subkey"],
                "name": entry["name"],
                "value": entry["value"],
                "value_type": int(entry.get("value_type", winreg.REG_SZ)),
            }
            for entry in (a.get("removed_entries") or [])
        ]
        plan_groups["autostart"] = acts

    total_actions = sum(len(v) for v in plan_groups.values())
    return {
        "mode": "restore",
        "groups": plan_groups,
        "total_actions": total_actions,
        "needs_admin": needs_admin,
    }


# ============================================================================
# 7. 执行引擎（单步容错，单项失败不阻断其余项）
# ============================================================================


def _exec_single_action(act: dict[str, Any]) -> tuple[bool, str, bool]:
    """执行单条计划项，返回 (成功与否, 结果说明, 是否建议重启)。"""
    kind = act["action"]
    if kind == "set_udp_global":
        param = act["param"]
        target = act["to"]
        rc, out, err = run_cmd(["netsh", "int", "udp", "set", "global", f"{param}={target}"], timeout=15)
        if rc == 0:
            return True, f"netsh udp {param}={target} 成功", False
        return False, f"netsh udp {param}={target} 失败 (rc={rc}): {err or out}", False

    if kind == "set_nic_property":
        adapter = _ps_quote(act["adapter"])
        kw = _ps_quote(act["keyword"])
        val = _ps_quote(str(act["to"]))
        ps = (
            f"Set-NetAdapterAdvancedProperty -Name {adapter} -RegistryKeyword {kw} "
            f"-RegistryValue {val} -NoRestart:$false -ErrorAction Stop"
        )
        rc, out, err = run_ps(ps, timeout=30)
        if rc == 0:
            return True, f"网卡 [{act['adapter']}] {act['keyword']} -> {act['to']}", False
        return False, f"网卡 [{act['adapter']}] {act['keyword']} 设置失败: {err or out}", False

    if kind == "set_nic_power_mgmt":
        adapter = _ps_quote(act["adapter"])
        target = _ps_quote(str(act["to"]))
        ps = (
            f"Set-NetAdapterPowerManagement -Name {adapter} "
            f"-AllowComputerToTurnOffDevice {target} -ErrorAction Stop"
        )
        rc, out, err = run_ps(ps, timeout=20)
        if rc == 0:
            return True, f"网卡电源管理 AllowComputerToTurnOffDevice -> {act['to']}", False
        return False, f"网卡电源管理设置失败（可能该网卡不支持此 CIM 接口）: {err or out}", False

    if kind == "set_wmi_power_enable":
        inst = _ps_quote(act["instance_name"])
        bool_ps = "$true" if act["to"] else "$false"
        ps = (
            "$obj = Get-CimInstance -Namespace root/wmi -ClassName MSPower_DeviceEnable -ErrorAction Stop "
            f"| Where-Object {{ $_.InstanceName -eq {inst} }} | Select-Object -First 1; "
            f"if (-not $obj) {{ throw '未找到对应 WMI MSPower_DeviceEnable 实例' }}; "
            f"Set-CimInstance -InputObject $obj -Property @{{ Enable = {bool_ps} }} -ErrorAction Stop"
        )
        rc, out, err = run_ps(ps, timeout=20)
        if rc == 0:
            return True, f"WMI MSPower_DeviceEnable ({act['adapter']}) -> {act['to']}", False
        return False, f"WMI MSPower_DeviceEnable 设置失败: {err or out}", False

    if kind == "set_smhnr":
        try:
            with winreg.CreateKeyEx(
                winreg.HKEY_LOCAL_MACHINE,
                act["subkey"],
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                winreg.SetValueEx(key, act["name"], 0, winreg.REG_DWORD, int(act["to"]))
            return True, f"SMHNR {act['name']} -> DWORD {act['to']}", False
        except OSError as exc:
            return False, f"设置 SMHNR 失败: {exc}", False

    if kind == "restore_smhnr":
        try:
            if act.get("value_existed"):
                with winreg.CreateKeyEx(
                    winreg.HKEY_LOCAL_MACHINE,
                    act["subkey"],
                    0,
                    winreg.KEY_SET_VALUE,
                ) as key:
                    reg_type = int(act.get("original_type") or winreg.REG_DWORD)
                    winreg.SetValueEx(key, act["name"], 0, reg_type, int(act["original_value"]))
                return True, f"SMHNR {act['name']} 已还原为 {act['original_value']}", False
            try:
                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    act["subkey"],
                    0,
                    winreg.KEY_SET_VALUE | winreg.KEY_READ,
                ) as key:
                    try:
                        winreg.DeleteValue(key, act["name"])
                    except FileNotFoundError:
                        pass
            except FileNotFoundError:
                pass
            if not act.get("key_existed"):
                try:
                    winreg.DeleteKey(winreg.HKEY_LOCAL_MACHINE, act["subkey"])
                except OSError:
                    pass
            return True, f"SMHNR {act['name']} 已删除并还原为未配置状态", False
        except OSError as exc:
            return False, f"还原 SMHNR 失败: {exc}", False

    if kind == "set_service_start":
        svc = act["service"]
        target_start = int(act["to"])
        subkey = f"{SERVICES_BASE_SUBKEY}\\{svc}"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "Start", 0, winreg.REG_DWORD, target_start)
        except OSError as exc:
            return False, f"修改服务 {svc} Start={target_start} 失败: {exc}", False

        reboot_needed = False
        extra = ""
        if target_start == 4:
            rc_stop, out_stop, err_stop = run_cmd(["sc", "stop", svc], timeout=12)
            if rc_stop == 0:
                extra = "（已发送停服命令）"
            elif act.get("running"):
                reboot_needed = True
                extra = f"（当前无法热停止，重启 Windows 后彻底卸载：{err_stop or out_stop or '内核驱动锁定'}）"
        elif target_start == 3 and act.get("running"):
            reboot_needed = True
            extra = "（当前内核驱动仍在内存中运行，重启 Windows 后彻底卸载并转为按需拉起）"

        label = SERVICE_START_LABELS.get(target_start, str(target_start))
        return True, f"服务 {svc} Start -> {label}{extra}", reboot_needed

    if kind == "remove_reg_value":
        hive = HIVE_MAP[act["hive"]]
        try:
            with winreg.OpenKey(hive, act["subkey"], 0, winreg.KEY_SET_VALUE) as key:
                try:
                    winreg.DeleteValue(key, act["name"])
                except FileNotFoundError:
                    return True, f"注册表项 {act['hive']}\\{act['subkey']}\\{act['name']} 已不存在（跳过）", False
            return True, f"已移除注册表项 {act['hive']}\\{act['subkey']}\\{act['name']}", False
        except OSError as exc:
            return False, f"移除注册表项 {act['name']} 失败: {exc}", False

    if kind == "restore_reg_value":
        hive = HIVE_MAP[act["hive"]]
        try:
            with winreg.CreateKeyEx(hive, act["subkey"], 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, act["name"], 0, int(act["value_type"]), act["value"])
            return True, f"已还原注册表项 {act['hive']}\\{act['subkey']}\\{act['name']}", False
        except OSError as exc:
            return False, f"还原注册表项 {act['name']} 失败: {exc}", False

    return False, f"未知操作类型: {kind}", False


def execute_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """依次执行计划中的所有动作，记录成功/失败明细与重启提醒。"""
    results: list[dict[str, Any]] = []
    succeeded = 0
    failed = 0
    reboot_required = False

    for grp, acts in (plan.get("groups") or {}).items():
        for act in acts:
            ok, msg, need_reboot = _exec_single_action(act)
            if ok:
                succeeded += 1
            else:
                failed += 1
            if need_reboot:
                reboot_required = True
            results.append(
                {
                    "group": grp,
                    "action": act["action"],
                    "ok": ok,
                    "message": msg,
                    "reboot_required": need_reboot,
                }
            )

    if any(r["group"] in ("udp_stack", "smhnr", "nic") and r["ok"] for r in results):
        run_cmd(["ipconfig", "/flushdns"], timeout=10)

    return {
        "mode": plan.get("mode"),
        "succeeded": succeeded,
        "failed": failed,
        "reboot_required": reboot_required,
        "results": results,
    }


# ============================================================================
# 8. 标准 Windows UAC 提权（ShellExecuteExW runas + 摘要落盘回读）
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
    backup_path: Path | None = None,
) -> tuple[int, dict[str, Any] | None, str]:
    """通过标准 Windows UAC (ShellExecuteExW runas) 启动提权子进程，等待结束并回读摘要 JSON。"""
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    if summary_path.exists():
        try:
            summary_path.unlink()
        except OSError:
            pass

    extra: list[str] = []
    if backup_path is not None and "--backup-file" not in argv:
        extra.extend(["--backup-file", str(backup_path)])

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
# 9. 控制台可读报告输出
# ============================================================================


def print_status_report(state: dict[str, Any], backup_path: Path) -> None:
    print("=" * 72)
    print("Windows UDP 游戏环境与防污染加固状态检查（纯只读）")
    print("=" * 72)

    if "udp_stack" in state:
        u = state["udp_stack"]
        print("[1. udp_stack] Windows 全局 UDP 卸载 (netsh int udp show global):")
        print(f"  URO (Receive Offload) : {u.get('uro') or '未知'} (目标: disabled)")
        print(f"  USO (Send Offload)    : {u.get('uso') or '未知'} (目标: disabled)")

    if "nic" in state:
        n = state["nic"]
        print("[2. nic] 活跃物理有线网卡高级属性与电源管理:")
        if not n.get("found"):
            print("  未发现可用的物理网卡（可通过 --adapter <网卡名> 手动指定）")
        else:
            ad = n["adapter"]
            speed_note = " [警告: 千兆/2.5G 网卡当前协商仅 <=100Mbps，请检查网线/水晶头/路由器口]" if n.get("speed_degraded") else ""
            print(f"  目标网卡 : {ad['name']} | {ad['description']}")
            print(f"  链路状态 : {ad['status']} | 协商速率={ad['link_speed']}{speed_note}")
            print(f"  待优化项 : {len(n['changes'])} 项 | 已达标: {len(n['already_ok'])} 项 | 本网卡不支持: {len(n['unsupported'])} 项")
            for ch in n["changes"]:
                print(f"    - {ch['keyword']:<24} ({ch['display_name']}): 当前={ch['current_value']} ({ch['display_value']}) -> 目标={ch['target_value']}")
            pm = n["power_management"]
            print(
                f"  电源管理 : AllowTurnOff={pm.get('allow_computer_to_turn_off') or '不支持/未返回'} | "
                f"WMI MSPower_DeviceEnable={pm.get('wmi_enable')}"
            )

    if "smhnr" in state:
        s = state["smhnr"]
        cur = s.get("current_value")
        status_txt = "已禁用 SMHNR (安全)" if cur == 1 else "未禁用 SMHNR (存在 16ms 回退物理网卡 DNS 污染风险)"
        print("[3. smhnr] Windows 多宿主智能名称解析防护:")
        print(f"  DisableSmartNameResolution = {cur if cur is not None else '<未设置>'} -> {status_txt}")

    if "drivers" in state:
        d = state["drivers"]
        print("[4. drivers] 第三方加速器 WFP 内核驱动与僵尸服务审计:")
        if not d["detected_drivers"]:
            print("  未发现常见常驻第三方加速器 WFP 内核驱动")
        for drv in d["detected_drivers"]:
            tag = "僵尸内核驱动" if drv["is_zombie"] else "常驻第三方驱动"
            print(
                f"  - {drv['service']:<18} ({drv['display_name']}) | Start={drv['start_label']} | "
                f"运行中={drv['running']} | 判定={tag}"
            )
        if d["service_changes"]:
            print("  待处理服务变更:")
            for ch in d["service_changes"]:
                print(
                    f"    * {ch['service']}: Start {ch['current_start']} -> {ch['target_start']} ({ch['reason']})"
                )
        if d["stale_autostarts"]:
            print("  检测到失效残留自启项:")
            for st in d["stale_autostarts"]:
                print(f"    * {st['hive']}\\{st['subkey']}\\{st['name']} -> {st['value']}")
        if d["missing_requested_services"]:
            print(f"  [提示] 以下手动指定的服务在本机未找到: {', '.join(d['missing_requested_services'])}")

    if "autostart" in state:
        a = state["autostart"]
        print("[5. autostart] HKCU Run 重复 Clash 自启项审计:")
        if not a["duplicate_groups"]:
            print(f"  未发现重复 Clash 自启项（当前 HKCU Run 共 {a['total_hkcu_run']} 项）")
        else:
            for grp in a["duplicate_groups"]:
                rem_names = [x["name"] for x in grp["remove"]]
                print(f"  - 可执行文件: {grp['executable']}")
                print(f"      保留: {grp['keep']['name']} | 拟移除重复项: {rem_names}")

    bak = load_backup(backup_path)
    print("-" * 72)
    if bak and bak.get("groups"):
        print(
            f"持久化备份: {backup_path} (首次创建={bak.get('created_at')}, "
            f"已备份组={list(bak['groups'].keys())})"
        )
    else:
        print(f"持久化备份: 暂无（首次 --apply 时自动保存至 {backup_path}）")


def print_plan_preview(plan: dict[str, Any], backup_path: Path) -> None:
    mode_zh = "应用加固" if plan["mode"] == "apply" else "一键还原"
    print("=" * 72)
    print(f"[预览 --dry-run] {mode_zh}执行计划（共 {plan['total_actions']} 项操作，需管理员权限={plan['needs_admin']}）")
    print("=" * 72)
    if plan["total_actions"] == 0:
        print("  无需变更：目标规则组均已处于预期状态（或无可还原记录）。")
        return
    for grp, acts in (plan.get("groups") or {}).items():
        if not acts:
            continue
        print(f"[{grp}] ({len(acts)} 项):")
        for act in acts:
            kind = act["action"]
            if kind == "set_udp_global":
                print(f"  - {act['label']}: {act.get('from', '?')} -> {act['to']}")
            elif kind == "set_nic_property":
                print(f"  - 网卡 [{act['adapter']}] {act['keyword']}: {act.get('from', '?')} -> {act['to']}")
            elif kind == "set_nic_power_mgmt":
                print(f"  - 网卡 [{act['adapter']}] AllowComputerToTurnOffDevice: {act.get('from', '?')} -> {act['to']}")
            elif kind == "set_wmi_power_enable":
                print(f"  - 网卡 [{act['adapter']}] WMI MSPower_DeviceEnable: {act.get('from', '?')} -> {act['to']}")
            elif kind == "set_smhnr":
                print(f"  - 注册表 SMHNR {act['name']}: {act.get('from')} -> DWORD {act['to']}")
            elif kind == "restore_smhnr":
                desc = f"还原为 {act['original_value']}" if act.get("value_existed") else "删除该值"
                print(f"  - 注册表 SMHNR {act['name']}: {desc}")
            elif kind == "set_service_start":
                print(f"  - 服务 {act['service']}: Start {act.get('from', '?')} -> {act['to']} ({act.get('reason', '')})")
            elif kind == "remove_reg_value":
                print(f"  - 移除自启项 {act['hive']}\\{act['subkey']}\\{act['name']} ({act.get('reason', '')})")
            elif kind == "restore_reg_value":
                print(f"  - 还原自启项 {act['hive']}\\{act['subkey']}\\{act['name']} = {act['value']}")
    for hint in plan.get("reboot_hints") or []:
        print(f"  [重启提示] {hint}")
    print(f"  [备份文件] {backup_path}")


def print_execution_summary(exec_res: dict[str, Any], backup_path: Path) -> None:
    print("=" * 72)
    print(
        f"执行完成 (模式={exec_res.get('mode')}): 成功 {exec_res.get('succeeded', 0)} 项，"
        f"失败 {exec_res.get('failed', 0)} 项"
    )
    print("=" * 72)
    for item in exec_res.get("results") or []:
        tag = "OK  " if item["ok"] else "FAIL"
        print(f"  [{tag}] [{item['group']}] {item['message']}")
    if exec_res.get("reboot_required"):
        print("-" * 72)
        print("[重要提示] 部分已加载的内核驱动需重启 Windows 才会从内存中彻底卸载。")
    print(f"[备份路径] {backup_path}")


# ============================================================================
# 10. CLI 入口与主流程
# ============================================================================


def parse_groups(raw: str | None) -> list[str]:
    if not raw:
        return list(ALL_GROUPS)
    tokens = parse_csv_tokens(raw)
    invalid = [t for t in tokens if t not in ALL_GROUPS]
    if invalid:
        raise ValueError(f"不支持的规则组: {invalid}（可选: {', '.join(ALL_GROUPS)}）")
    return tokens


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Windows UDP 游戏网络、网卡节能卸载、SMHNR 防污染、僵尸驱动与重复自启可逆加固工具"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="仅只读查看当前各规则组状态与备份情况（默认）")
    mode.add_argument("--apply", action="store_true", help="保存首次原始备份并应用加固（需管理员时自动触发标准 UAC）")
    mode.add_argument("--restore", action="store_true", help="从首次原始备份一键还原系统状态")
    parser.add_argument("--dry-run", action="store_true", help="仅预览将执行的变更计划，不修改系统（可单独使用或配合 --apply / --restore）")
    parser.add_argument("--only", type=str, default=None, help=f"仅操作指定规则组，逗号分隔（可选: {','.join(ALL_GROUPS)}）")
    parser.add_argument("--disable-services", type=str, default=None, help="额外指定要安全禁用 (Start=4) 的服务名，逗号分隔")
    parser.add_argument("--manual-services", type=str, default=None, help="将指定服务改为按需启动 (Start=3 Manual)，逗号分隔（如: nfwfp）")
    parser.add_argument("--adapter", type=str, default=None, help="手动指定目标物理网卡名称（默认自动识别活跃物理有线网卡）")
    parser.add_argument("--backup-file", type=Path, default=None, help="自定义备份 JSON 路径（默认 %%LOCALAPPDATA%%\\net-guard-kit\\udp_gaming_backup.json）")
    parser.add_argument("--json-out", type=Path, default=None, help="可选：导出结构化 JSON 报告路径")
    parser.add_argument("--no-uac", action="store_true", help="权限不足时不弹出 UAC，直接返回非零退出码")
    parser.add_argument("--elevated-summary", type=Path, default=None, help=argparse.SUPPRESS)

    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    args = parser.parse_args(raw_argv)

    try:
        groups = parse_groups(args.only)
    except ValueError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    backup_path = args.backup_file or default_backup_path()
    disable_svcs = parse_csv_tokens(args.disable_services)
    manual_svcs = parse_csv_tokens(args.manual_services)

    def _emit_json(payload: dict[str, Any]) -> None:
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.elevated_summary is not None:
            args.elevated_summary.parent.mkdir(parents=True, exist_ok=True)
            args.elevated_summary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # 模式 1：--restore
    if args.restore:
        bak = load_backup(backup_path)
        if not bak or not bak.get("groups"):
            msg = f"未找到可还原的备份文件: {backup_path}"
            print(f"[错误] {msg}", file=sys.stderr)
            _emit_json({"mode": "restore", "ok": False, "error": msg})
            return 1

        plan = build_restore_plan(bak, groups)
        if args.dry_run:
            print_plan_preview(plan, backup_path)
            _emit_json({"mode": "restore-dry-run", "groups": groups, "backup_path": str(backup_path), "plan": plan})
            return 0

        if plan["total_actions"] == 0:
            print(f"[跳过] 备份文件 {backup_path} 中不包含规则组 {groups} 的待还原条目。")
            _emit_json({"mode": "restore", "ok": True, "plan": plan, "execution": {"succeeded": 0, "failed": 0, "results": []}})
            return 0

        if plan["needs_admin"] and not is_admin():
            if args.no_uac:
                msg = "还原系统/网卡/注册表/服务需要管理员权限（已启用 --no-uac）。"
                print(f"[错误] {msg}", file=sys.stderr)
                _emit_json({"mode": "restore", "ok": False, "error": msg})
                return 1
            print("当前非管理员权限，即将弹出 Windows UAC 授权窗口执行一键还原，请点击「是」确认...")
            summary_file = default_temp_log_dir() / f"udp_restore_summary_{os.getpid()}.json"
            rc, summary_data, err = run_elevated_self(raw_argv, summary_file, backup_path=backup_path)
            if err:
                print(f"[错误] {err}", file=sys.stderr)
                return rc or 1
            if summary_data and isinstance(summary_data.get("execution"), dict):
                print_execution_summary(summary_data["execution"], backup_path)
                if args.json_out is not None:
                    args.json_out.parent.mkdir(parents=True, exist_ok=True)
                    args.json_out.write_text(json.dumps(summary_data, ensure_ascii=False, indent=2), encoding="utf-8")
            return rc

        exec_res = execute_plan(plan)
        if exec_res["failed"] == 0:
            bak["last_restored_at"] = datetime.datetime.now().isoformat(timespec="seconds")
            save_backup(backup_path, bak)
        print_execution_summary(exec_res, backup_path)
        payload = {"mode": "restore", "ok": exec_res["failed"] == 0, "backup_path": str(backup_path), "plan": plan, "execution": exec_res}
        _emit_json(payload)
        return 0 if exec_res["failed"] == 0 else 1

    # 探测当前状态（--status / --dry-run / --apply 共用）
    state = collect_full_state(
        groups,
        adapter_override=args.adapter,
        disable_services=disable_svcs,
        manual_services=manual_svcs,
    )

    if not args.dry_run and not args.apply:
        print_status_report(state, backup_path)
        _emit_json({"mode": "status", "groups": groups, "backup_path": str(backup_path), "state": state})
        return 0

    plan = build_apply_plan(state, groups)

    if args.dry_run:
        print_status_report(state, backup_path)
        print()
        print_plan_preview(plan, backup_path)
        _emit_json({"mode": "dry-run", "groups": groups, "backup_path": str(backup_path), "state": state, "plan": plan})
        return 0

    # 模式 3：--apply
    if plan["total_actions"] == 0:
        print("[跳过] 所选规则组均已处于目标加固状态，无需修改。")
        _emit_json({"mode": "apply", "ok": True, "backup_path": str(backup_path), "plan": plan, "execution": {"succeeded": 0, "failed": 0, "results": []}})
        return 0

    if plan["needs_admin"] and not is_admin():
        if args.no_uac:
            msg = "应用系统/网卡/注册表/服务加固需要管理员权限（已启用 --no-uac）。"
            print(f"[错误] {msg}", file=sys.stderr)
            _emit_json({"mode": "apply", "ok": False, "error": msg})
            return 1
        print("当前非管理员权限，即将弹出 Windows UAC 授权窗口应用加固，请点击「是」确认...")
        summary_file = default_temp_log_dir() / f"udp_apply_summary_{os.getpid()}.json"
        rc, summary_data, err = run_elevated_self(raw_argv, summary_file, backup_path=backup_path)
        if err:
            print(f"[错误] {err}", file=sys.stderr)
            return rc or 1
        if summary_data and isinstance(summary_data.get("execution"), dict):
            print_execution_summary(summary_data["execution"], backup_path)
            if args.json_out is not None:
                args.json_out.parent.mkdir(parents=True, exist_ok=True)
                args.json_out.write_text(json.dumps(summary_data, ensure_ascii=False, indent=2), encoding="utf-8")
        return rc

    existing_bak = load_backup(backup_path)
    merged_bak = merge_backup_snapshot(existing_bak, plan["backup_seed"])
    save_backup(backup_path, merged_bak)
    print(f"[备份] 首次原始基线已安全持久化至: {backup_path}")

    exec_res = execute_plan(plan)
    print_execution_summary(exec_res, backup_path)
    payload = {
        "mode": "apply",
        "ok": exec_res["failed"] == 0,
        "backup_path": str(backup_path),
        "plan": plan,
        "execution": exec_res,
    }
    _emit_json(payload)
    return 0 if exec_res["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
