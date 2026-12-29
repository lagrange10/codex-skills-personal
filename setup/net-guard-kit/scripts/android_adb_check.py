"""Android 手机 ADB 零依赖只读网络体检脚本（仅使用 Python 3.10+ 标准库）。

核心特点：
1. 无需在手机端安装 Termux 或 Python，直接复用手机系统内置 /system/bin/curl 与系统只读命令，
   从电脑端以手机真实网络栈（VPN/TUN）完成检测。
2. 6 大检查模块：
   - 设备与环境：品牌/型号/Android 版本、curl 可用性、代理客户端与 Termux 包名白名单识别。
   - VPN/TUN 与 IPv6 防泄露：检查 tun* 路由表、unreachable IPv6 兜底、DNS 地址与实测 IPv6 直连泄露。
   - 出口 IP 与地区一致性：IPv4 出口、claude.ai/cdn-cgi/trace、cloudflare.com/cdn-cgi/trace。
   - 核心服务连通性：Google 204、Claude trace、Anthropic API、Cloudflare trace。
   - 时区、语言、浏览器与私人 DNS 审计：auto_time_zone、persist.sys.timezone、locale 与浏览器类型。
   - 出口纯净度评分：按需复用电脑端同目录 ip_purity.py 评估手机出口 IPv4 与伴随 IPv6（可 --skip-purity 跳过）。
3. 严格脱敏与只读：
   - 不读取或打印代理客户端私有配置、订阅链接、节点 server 或密钥；
   - JSON 报告与默认输出对无线 ADB IP:端口与真实序列号做脱敏/哈希处理；
   - 仅当用户显式传入 --open-checkmyip 时，才在手机默认浏览器拉起 checkmyip.com。
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import ipaddress
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

PROXY_PACKAGE_KEYWORDS: tuple[str, ...] = (
    "com.v2ray.ang",
    "clash",
    "mihomo",
    "flclash",
    "nekobox",
    "singbox",
    "io.nekohasekai.sfa",
    "surfboard",
    "shadowsocks",
    "karing",
    "hiddify",
    "v2ray",
    "xray",
)

INTL_BROWSER_KEYWORDS: tuple[str, ...] = (
    "com.android.chrome",
    "com.microsoft.emmx",
    "org.mozilla.firefox",
    "com.brave.browser",
    "org.cromite",
    "com.kiwibrowser",
    "com.duckduckgo.mobile.android",
)

CN_BROWSER_KEYWORDS: tuple[str, ...] = (
    "com.ucmobile",
    "com.hihonor.baidu.browser",
    "com.tencent.mtt",
    "com.quark.browser",
    "com.baidu.searchbox",
    "com.heytap.browser",
    "com.android.browser",
    "com.miui.browser",
    "com.vivo.browser",
)

# 常见出口国家 -> 预期 IANA 时区精确集合或前缀
COUNTRY_TO_IANA_MATCH: dict[str, tuple[str, ...]] = {
    "CN": ("Asia/Shanghai", "Asia/Chongqing", "Asia/Harbin", "Asia/Urumqi"),
    "HK": ("Asia/Hong_Kong",),
    "MO": ("Asia/Macau",),
    "TW": ("Asia/Taipei",),
    "SG": ("Asia/Singapore",),
    "JP": ("Asia/Tokyo",),
    "KR": ("Asia/Seoul",),
    "US": ("America/", "Pacific/Honolulu"),
    "CA": ("America/",),
    "GB": ("Europe/London",),
    "UK": ("Europe/London",),
    "DE": ("Europe/Berlin",),
    "FR": ("Europe/Paris",),
    "NL": ("Europe/Amsterdam",),
    "FI": ("Europe/Helsinki",),
    "AU": ("Australia/",),
    "NZ": ("Pacific/Auckland",),
}

# 国内运营商常见公网 IPv6 前缀（用于识别真实直连泄露）
CN_ISP_IPV6_PREFIXES: tuple[str, ...] = ("2408:", "2409:", "240e:", "240a:", "2402:")

SERVICE_PROBES: tuple[tuple[str, str, tuple[int, ...]], ...] = (
    ("google_204", "https://www.google.com/generate_204", (204,)),
    ("claude_trace", "https://claude.ai/cdn-cgi/trace", (200,)),
    ("anthropic_api", "https://api.anthropic.com/v1/messages", (200, 400, 401, 403, 405)),
    ("cloudflare_trace", "https://www.cloudflare.com/cdn-cgi/trace", (200,)),
)


# ============================================================================
# 1. ADB 基础能力与脱敏工具（同时供 toggle_timezone.py --adb 复用）
# ============================================================================

def mask_serial(serial: str) -> str:
    """对无线 ADB IP:端口或设备序列号脱敏，避免内网地址或唯一 ID 落盘/外泄。"""
    s = (serial or "").strip()
    if not s:
        return "unknown"
    m = re.match(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3}):(\d+)$", s)
    if m:
        return f"{m.group(1)}.{m.group(2)}.x.x:{m.group(5)}"
    if len(s) <= 4:
        return "****"
    return f"{s[:2]}****{s[-2:]}"


def device_backup_key(serial: str, hw_serial: str = "") -> str:
    """生成不含明文序列号/IP 的稳定设备备份键（SHA-256 前 12 位）。"""
    raw = (hw_serial or "").strip() or (serial or "").strip()
    if raw.lower() in ("", "unknown"):
        raw = (serial or "default").strip()
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def parse_adb_devices(output: str) -> list[dict[str, str]]:
    """解析 `adb devices -l` 输出，仅返回 state == 'device' 的在线设备。"""
    devices: list[dict[str, str]] = []
    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2 or parts[1] != "device":
            continue
        info: dict[str, str] = {"serial": parts[0], "state": parts[1]}
        for tok in parts[2:]:
            if ":" in tok:
                k, v = tok.split(":", 1)
                info[k] = v
        devices.append(info)
    return devices


def adb_run(serial: str | None, *args: str, timeout: int = 12) -> tuple[int, str, str]:
    """执行 adb 命令并返回 (returncode, stdout, stderr)。"""
    if not shutil.which("adb"):
        return 127, "", "未找到 adb 命令，请确认已安装 Android Platform-Tools 并加入 PATH。"
    cmd = ["adb"]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return 124, "", f"adb 命令超时 (>{timeout}s)"
    except OSError as exc:
        return 126, "", str(exc)


def list_online_adb_devices() -> tuple[list[dict[str, str]], str]:
    rc, out, err = adb_run(None, "devices", "-l", timeout=8)
    if rc != 0:
        return [], err or out or f"adb devices 失败 (rc={rc})"
    return parse_adb_devices(out), ""


def resolve_adb_serial(serial_override: str | None = None) -> tuple[str | None, list[dict[str, str]], str]:
    """自动选择唯一在线 ADB 设备，或校验 --serial 指定的设备。"""
    devices, err = list_online_adb_devices()
    if err:
        return None, [], err
    if not devices:
        return None, [], "未检测到在线 Android 设备（请在手机开启「USB 调试」或完成无线调试配对）。"
    if serial_override:
        matched = next((d for d in devices if d["serial"] == serial_override), None)
        if not matched:
            return None, devices, f"未找到在线设备: {mask_serial(serial_override)}（当前在线 {len(devices)} 台）。"
        return serial_override, devices, ""
    if len(devices) > 1:
        labels = ", ".join(f"{d.get('model') or 'Android'}({mask_serial(d['serial'])})" for d in devices)
        return None, devices, f"检测到多台在线设备: {labels}。请通过 --serial 明确指定目标设备。"
    return devices[0]["serial"], devices, ""


def get_android_timezone_state(serial: str) -> dict[str, str]:
    """读取手机当前 auto_time_zone、persist.sys.timezone 与设备识别信息。"""
    _, auto_tz, _ = adb_run(serial, "shell", "settings", "get", "global", "auto_time_zone", timeout=8)
    _, tz_id, _ = adb_run(serial, "shell", "getprop", "persist.sys.timezone", timeout=8)
    _, brand, _ = adb_run(serial, "shell", "getprop", "ro.product.brand", timeout=8)
    _, model, _ = adb_run(serial, "shell", "getprop", "ro.product.model", timeout=8)
    _, android_ver, _ = adb_run(serial, "shell", "getprop", "ro.build.version.release", timeout=8)
    _, hw_serial, _ = adb_run(serial, "shell", "getprop", "ro.serialno", timeout=8)
    if hw_serial.lower() in ("unknown", ""):
        hw_serial = ""
    return {
        "auto_time_zone": auto_tz.strip(),
        "timezone": tz_id.strip(),
        "brand": brand.strip(),
        "model": model.strip(),
        "android_version": android_ver.strip(),
        "backup_key": device_backup_key(serial, hw_serial),
        "label": f"{brand.strip()} {model.strip()}".strip() or "Android",
        "masked_serial": mask_serial(serial),
    }


# ============================================================================
# 2. 解析辅助函数（纯函数，便于离线单元测试）
# ============================================================================

def parse_cf_trace(text: str) -> dict[str, str]:
    """解析 Cloudflare / Claude 的 /cdn-cgi/trace 键值响应。"""
    data: dict[str, str] = {}
    for line in (text or "").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip()
    return data


def parse_vpn_connectivity(dumpsys_text: str) -> dict[str, Any]:
    """从 `dumpsys connectivity` 脱敏提取 VPN 接口、DNS 地址与 VALIDATED 状态。"""
    result: dict[str, Any] = {
        "vpn_active": False,
        "interface": "",
        "dns_addresses": [],
        "validated": False,
    }
    for ln in (dumpsys_text or "").splitlines():
        if "VPN:" in ln or ("tun" in ln and "DnsAddresses:" in ln):
            if "CONNECTED" in ln or "DnsAddresses:" in ln:
                result["vpn_active"] = True
            m_if = re.search(r"InterfaceName:\s*(\S+)", ln)
            if m_if:
                result["interface"] = m_if.group(1)
            m_dns = re.search(r"DnsAddresses:\s*\[([^\]]*)\]", ln)
            if m_dns:
                addrs = [a.strip().lstrip("/") for a in m_dns.group(1).split(",") if a.strip()]
                result["dns_addresses"] = addrs
            if "VALIDATED" in ln:
                result["validated"] = True
    return result


def analyze_android_routes(ipv4_routes: str, ipv6_routes: str) -> dict[str, Any]:
    """分析 Android IPv4/IPv6 路由表，检查 tun* 接管与 unreachable IPv6 兜底。"""
    tun_v4_ifaces: set[str] = set()
    tun_v6_unreachable = False
    phys_v6_global_default: list[str] = []

    for ln in (ipv4_routes or "").splitlines():
        m = re.search(r"\bdev\s+(tun\d+)\b", ln)
        if m:
            tun_v4_ifaces.add(m.group(1))

    for ln in (ipv6_routes or "").splitlines():
        low = ln.lower()
        if "unreachable default" in low and ("dev lo" in low or "tun" in low):
            tun_v6_unreachable = True
        m_phys = re.match(r"^\s*default\s+via\s+\S+\s+dev\s+(wlan\d+|rmnet_data\d+|eth\d+)\b", ln)
        if m_phys:
            iface = m_phys.group(1)
            if iface not in phys_v6_global_default:
                phys_v6_global_default.append(iface)

    return {
        "tun_v4_interfaces": sorted(tun_v4_ifaces),
        "tun_v4_active": bool(tun_v4_ifaces),
        "tun_v6_unreachable_guard": tun_v6_unreachable,
        "physical_v6_default_ifaces": phys_v6_global_default,
    }


def classify_installed_packages(pm_output: str) -> dict[str, list[str]]:
    """从 `pm list packages` 白名单归类代理客户端、Termux 与浏览器类型。"""
    pkgs = [ln.replace("package:", "").strip() for ln in (pm_output or "").splitlines() if ln.strip()]
    proxy_apps: list[str] = []
    intl_browsers: list[str] = []
    cn_browsers: list[str] = []
    has_termux = False

    for pkg in pkgs:
        low = pkg.lower()
        if low == "com.termux":
            has_termux = True
        if any(k in low for k in PROXY_PACKAGE_KEYWORDS) and low != "com.android.modulemetadata":
            proxy_apps.append(pkg)
        if any(k in low for k in INTL_BROWSER_KEYWORDS):
            intl_browsers.append(pkg)
        elif any(k in low for k in CN_BROWSER_KEYWORDS):
            cn_browsers.append(pkg)

    return {
        "proxy_apps": sorted(set(proxy_apps)),
        "intl_browsers": sorted(set(intl_browsers)),
        "cn_browsers": sorted(set(cn_browsers)),
        "has_termux": has_termux,
    }


def check_android_timezone_match(tz_id: str, exit_country: str) -> dict[str, Any]:
    """比对手机 IANA 时区与出口国家代码是否匹配。"""
    cc = (exit_country or "").strip().upper()
    tz = (tz_id or "").strip()
    if not cc or not tz or cc not in COUNTRY_TO_IANA_MATCH:
        return {"checked": False, "consistent": None, "expected": ""}
    patterns = COUNTRY_TO_IANA_MATCH[cc]
    matched = any((tz == p if not p.endswith("/") else tz.startswith(p)) for p in patterns)
    return {
        "checked": True,
        "consistent": matched,
        "expected": " / ".join(patterns),
    }


def is_valid_public_ip(raw: str) -> tuple[str | None, int | None]:
    try:
        addr = ipaddress.ip_address((raw or "").strip())
        if addr.is_global:
            return str(addr), addr.version
    except ValueError:
        pass
    return None, None


def is_cn_isp_ipv6(raw: str) -> bool:
    s = (raw or "").strip().lower()
    return any(s.startswith(pfx) for pfx in CN_ISP_IPV6_PREFIXES)


def parse_curl_probe_output(output: str) -> tuple[int | None, float | None, str]:
    parts = (output or "").strip().split()
    if len(parts) < 2:
        return None, None, ""
    try:
        code = int(parts[0])
    except ValueError:
        code = None
    try:
        elapsed = float(parts[1].rstrip("s"))
    except ValueError:
        elapsed = None
    remote_ip = parts[2] if len(parts) >= 3 else ""
    return code, elapsed, remote_ip


# ============================================================================
# 3. 手机端只读探测主流程
# ============================================================================

def _curl_on_device(serial: str, url: str, *, timeout: int = 8, family: str = "") -> tuple[int, str, str]:
    fam_flag = f"-{family} " if family in ("4", "6") else ""
    return adb_run(serial, "shell", f"curl {fam_flag}-sS -m {timeout} '{url}'", timeout=timeout + 5)


def run_android_audit(
    serial: str,
    *,
    timeout: int = 8,
    skip_purity: bool = False,
    open_checkmyip: bool = False,
) -> dict[str, Any]:
    """对指定 ADB 设备执行完整只读网络体检。"""
    tz_state = get_android_timezone_state(serial)
    _, has_curl_out, _ = adb_run(serial, "shell", "which", "curl", timeout=6)
    has_curl = bool(has_curl_out.strip())
    _, pm_out, _ = adb_run(serial, "shell", "pm", "list", "packages", timeout=10)
    pkg_info = classify_installed_packages(pm_out)

    # 模块 2：VPN/TUN 与 IPv6 路由防泄露
    _, v4_routes, _ = adb_run(serial, "shell", "ip", "route", "show", "table", "all", timeout=8)
    _, v6_routes, _ = adb_run(serial, "shell", "ip", "-6", "route", "show", "table", "all", timeout=8)
    route_info = analyze_android_routes(v4_routes, v6_routes)
    _, conn_dump, _ = adb_run(serial, "shell", "dumpsys", "connectivity", timeout=10)
    vpn_info = parse_vpn_connectivity(conn_dump)

    ipv6_probe: dict[str, Any] = {"status": "SKIP", "ip": "", "detail": "无 curl"}
    if has_curl:
        rc6, out6, err6 = _curl_on_device(serial, "https://api6.ipify.org", timeout=timeout, family="6")
        ip6, ver6 = is_valid_public_ip(out6)
        if rc6 == 0 and ip6 and ver6 == 6:
            leaked_cn = is_cn_isp_ipv6(ip6)
            ipv6_probe = {
                "status": "FAIL" if leaked_cn else "WARN",
                "ip": ip6,
                "leaked_cn_isp": leaked_cn,
                "detail": "实测直出国内运营商公网 IPv6，存在绕过 VPN 泄露风险" if leaked_cn else "存在公网 IPv6 出口，请核对是否属于当前代理节点",
            }
        else:
            ipv6_probe = {
                "status": "PASS",
                "ip": "",
                "leaked_cn_isp": False,
                "detail": f"IPv6 直连已被阻断或不可达 (rc={rc6}: {(err6 or out6)[:80]})",
            }

    # 模块 3：出口 IP 与地区一致性
    ipv4_egress = ""
    claude_trace: dict[str, str] = {}
    cf_trace: dict[str, str] = {}
    if has_curl:
        rc4, out4, _ = _curl_on_device(serial, "https://api.ipify.org", timeout=timeout, family="4")
        cand4, ver4 = is_valid_public_ip(out4)
        if rc4 == 0 and cand4 and ver4 == 4:
            ipv4_egress = cand4
        rc_cl, out_cl, _ = _curl_on_device(serial, "https://claude.ai/cdn-cgi/trace", timeout=timeout)
        if rc_cl == 0:
            claude_trace = parse_cf_trace(out_cl)
        rc_cf, out_cf, _ = _curl_on_device(serial, "https://www.cloudflare.com/cdn-cgi/trace", timeout=timeout)
        if rc_cf == 0:
            cf_trace = parse_cf_trace(out_cf)

    exit_country = (claude_trace.get("loc") or cf_trace.get("loc") or "").upper()
    claude_ip = claude_trace.get("ip") or ""
    claude_ip_clean, claude_ip_ver = is_valid_public_ip(claude_ip)

    # 模块 4：核心服务连通性
    services: list[dict[str, Any]] = []
    if has_curl:
        for name, url, ok_codes in SERVICE_PROBES:
            rc_s, out_s, _ = adb_run(
                serial,
                "shell",
                f"curl -sS -m {timeout} -o /dev/null -w '%{{http_code}} %{{time_total}}s %{{remote_ip}}' '{url}'",
                timeout=timeout + 5,
            )
            code, elapsed, remote_ip = parse_curl_probe_output(out_s)
            ok = (rc_s == 0) and (code in ok_codes)
            services.append({
                "name": name,
                "ok": ok,
                "http_code": code,
                "seconds": elapsed,
                "remote_ip": remote_ip,
            })

    # 模块 5：时区、语言、浏览器与私人 DNS
    _, locale_prop, _ = adb_run(serial, "shell", "getprop", "persist.sys.locale", timeout=6)
    _, locale_setting, _ = adb_run(serial, "shell", "settings", "get", "system", "system_locales", timeout=6)
    _, private_dns_mode, _ = adb_run(serial, "shell", "settings", "get", "global", "private_dns_mode", timeout=6)
    tz_check = check_android_timezone_match(tz_state["timezone"], exit_country)

    # 模块 6：复用电脑端 ip_purity.py 评估手机出口纯净度
    purity_result: dict[str, Any] = {"skipped": True, "reason": "已通过 --skip-purity 跳过"}
    if not skip_purity:
        target_ip = ipv4_egress or (claude_ip_clean or "")
        if target_ip:
            try:
                import ip_purity

                proxy_url, _, _ = ip_purity.detect_local_proxy_url(None)
                v6_hint = claude_ip_clean if (claude_ip_ver == 6 and claude_ip_clean != target_ip) else ""
                rep = ip_purity.evaluate_ip_purity(
                    target_ip=target_ip,
                    proxy_url=proxy_url,
                    timeout=float(timeout),
                    check_google_risk=False,
                    ipv6_hint=v6_hint,
                )
                purity_result = {
                    "skipped": False,
                    "target_ip": rep.target_ip,
                    "score": rep.score,
                    "grade": rep.grade,
                    "status": rep.status,
                    "native_status": rep.native_status,
                    "abuse_country": rep.abuse_country,
                    "owner_region_restricted": rep.owner_region_restricted,
                    "ipv6_hint": rep.ipv6_hint,
                    "ipv6_report": rep.ipv6_report,
                    "summary_lines": ip_purity.format_purity_lines(rep, verbose=False),
                }
            except Exception as exc:
                purity_result = {"skipped": True, "reason": f"调用 ip_purity 失败: {exc}"}
        else:
            purity_result = {"skipped": True, "reason": "未获取到手机公网出口 IP"}

    # 生成可执行建议
    recommendations: list[str] = []
    if not route_info["tun_v4_active"]:
        recommendations.append("未检测到 tun0/TUN 虚拟网卡，请确认手机代理软件（如 v2rayNG / Clash）已开启 VPN 模式。")
    if ipv6_probe.get("status") == "FAIL":
        recommendations.append("实锤手机 IPv6 直连泄露：请在代理客户端设置中启用 IPv6 接管或阻断（绕过禁用/prefer ipv4），并关闭或重配 WLAN IPv6。")
    if tz_check["checked"] and tz_check["consistent"] is False:
        recommendations.append(
            f"手机时区 ({tz_state['timezone']}) 与出口地区 ({exit_country}) 不一致："
            f"可运行 `python scripts\\toggle_timezone.py --adb --set {exit_country} --dry-run` 预览并切换（支持 --restore 恢复）。"
        )
    if not pkg_info["intl_browsers"] and pkg_info["cn_browsers"]:
        recommendations.append("当前仅检测到国产内置浏览器（易携带中文语言与国内指纹），建议安装 Chrome / Edge / Firefox 并单独设置首选网页语言。")
    if private_dns_mode.strip().lower() in ("opportunistic", "off", "null", ""):
        recommendations.append("系统私人 DNS 为自动/关闭模式，建议在手机浏览器打开 https://checkmyip.com/zh-cn 核验上游 DNS 是否泄露。")
    if not purity_result.get("skipped") and purity_result.get("owner_region_restricted"):
        recommendations.append("手机当前出口底层 abuse 归属含受限地区（CN/HK/MO），注册或登录 Claude 等严风控服务时建议更换原生节点。")
    if open_checkmyip:
        adb_run(serial, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", "https://checkmyip.com/zh-cn", timeout=8)

    return {
        "checked_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "device": {
            "label": tz_state["label"],
            "brand": tz_state["brand"],
            "model": tz_state["model"],
            "android_version": tz_state["android_version"],
            "masked_serial": tz_state["masked_serial"],
            "backup_key": tz_state["backup_key"],
            "has_curl": has_curl,
            "has_termux": pkg_info["has_termux"],
            "proxy_apps": pkg_info["proxy_apps"],
        },
        "vpn_and_routes": {
            "vpn": vpn_info,
            "routes": route_info,
            "ipv6_probe": ipv6_probe,
        },
        "egress": {
            "ipv4": ipv4_egress,
            "claude_trace": {k: claude_trace.get(k, "") for k in ("ip", "loc", "colo")},
            "cloudflare_trace": {k: cf_trace.get(k, "") for k in ("ip", "loc", "colo")},
            "exit_country": exit_country,
        },
        "services": services,
        "fingerprint": {
            "auto_time_zone": tz_state["auto_time_zone"],
            "timezone": tz_state["timezone"],
            "timezone_check": tz_check,
            "locale_prop": locale_prop,
            "locale_setting": locale_setting,
            "private_dns_mode": private_dns_mode,
            "intl_browsers": pkg_info["intl_browsers"],
            "cn_browsers": pkg_info["cn_browsers"],
        },
        "purity": purity_result,
        "recommendations": recommendations,
    }


def format_report_text(report: dict[str, Any]) -> str:
    d = report["device"]
    v = report["vpn_and_routes"]
    e = report["egress"]
    f = report["fingerprint"]
    p = report["purity"]

    lines: list[str] = []
    lines.append("=" * 68)
    lines.append("Android 手机 ADB 只读网络体检报告 (net-guard-kit)")
    lines.append("=" * 68)
    lines.append(f"[1] 设备与环境 : {d['label']} | Android {d['android_version']} | 设备标识={d['masked_serial']} (key={d['backup_key']})")
    lines.append(f"    内置工具   : curl={'可用' if d['has_curl'] else '缺失'} | Termux={'已安装' if d['has_termux'] else '未安装（无需安装即可检测）'}")
    lines.append(f"    代理客户端 : {', '.join(d['proxy_apps']) if d['proxy_apps'] else '未匹配到常见包名'}")

    vpn = v["vpn"]
    rt = v["routes"]
    ip6 = v["ipv6_probe"]
    lines.append(
        f"[2] VPN 与路由 : {'[PASS]' if rt['tun_v4_active'] else '[WARN]'} TUN={','.join(rt['tun_v4_interfaces']) or '无'} "
        f"| DNS={','.join(vpn['dns_addresses']) or '未知'} | VALIDATED={vpn['validated']}"
    )
    lines.append(
        f"    IPv6 防护  : [{ip6['status']}] unreachable兜底={rt['tun_v6_unreachable_guard']} "
        f"| 物理默认IPv6接口={','.join(rt['physical_v6_default_ifaces']) or '无'}"
    )
    lines.append(f"                 {ip6['detail']}" + (f" (ip={ip6['ip']})" if ip6.get("ip") else ""))

    cl = e["claude_trace"]
    cf = e["cloudflare_trace"]
    lines.append(f"[3] 手机出口   : IPv4={e['ipv4'] or '获取失败'} | 出口地区={e['exit_country'] or '未知'}")
    lines.append(f"    Claude边缘 : ip={cl.get('ip') or '-'} | loc={cl.get('loc') or '-'} | colo={cl.get('colo') or '-'}")
    lines.append(f"    CF 边缘    : ip={cf.get('ip') or '-'} | loc={cf.get('loc') or '-'} | colo={cf.get('colo') or '-'}")

    ok_cnt = sum(1 for s in report["services"] if s["ok"])
    lines.append(f"[4] 服务连通性 : {ok_cnt}/{len(report['services'])} 通过")
    for s in report["services"]:
        st = "PASS" if s["ok"] else "FAIL"
        lines.append(f"    [{st}] {s['name']:<17s} HTTP={s['http_code'] or '-'} | {s['seconds'] if s['seconds'] is not None else '-'}s")

    tzc = f["timezone_check"]
    if tzc["checked"]:
        tz_badge = "[PASS] 一致" if tzc["consistent"] else f"[WARN] 不一致（预期 {tzc['expected']}）"
    else:
        tz_badge = "[INFO] 未比对"
    lines.append(f"[5] 指纹与DNS  : 时区={f['timezone']} (auto={f['auto_time_zone']}) -> {tz_badge}")
    lines.append(f"    语言/DNS   : locale={f['locale_prop'] or f['locale_setting'] or '-'} | private_dns_mode={f['private_dns_mode'] or '-'}")
    lines.append(
        f"    浏览器     : 国际={','.join(f['intl_browsers']) or '无'} "
        f"| 国产={','.join(f['cn_browsers']) or '无'}"
    )

    lines.append("[6] 出口纯净度 :")
    if p.get("skipped"):
        lines.append(f"    已跳过 ({p.get('reason', '')})")
    else:
        for ln in p.get("summary_lines") or []:
            lines.append("  " + ln)

    lines.append("-" * 68)
    if report["recommendations"]:
        lines.append("建议动作:")
        for i, rec in enumerate(report["recommendations"], 1):
            lines.append(f"  {i}. {rec}")
    else:
        lines.append("建议动作: 未发现明显异常，可按需在手机浏览器复测 https://checkmyip.com/zh-cn 。")
    lines.append("=" * 68)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Android 手机 ADB 零依赖只读网络体检脚本（无需在手机安装 Termux/Python）"
    )
    parser.add_argument("--serial", default=None, help="指定 ADB 设备序列号或 ip:port（仅 1 台在线时自动选择）")
    parser.add_argument("--timeout", type=int, default=8, help="单次手机端 curl 超时秒数（默认 8）")
    parser.add_argument("--skip-purity", action="store_true", help="跳过调用电脑端 ip_purity.py 评估出口纯净度")
    parser.add_argument("--open-checkmyip", action="store_true", help="体检后在手机默认浏览器拉起 checkmyip.com/zh-cn")
    parser.add_argument("--json-out", type=Path, default=None, help="导出脱敏 JSON 体检报告（建议写入临时目录）")
    args = parser.parse_args(argv)

    serial, _, err = resolve_adb_serial(args.serial)
    if err or not serial:
        print(f"[错误] {err}", file=sys.stderr)
        return 1

    report = run_android_audit(
        serial,
        timeout=max(3, args.timeout),
        skip_purity=args.skip_purity,
        open_checkmyip=args.open_checkmyip,
    )
    print(format_report_text(report))

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[报告] 已导出脱敏 JSON: {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
