"""登录后检查 Clash TUN DNS、Google/DoH 分流规则与本地代理 DoH 中继。"""
from __future__ import annotations

import argparse
import ctypes
import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable

if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr is not None and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from fix_clash_dns_tun import (  # noqa: E402
    api_call,
    build_cn_direct_policy_keys,
    build_dns_tun_block,
    extract_custom_fake_ip_filters,
    extract_domain_proxy_servers,
    find_active_profile,
    find_clash_executable,
    patch_profile_content,
    probe_dns_relay,
    probe_tun_dns,
    read_controller_from_yaml,
    reload_clash_smoothly,
)

TASK = "NetGuardKit-Clash-DNS"
SCRIPT = Path(__file__).resolve()
FIX = SCRIPT.with_name("fix_clash_dns_tun.py")
RELAY = SCRIPT.with_name("proxy_dns_relay.py")
RELAY_HOST = "127.0.0.1"
RELAY_PORT = 1054
RELAY_ADDR = f"{RELAY_HOST}:{RELAY_PORT}"
DEFAULT_WATCH_INTERVAL = 5.0
DEFAULT_WATCH_COOLDOWN = 20.0
WATCH_LOG_MAX_BYTES = 512 * 1024
CLASH_PROCESS_NAMES = ("clash-win64.exe", "mihomo.exe", "clash for windows.exe")


def _no_window_flags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def _safe_print(*args: Any, **kwargs: Any) -> None:
    if sys.stdout is not None:
        print(*args, **kwargs)


def _state_dir() -> Path:
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / "net-guard-kit"


def watch_pid_file() -> Path:
    return _state_dir() / "dns_guard_watch.pid"


def route_bypass_state_file() -> Path:
    return _state_dir() / "route_bypass_state.json"


def get_route_bypass_summary(state_file: Path | None = None) -> dict[str, Any]:
    """只读读取物理路由旁路状态文件摘要（松耦合、零外部依赖，读不到时静默返回未配置）。"""
    path = state_file if state_file is not None else route_bypass_state_file()
    empty = {
        "configured": False,
        "enabled_apps": [],
        "managed_cidr_count": 0,
        "state_file": str(path),
    }
    if not path.exists() or not path.is_file():
        return empty
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError, ValueError):
        return empty
    if not isinstance(raw, dict):
        return empty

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
    if not enabled_apps:
        return empty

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

    return {
        "configured": True,
        "enabled_apps": enabled_apps,
        "managed_cidr_count": len(managed_cidrs),
        "state_file": str(path),
    }


def _watch_log_file() -> Path:
    return Path(tempfile.gettempdir()) / "net-guard-kit-logs" / "dns_guard_watch.log"


def _cfw_leveldb_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "clash_win" / "Local Storage" / "leveldb"


def task_command(action: str) -> list[str]:
    if action == "install":
        # 计划任务使用绝对路径，Python 或工具包移动后需重新安装。
        command = subprocess.list2cmdline([sys.executable, str(SCRIPT), "--run"])
        return ["schtasks", "/Create", "/TN", TASK, "/SC", "ONLOGON", "/DELAY", "0001:00", "/TR", command]
    if action == "uninstall":
        return ["schtasks", "/Delete", "/TN", TASK, "/F"]
    return ["schtasks", "/Query", "/TN", TASK, "/V", "/FO", "LIST"]


DOMAINS = (
    "google-analytics.com",
    "gstatic.com",
    "doubleclick.net",
    "youtube.com",
    "youtu.be",
    "ytimg.com",
    "ggpht.com",
)
CLAUDE_DOMAINS = (
    "claude.ai",
    "claude.com",
    "anthropic.com",
    "claudeusercontent.com",
    "statsig.anthropic.com",
    "anthropic.statuspage.io",
)
TEST_HOSTS = (
    "update.googleapis.com",
    "www.google.com",
    "www.google-analytics.com",
    "fonts.gstatic.com",
    "stats.g.doubleclick.net",
    "cloudflare-dns.com",
    "claude.ai",
)
POLICY = "🚀 节点选择"
CLAUDE_POLICY_CANDIDATES = ("🤖 Claude", "🤖 OpenAI", POLICY)
DATA = SCRIPT.with_name("google_domains.txt")
START = "  # net-guard-google-begin\n"
END = "  # net-guard-google-end\n"
DOH_RULES = (
    f"  - 'IP-CIDR,1.1.1.1/32,{POLICY},no-resolve'\n",
    f"  - 'IP-CIDR,1.0.0.1/32,{POLICY},no-resolve'\n",
    f"  - 'DOMAIN,cloudflare-dns.com,{POLICY}'\n",
)


def google_domains() -> tuple[str, ...]:
    lines = [s.strip().lower() for s in DATA.read_text(encoding="utf-8").splitlines() if s.strip() and not s.startswith("#")]
    if len(lines) < 1000 or any(not re.fullmatch(r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)*", d) for d in lines):
        raise RuntimeError("Google 规则集缺失或无效")
    return tuple(dict.fromkeys((*DOMAINS, *lines)))


def _add_no_resolve_to_ip_rule(line: str) -> str:
    """对 IP-CIDR / IP-CIDR6 规则补齐 no-resolve，避免触发无谓 DNS 解析。"""
    m = re.match(r"^(\s*-\s*)(['\"]?)(.*?)(\2)\s*$", line)
    if not m:
        return line
    prefix, quote, body, _ = m.groups()
    parts = [p.strip() for p in body.split(",")]
    if len(parts) < 3 or parts[0].upper() not in ("IP-CIDR", "IP-CIDR6", "SRC-IP-CIDR"):
        return line
    if any(p.lower() == "no-resolve" for p in parts[3:]):
        return line
    parts.append("no-resolve")
    new_body = ",".join(parts)
    q = quote or "'"
    return f"{prefix}{q}{new_body}{q}"


def _optimize_rules_section(rules_body: str, managed_block: str) -> str:
    """在 rules 段顶部放入 DoH+Google 规则，将 GEOIP,CN 移到所有域名规则之后，并为 IP-CIDR 补齐 no-resolve。"""
    body = rules_body
    if START in body or END in body:
        if body.count(START) != 1 or body.count(END) != 1 or body.index(START) > body.index(END):
            raise RuntimeError("规则集边界异常，未修改")
        a, b = body.index(START), body.index(END) + len(END)
        body = body[:a] + body[b:]

    lines = body.splitlines()
    geoip_cn_lines: list[str] = []
    other_lines: list[str] = []
    for line in lines:
        s = line.strip()
        if s.startswith("-"):
            rule = s[1:].strip().strip("'\"")
            parts = [p.strip() for p in rule.split(",")]
            if len(parts) >= 2 and parts[0].upper() == "GEOIP" and parts[1].upper() == "CN":
                geoip_cn_lines.append(line)
                continue
            line = _add_no_resolve_to_ip_rule(line)
        other_lines.append(line)

    # 将 GEOIP,CN 放在所有 DOMAIN* 规则之后（紧贴本地 IP-CIDR / MATCH 之前），避免提前触发本地 DNS。
    insert_at = len(other_lines)
    for i, line in enumerate(other_lines):
        s = line.strip()
        if not s.startswith("-"):
            continue
        rule = s[1:].strip().strip("'\"")
        parts = [p.strip() for p in rule.split(",")]
        rt = parts[0].upper() if parts else ""
        if rt == "MATCH":
            insert_at = i
            break
        if rt in ("IP-CIDR", "IP-CIDR6") and len(parts) >= 3 and parts[2].upper() == "DIRECT":
            insert_at = i
            break

    if geoip_cn_lines:
        other_lines[insert_at:insert_at] = geoip_cn_lines

    rebuilt = managed_block + ("\n".join(other_lines) + "\n" if other_lines else "")
    return rebuilt


def _write_validated_profile(clash_dir: Path, profile: Path, exe: Path, new_text: str) -> None:
    candidate = profile.with_name(profile.name + ".guard-candidate")
    try:
        candidate.write_text(new_text, encoding="utf-8")
        result = subprocess.run(
            [str(exe), "-d", str(clash_dir), "-t", "-f", str(candidate)],
            capture_output=True,
            timeout=30,
            creationflags=_no_window_flags(),
        )
        if result.returncode:
            raise RuntimeError("配置语法校验失败，未修改")
        backup = profile.with_name(
            profile.name + ".before-guard-" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + ".bak"
        )
        shutil.copy2(profile, backup)
        candidate.replace(profile)
    finally:
        candidate.unlink(missing_ok=True)


def detect_claude_policy(profile_text: str, override: str | None = None) -> str:
    """按优先级自动选择 Claude/Anthropic 专属策略组（避免随主策略组误切到受限地区）。"""
    if override:
        return override
    in_groups = False
    found: set[str] = set()
    for line in profile_text.splitlines():
        if line and not line.startswith((" ", "\t", "#", "-")) and ":" in line:
            in_groups = line.split(":", 1)[0].strip().lower() == "proxy-groups"
            continue
        if in_groups:
            m = re.search(r"\bname\s*:\s*['\"]?([^,'\"}\n]+)", line)
            if m:
                found.add(m.group(1).strip())
    for cand in CLAUDE_POLICY_CANDIDATES:
        if cand in found:
            return cand
    return POLICY


def ensure_rules(clash_dir: Path, profile: Path, exe: Path, claude_policy: str | None = None) -> bool:
    """确保 DoH、Claude 与 Google 规则集位于顶部、GEOIP,CN 后置且 IP-CIDR 带 no-resolve；有修改返回 True。"""
    text = profile.read_text(encoding="utf-8")
    marker = "rules:\n"
    if text.count(marker) != 1 or f"MATCH,{POLICY}" not in text:
        raise RuntimeError("无法确认规则段或代理策略组，未修改")
    chosen_claude_policy = detect_claude_policy(text, override=claude_policy)
    managed = (
        START
        + "".join(DOH_RULES)
        + "".join(f"  - 'DOMAIN-SUFFIX,{domain},{chosen_claude_policy}'\n" for domain in CLAUDE_DOMAINS)
        + f"  - 'DOMAIN-KEYWORD,google,{POLICY}'\n"
        + "".join(f"  - 'DOMAIN-SUFFIX,{domain},{POLICY}'\n" for domain in google_domains())
        + END
    )
    prefix, rules_body = text.split(marker, 1)
    # 判断是否存在下一个顶级键（通常 rules 在文件末尾）
    new_rules_body = _optimize_rules_section(rules_body, managed)
    new_text = prefix + marker + new_rules_body
    if new_text == text:
        return False
    _write_validated_profile(clash_dir, profile, exe, new_text)
    return True


def ensure_dns_config(clash_dir: Path, profile: Path, exe: Path, relay_addr: str = RELAY_ADDR) -> bool:
    """确保 dns.nameserver 指向本地代理 DoH 中继，且 nameserver-policy 含域名节点防死锁与国内直连域名；有修改返回 True。

    国内直连域名只按配置静态推导（内置基线 + 明确直连规则），不读运行态选择，保证重复运行幂等。
    """
    text = profile.read_text(encoding="utf-8")
    policy_domains = extract_domain_proxy_servers(text)
    custom_fake_ip_filters = extract_custom_fake_ip_filters(text)
    desired_block = build_dns_tun_block(
        relay_addr=relay_addr,
        direct_policy_domains=policy_domains,
        include_cn_policy=True,
        cn_direct_domains=build_cn_direct_policy_keys(text),
        extra_fake_ip_filters=custom_fake_ip_filters,
    )
    new_text = patch_profile_content(text, desired_block)
    if new_text == text:
        return False
    _write_validated_profile(clash_dir, profile, exe, new_text)
    return True


def _find_pythonw() -> str:
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe":
        return str(py)
    cand = py.with_name("pythonw.exe")
    return str(cand) if cand.exists() else str(py)


def ensure_proxy_dns_relay(timeout: float = 12.0) -> bool:
    """确保 proxy_dns_relay.py 在后台存活并真实通过代理返回 NOERROR。"""
    ok, _, _ = probe_dns_relay(RELAY_HOST, RELAY_PORT, timeout=4.0)
    if ok:
        return True
    if not RELAY.exists():
        raise RuntimeError("缺失 proxy_dns_relay.py")

    creationflags = 0
    if os.name == "nt":
        py_exec = _find_pythonw()
        if Path(py_exec).name.lower() == "pythonw.exe":
            creationflags = (
                getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        else:
            creationflags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
    else:
        py_exec = _find_pythonw()
    subprocess.Popen(
        [py_exec, str(RELAY)],
        cwd=str(RELAY.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creationflags,
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(0.5)
        ok, _, _ = probe_dns_relay(RELAY_HOST, RELAY_PORT, timeout=3.0)
        if ok:
            return True
    return False


def verify_routes_and_close_old(clash_dir: Path) -> None:
    ctrl, secret = read_controller_from_yaml(clash_dir / "config.yaml")
    if not ctrl or ctrl.rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
        raise RuntimeError("未找到本机控制接口")
    for host in TEST_HOSTS:
        with socket.create_connection(("127.0.0.1", 7890), timeout=8) as sock:
            port = str(sock.getsockname()[1])
            sock.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode())
            sock.settimeout(8)
            if b" 200 " not in sock.recv(1024).split(b"\r\n", 1)[0]:
                raise RuntimeError(f"{host} 代理测试连接失败")
            match = []
            for _ in range(15):
                _, raw = api_call(ctrl, secret, "/connections")
                connections = json.loads(raw).get("connections", [])
                match = [
                    c
                    for c in connections
                    if str(c.get("metadata", {}).get("sourcePort")) == port
                    and c.get("metadata", {}).get("host") == host
                ]
                if match:
                    break
                time.sleep(0.1)
            if not match or any("DIRECT" in c.get("chains", []) or "REJECT" in c.get("chains", []) for c in match):
                raise RuntimeError(f"{host} 新连接未确认经过代理")
    _, raw = api_call(ctrl, secret, "/connections")
    domains = google_domains()
    for conn in json.loads(raw).get("connections", []):
        host = conn.get("metadata", {}).get("host", "").lower()
        if ("google" in host or any(host == d or host.endswith("." + d) for d in domains)) and "DIRECT" in conn.get("chains", []):
            api_call(ctrl, secret, "/connections/" + urllib.parse.quote(conn["id"], safe=""), method="DELETE")


def _leveldb_sort_key(path: Path) -> tuple[int, int, float, str]:
    m = re.match(r"^(\d+)", path.stem)
    num = int(m.group(1)) if m else -1
    is_log = 1 if path.suffix.lower() == ".log" else 0
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    return (num, is_log, mtime, path.name.lower())


def _decode_leveldb_tail(tail: bytes, prefer_utf16: bool = False) -> str:
    if not tail:
        return ""
    if prefer_utf16:
        even = tail[: len(tail) - (len(tail) % 2)]
        try:
            return even.decode("utf-16le", errors="ignore")
        except Exception:
            pass

    # 解析 Chromium LocalStorage LevelDB 标准格式：<LEB128 varint(len)> + <0x01(Latin1)|0x00(UTF-16LE)> + <payload>
    val_len = 0
    shift = 0
    idx = 0
    varint_ok = False
    while idx < min(4, len(tail)):
        b = tail[idx]
        idx += 1
        val_len |= (b & 0x7F) << shift
        if b < 0x80:
            varint_ok = True
            break
        shift += 7

    if varint_ok and 1 <= val_len <= 65536 and idx < len(tail):
        tag = tail[idx]
        payload_len = val_len - 1
        payload = tail[idx + 1 : idx + 1 + payload_len]
        if tag == 0x01:
            return payload.decode("latin1", errors="ignore")
        if tag == 0x00 and (payload_len == 0 or (len(payload) >= 2 and payload[1] == 0)):
            even = payload[: len(payload) - (len(payload) % 2)]
            try:
                return even.decode("utf-16le", errors="ignore")
            except Exception:
                pass

    # 兜底检测 UTF-16LE 隔字节 NUL 视图
    for offset in range(min(6, len(tail) - 3)):
        if tail[offset] == 0 and tail[offset + 1] != 0 and tail[offset + 2] == 0:
            sub = tail[offset + 1 :]
            even = sub[: len(sub) - (len(sub) % 2)]
            try:
                decoded = even.decode("utf-16le", errors="ignore")
                if decoded:
                    return decoded
            except Exception:
                break
    return tail.decode("latin1", errors="ignore")


def _extract_leveldb_bool_value(text: str) -> bool | None:
    boundary = re.search(r"(_file://|_https?://|META:|VERSION)", text)
    head = text[: boundary.start()] if boundary else text
    m = re.match(r"^[\x00-\x20\x80-\xff:=\"'{} \t]{0,10}(true|false)(?![A-Za-z0-9_])", head, flags=re.IGNORECASE)
    if not m:
        return None
    return m.group(1).lower() == "true"


def _extract_leveldb_tun_settings_state(text: str) -> bool | None:
    """判定 tunSettings 记录的值状态：True=存在有效非空配置，False=空/已删/清空，None=无法判定。"""
    boundary = re.search(r"(_file://|_https?://|META:|VERSION)", text)
    head = text[: boundary.start()] if boundary else text
    # 去掉 LevelDB varint 长度、编码标记字节及常见分隔符
    stripped = re.sub(r"^[\x00-\x20\x80-\xff:= \t]{0,12}", "", head)
    if not stripped:
        return False
    low = stripped.lower()
    if low.startswith(("null", "undefined", "false", '""', "''")):
        return False
    if stripped.startswith("{"):
        end_idx = stripped.find("}")
        body = stripped[1:end_idx] if end_idx != -1 else stripped[1:]
        body = body.strip()
        if not body:
            return False
        # 有效 JSON 对象通常包含至少一个键值冒号或配置字段
        return ":" in body and len(body) >= 3
    # 兼容非 JSON 的 YAML/文本配置存储形式
    if re.search(r"\b(stack|dns-hijack|auto-route|enable|device-url)\b\s*:", stripped, flags=re.IGNORECASE):
        return True
    return None


def _scan_leveldb_bytes(raw: bytes) -> tuple[bool | None, bool | None]:
    """按字节偏移顺序扫描单个 LevelDB 文件中的 isTunEnabled 与 tunSettings 最新状态。"""
    is_tun_enabled: bool | None = None
    has_tun_settings: bool | None = None

    tun_events: list[tuple[int, bool]] = []
    for needle, is_u16 in ((b"isTunEnabled", False), ("isTunEnabled".encode("utf-16le"), True)):
        start = 0
        while True:
            pos = raw.find(needle, start)
            if pos == -1:
                break
            start = pos + len(needle)
            tail = raw[start : start + 48]
            val = _extract_leveldb_bool_value(_decode_leveldb_tail(tail, prefer_utf16=is_u16))
            if val is not None:
                tun_events.append((pos, val))
    tun_events.sort(key=lambda item: item[0])
    if tun_events:
        is_tun_enabled = tun_events[-1][1]

    settings_events: list[tuple[int, bool]] = []
    for needle, is_u16 in ((b"tunSettings", False), ("tunSettings".encode("utf-16le"), True)):
        start = 0
        while True:
            pos = raw.find(needle, start)
            if pos == -1:
                break
            start = pos + len(needle)
            tail = raw[start : start + 512]
            state = _extract_leveldb_tun_settings_state(_decode_leveldb_tail(tail, prefer_utf16=is_u16))
            if state is not None:
                settings_events.append((pos, state))
    settings_events.sort(key=lambda item: item[0])
    if settings_events:
        has_tun_settings = settings_events[-1][1]

    return is_tun_enabled, has_tun_settings


def detect_cfw_tun_override_risk(leveldb_dir: Path | None = None) -> dict[str, Any]:
    """只读扫描 Clash for Windows Local Storage LevelDB，识别重启覆写 running dns/tun 的冲突风险。

    严禁修改或锁定任何 LevelDB 文件；所有异常优雅降级，绝不输出任何隐私内容。
    """
    target_dir = leveldb_dir if leveldb_dir is not None else _cfw_leveldb_dir()
    if not target_dir.exists() or not target_dir.is_dir():
        return {
            "checked": False,
            "leveldb_exists": False,
            "files_scanned": 0,
            "unreadable_files": 0,
            "is_tun_enabled": None,
            "has_tun_settings": False,
            "risk": False,
            "level": "unknown",
            "summary": "未检测到 CFW Local Storage 目录",
        }

    try:
        candidates = sorted(
            [p for p in target_dir.iterdir() if p.is_file() and p.suffix.lower() in (".ldb", ".log")],
            key=_leveldb_sort_key,
        )
    except OSError:
        return {
            "checked": False,
            "leveldb_exists": True,
            "files_scanned": 0,
            "unreadable_files": 1,
            "is_tun_enabled": None,
            "has_tun_settings": False,
            "risk": False,
            "level": "unknown",
            "summary": "CFW LevelDB 目录暂不可读（已跳过）",
        }

    files_scanned = 0
    unreadable_files = 0
    latest_tun_enabled: bool | None = None
    latest_tun_settings: bool | None = None

    for path in candidates:
        try:
            raw = path.read_bytes()
        except OSError:
            unreadable_files += 1
            continue
        files_scanned += 1
        tun_val, settings_val = _scan_leveldb_bytes(raw)
        if tun_val is not None:
            latest_tun_enabled = tun_val
        if settings_val is not None:
            latest_tun_settings = settings_val

    has_tun_settings = bool(latest_tun_settings)
    if files_scanned == 0 and unreadable_files > 0:
        return {
            "checked": False,
            "leveldb_exists": True,
            "files_scanned": 0,
            "unreadable_files": unreadable_files,
            "is_tun_enabled": None,
            "has_tun_settings": False,
            "risk": False,
            "level": "unknown",
            "summary": "CFW LevelDB 文件暂不可读（已优雅降级）",
        }

    if latest_tun_enabled is True and not has_tun_settings:
        return {
            "checked": True,
            "leveldb_exists": True,
            "files_scanned": files_scanned,
            "unreadable_files": unreadable_files,
            "is_tun_enabled": True,
            "has_tun_settings": False,
            "risk": True,
            "level": "high",
            "summary": "高危：CFW 已开启 UI TUN Mode (isTunEnabled=true) 但未保存 tunSettings，重启/刷新 Profile/休眠恢复会覆写运行态 dns/tun",
        }
    if latest_tun_enabled is True and has_tun_settings:
        return {
            "checked": True,
            "leveldb_exists": True,
            "files_scanned": files_scanned,
            "unreadable_files": unreadable_files,
            "is_tun_enabled": True,
            "has_tun_settings": True,
            "risk": False,
            "level": "ok",
            "summary": "正常：CFW 已开启 UI TUN Mode 且已保存 tunSettings",
        }
    if latest_tun_enabled is False:
        return {
            "checked": True,
            "leveldb_exists": True,
            "files_scanned": files_scanned,
            "unreadable_files": unreadable_files,
            "is_tun_enabled": False,
            "has_tun_settings": has_tun_settings,
            "risk": False,
            "level": "ok",
            "summary": "正常：CFW UI TUN Mode 未开启（无前端覆写冲突）",
        }
    return {
        "checked": True,
        "leveldb_exists": True,
        "files_scanned": files_scanned,
        "unreadable_files": unreadable_files,
        "is_tun_enabled": None,
        "has_tun_settings": has_tun_settings,
        "risk": False,
        "level": "unknown",
        "summary": "未在 CFW LevelDB 中发现 isTunEnabled 记录",
    }


def is_pid_running(pid: int) -> bool:
    """跨平台校验指定 PID 进程是否存活（Windows 使用原生 OpenProcess + GetExitCodeProcess，零子进程开销）。"""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            kernel32.GetExitCodeProcess.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int

            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid))
            if not handle:
                return ctypes.get_last_error() == ERROR_ACCESS_DENIED
            try:
                exit_code = ctypes.c_uint32(0)
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return int(exit_code.value) == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def is_clash_process_running() -> bool:
    """极轻量检测 Clash Core 或 Clash for Windows 进程是否存活（Windows 使用 Toolhelp 快照，零子进程）。"""
    if os.name == "nt":
        TH32CS_SNAPPROCESS = 0x00000002
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        class _PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", ctypes.c_uint32),
                ("cntUsage", ctypes.c_uint32),
                ("th32ProcessID", ctypes.c_uint32),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", ctypes.c_uint32),
                ("cntThreads", ctypes.c_uint32),
                ("th32ParentProcessID", ctypes.c_uint32),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", ctypes.c_uint32),
                ("szExeFile", ctypes.c_wchar * 260),
            ]

        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
            kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
            kernel32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W)]
            kernel32.Process32FirstW.restype = ctypes.c_int
            kernel32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W)]
            kernel32.Process32NextW.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int

            snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
            if not snap or snap == INVALID_HANDLE_VALUE:
                return False
            try:
                entry = _PROCESSENTRY32W()
                entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
                ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
                while ok:
                    if entry.szExeFile.lower() in CLASH_PROCESS_NAMES:
                        return True
                    ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
                return False
            finally:
                kernel32.CloseHandle(snap)
        except Exception:
            return False
    return False


def is_tun_adapter_up() -> bool:
    """只读判断 Clash TUN 虚拟网卡/路由是否处于 Up 状态。"""
    # 1. 极速无子进程探测：UDP connect 仅查询内核路由表（不发包），TUN 激活时到 198.18.0.2 的源地址为 198.18.x.x。
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("198.18.0.2", 53))
            local_ip = sock.getsockname()[0]
            if local_ip.startswith("198.18."):
                return True
    except OSError:
        pass

    # 2. 兜底查询 Windows 网卡状态（仅在路由探测未命中时调用）。
    if os.name == "nt":
        ps = (
            "Get-NetAdapter -ErrorAction SilentlyContinue "
            "| Where-Object { $_.Status -eq 'Up' -and ($_.Name -match 'Clash|Meta|Mihomo|Wintun|TUN' -or $_.InterfaceDescription -match 'Wintun|Clash|TUN') } "
            "| Select-Object -First 1 -ExpandProperty Name"
        )
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=6,
                creationflags=_no_window_flags(),
            )
            if res.returncode == 0 and res.stdout.strip():
                return True
        except Exception:
            pass
    return False


def detect_runtime_dns_drift(
    clash_running: bool | None = None,
    tun_up: bool | None = None,
    tun_probe: tuple[bool, float, str] | None = None,
) -> dict[str, Any]:
    """检测运行态漂移：Clash 存活且 TUN 网卡 Up，但 198.18.0.2:53 无响应。"""
    running = is_clash_process_running() if clash_running is None else bool(clash_running)
    adapter_up = is_tun_adapter_up() if tun_up is None else bool(tun_up)
    if tun_probe is None:
        tun_ok, tun_ms, tun_info = probe_tun_dns(timeout=2.0)
    else:
        tun_ok, tun_ms, tun_info = tun_probe

    drifted = running and adapter_up and not tun_ok
    if drifted:
        summary = "检测到运行态漂移：Clash 进程存活且 TUN 网卡 Up，但 198.18.0.2:53 超时/无响应"
    elif not running:
        summary = "Clash 进程未运行"
    elif not adapter_up:
        summary = "Clash 存活但 TUN 网卡未就绪"
    else:
        summary = "运行态正常：Clash 存活、TUN 网卡 Up 且 198.18.0.2:53 响应正常"

    return {
        "clash_running": running,
        "tun_adapter_up": adapter_up,
        "tun_dns_ok": bool(tun_ok),
        "tun_dns_ms": float(tun_ms),
        "tun_dns_info": str(tun_info),
        "drifted": drifted,
        "summary": summary,
    }


def flush_windows_dns_cache(timeout: float = 15.0) -> tuple[bool, str]:
    """刷新 Windows 本地 DNS 缓存，清除运行态漂移期间可能残留的脏缓存。"""
    if os.name != "nt":
        return False, "non-windows"
    try:
        res = subprocess.run(
            ["ipconfig", "/flushdns"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_no_window_flags(),
        )
        return res.returncode == 0, f"rc={res.returncode}"
    except Exception as exc:
        return False, type(exc).__name__


def _read_pid_file_payload(pid_file: Path) -> int | None:
    if not pid_file.exists():
        return None
    try:
        raw = pid_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if not raw:
        return None
    if raw.isdigit():
        return int(raw)
    try:
        data = json.loads(raw)
        pid = data.get("pid")
        if isinstance(pid, int) and pid > 0:
            return pid
    except Exception:
        pass
    return None


def get_watch_daemon_status(pid_file: Path | None = None) -> dict[str, Any]:
    """读取常驻 --watch 守护状态（兼容 pythonw.exe 无控制台进程）。"""
    path = pid_file if pid_file is not None else watch_pid_file()
    if not path.exists():
        return {"running": False, "pid": None, "stale": False, "pid_file": str(path)}
    pid = _read_pid_file_payload(path)
    if pid is not None and is_pid_running(pid):
        return {"running": True, "pid": pid, "stale": False, "pid_file": str(path)}
    return {"running": False, "pid": pid, "stale": True, "pid_file": str(path)}


class WatchInstanceLock:
    """基于 PID 文件 + 独立排他锁文件的单实例防多开管理器，自动清理陈旧 PID。"""

    def __init__(self, pid_file: Path | None = None) -> None:
        self.pid_file = pid_file if pid_file is not None else watch_pid_file()
        self.lock_file = self.pid_file.with_suffix(".lock")
        self._lock_fh: Any = None
        self.acquired = False
        self.existing_pid: int | None = None

    def acquire(self) -> bool:
        self.pid_file.parent.mkdir(parents=True, exist_ok=True)
        existing = _read_pid_file_payload(self.pid_file)
        if existing is not None and existing != os.getpid() and is_pid_running(existing):
            self.existing_pid = existing
            return False

        # 获取内核级非阻塞排他锁（写在独立 .lock 文件，避免阻塞 --status 读取 .pid 文件）
        fh = None
        try:
            fh = open(self.lock_file, "a+b")
            fh.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            if fh is not None:
                try:
                    fh.close()
                except OSError:
                    pass
            self.existing_pid = _read_pid_file_payload(self.pid_file)
            return False

        # 获锁后二次检查，防止并发竞态；清理陈旧 PID 文件并写入当前进程 PID
        existing_after = _read_pid_file_payload(self.pid_file)
        if existing_after is not None and existing_after != os.getpid() and is_pid_running(existing_after):
            self.existing_pid = existing_after
            self._unlock_handle(fh)
            return False

        payload = {
            "pid": os.getpid(),
            "started_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "exe": Path(sys.executable).name,
        }
        tmp = self.pid_file.with_suffix(".pid.tmp")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.pid_file)
        except OSError:
            tmp.unlink(missing_ok=True)
            self._unlock_handle(fh)
            return False

        self._lock_fh = fh
        self.acquired = True
        return True

    def _unlock_handle(self, fh: Any) -> None:
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            fh.close()
        except OSError:
            pass

    def release(self) -> None:
        if self.acquired:
            try:
                if _read_pid_file_payload(self.pid_file) == os.getpid():
                    self.pid_file.unlink(missing_ok=True)
            except OSError:
                pass
        if self._lock_fh is not None:
            self._unlock_handle(self._lock_fh)
            self._lock_fh = None
        self.acquired = False

    def __enter__(self) -> WatchInstanceLock:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


def _log_watch(level: str, message: str, log_file: Path | None = None, echo: bool = False) -> None:
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [{level}] {message}\n"
    target = log_file if log_file is not None else _watch_log_file()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.stat().st_size >= WATCH_LOG_MAX_BYTES:
            rotated = target.with_name(target.name + ".1")
            try:
                target.replace(rotated)
            except OSError:
                pass
        with open(target, "a", encoding="utf-8", errors="replace") as fh:
            fh.write(line)
    except OSError:
        pass
    if echo:
        _safe_print(line.rstrip("\n"))


def probe_clash_controller(clash_dir: Path, timeout: float = 2.0) -> tuple[bool, str]:
    """检测 Clash 进程存活且本机 external-controller 可达；返回 (reachable, ctrl_addr)。"""
    if not is_clash_process_running():
        return False, ""
    ctrl, secret = read_controller_from_yaml(clash_dir / "config.yaml")
    if not ctrl or ctrl.rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
        return False, ""
    try:
        status, _ = api_call(ctrl, secret, "/version", timeout=timeout)
        return (200 <= status < 300), ctrl
    except Exception:
        return False, ctrl


def probe_tun_dns_twice(
    timeout: float = 2.0,
    retry_delay: float = 0.3,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[bool, bool, list[tuple[bool, float, str]]]:
    """连续 2 次探测 198.18.0.2:53。

    返回 (both_ok, both_failed, results)：
    - both_failed=True 表示连续 2 次均超时/失败，可触发自愈；
    - 单次瞬时抖动（1 败 1 胜）不会触发误重载。
    """
    first = probe_tun_dns(timeout=timeout)
    if not first[0] and retry_delay > 0:
        sleep_fn(retry_delay)
    second = probe_tun_dns(timeout=timeout)
    both_ok = bool(first[0] and second[0])
    both_failed = (not first[0]) and (not second[0])
    return both_ok, both_failed, [first, second]


def repair_clash_runtime_dns(clash_dir: Path, claude_policy: str | None = None) -> tuple[bool, str]:
    """在保护磁盘 Profile（含自定义 fake-ip-filter 与直连规则）的前提下执行热重载自愈并清理 Windows 脏 DNS 缓存。"""
    profile = find_active_profile(clash_dir)
    if profile is None or not profile.exists():
        return False, "未找到活跃 Clash Profile"

    if not ensure_proxy_dns_relay(timeout=10.0):
        return False, "本地代理 DNS 中继启动或探活失败，已取消 DNS 修改"

    exe = find_clash_executable()
    if exe is not None:
        try:
            ensure_dns_config(clash_dir, profile, exe, relay_addr=RELAY_ADDR)
        except Exception as exc:
            _log_watch("WARN", f"磁盘 Profile DNS 校验跳过，继续尝试运行态热重载: {type(exc).__name__}")

    reload_clash_smoothly(clash_dir, profile)
    ok, ms, info = probe_tun_dns(timeout=3.0)
    if not ok:
        cmd = [
            sys.executable,
            str(FIX),
            "--clash-dir",
            str(clash_dir),
            "--profile",
            str(profile),
            "--relay",
            RELAY_ADDR,
        ]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            creationflags=_no_window_flags(),
        )
        ok, ms, info = probe_tun_dns(timeout=3.0)
        if res.returncode != 0 or not ok:
            return False, f"兜底修复后 198.18.0.2:53 仍未恢复 ({info})"

    flushed, flush_info = flush_windows_dns_cache()
    return True, f"TUN DNS 已恢复 ({ms:.1f} ms), flushdns={'ok' if flushed else flush_info}"


class DnsGuardWatcher:
    """轻量常驻 Clash TUN DNS 运行态契约守护状态机。"""

    def __init__(
        self,
        clash_dir: Path | None = None,
        interval: float = DEFAULT_WATCH_INTERVAL,
        cooldown: float = DEFAULT_WATCH_COOLDOWN,
        claude_policy: str | None = None,
        retry_delay: float = 0.3,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
        log_file: Path | None = None,
        echo: bool = False,
    ) -> None:
        self.clash_dir = clash_dir if clash_dir is not None else (Path.home() / ".config" / "clash")
        self.interval = max(0.1, float(interval))
        self.cooldown = max(0.0, float(cooldown))
        self.claude_policy = claude_policy
        self.retry_delay = max(0.0, float(retry_delay))
        self.clock = clock
        self.sleep_fn = sleep_fn
        self.log_file = log_file
        self.echo = echo

        self.state = "init"
        self.last_controller = ""
        self.last_repair_at: float | None = None

    def _log(self, level: str, message: str) -> None:
        _log_watch(level, message, log_file=self.log_file, echo=self.echo)

    def step(self) -> dict[str, Any]:
        now = self.clock()
        reachable, ctrl = probe_clash_controller(self.clash_dir)
        if not reachable:
            if self.state != "idle":
                self.state = "idle"
                self._log("INFO", "Clash 未运行或控制接口不可达，进入空闲等待（idle）。")
            return {"action": "idle", "state": self.state, "controller": ctrl}

        came_online = self.state != "running"
        controller_changed = bool(self.last_controller and ctrl and ctrl != self.last_controller)
        self.state = "running"
        self.last_controller = ctrl

        trigger_event = came_online or controller_changed
        if controller_changed:
            self._log("INFO", f"检测到 Clash 控制接口变更（Core 已重启），开始校验中继与 TUN DNS。")
        elif came_online:
            self._log("INFO", "检测到 Clash 上线，开始校验中继与 TUN DNS。")

        relay_ok, _, _ = probe_dns_relay(RELAY_HOST, RELAY_PORT, timeout=3.0)
        if not relay_ok:
            self._log("WARN", f"本地代理 DoH 中继 {RELAY_ADDR} 未响应，尝试自动无窗口拉起。")
            relay_ok = ensure_proxy_dns_relay(timeout=10.0)
            if relay_ok:
                self._log("INFO", f"本地代理 DoH 中继 {RELAY_ADDR} 已拉起并探活成功。")
            else:
                self._log("WARN", f"本地代理 DoH 中继 {RELAY_ADDR} 拉起失败，本轮跳过 DNS 重载。")
                return {"action": "relay_failed", "state": self.state, "controller": ctrl}

        both_ok, both_failed, probes = probe_tun_dns_twice(
            timeout=2.0,
            retry_delay=self.retry_delay,
            sleep_fn=self.sleep_fn,
        )
        if not both_failed:
            if trigger_event and both_ok:
                self._log(
                    "INFO",
                    f"Clash 上线/重启后 198.18.0.2:53 连续 2 次探活正常 ({probes[0][1]:.1f}ms / {probes[1][1]:.1f}ms)，无需热重载。",
                )
            return {
                "action": "healthy",
                "state": self.state,
                "controller": ctrl,
                "both_ok": both_ok,
                "trigger_event": trigger_event,
            }

        if self.last_repair_at is not None and (now - self.last_repair_at) < self.cooldown:
            remaining = self.cooldown - (now - self.last_repair_at)
            return {
                "action": "cooldown",
                "state": self.state,
                "controller": ctrl,
                "remaining": remaining,
            }

        self.last_repair_at = now
        self._log("WARN", "198.18.0.2:53 连续 2 次探活失败，开始执行运行态热重载自愈。")
        repaired, detail = repair_clash_runtime_dns(self.clash_dir, claude_policy=self.claude_policy)
        if repaired:
            self._log("INFO", f"运行态自愈成功：{detail}")
            return {"action": "repaired", "state": self.state, "controller": ctrl, "detail": detail}
        self._log("ERROR", f"运行态自愈未完成：{detail}")
        return {"action": "repair_failed", "state": self.state, "controller": ctrl, "detail": detail}


def watch(
    interval: float = DEFAULT_WATCH_INTERVAL,
    cooldown: float = DEFAULT_WATCH_COOLDOWN,
    max_cycles: int = 0,
    claude_policy: str | None = None,
    clash_dir: Path | None = None,
    pid_file: Path | None = None,
    log_file: Path | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    retry_delay: float = 0.3,
) -> int:
    """运行轻量常驻 Clash TUN DNS 守护进程（带单实例防多开）。"""
    lock = WatchInstanceLock(pid_file=pid_file)
    if not lock.acquire():
        msg = f"已有常驻守护实例在运行 (PID={lock.existing_pid})，本次退出。"
        _log_watch("INFO", msg, log_file=log_file, echo=True)
        return 0

    watcher = DnsGuardWatcher(
        clash_dir=clash_dir,
        interval=interval,
        cooldown=cooldown,
        claude_policy=claude_policy,
        retry_delay=retry_delay,
        clock=clock,
        sleep_fn=sleep_fn,
        log_file=log_file,
        echo=sys.stdout is not None,
    )
    _log_watch(
        "INFO",
        f"常驻守护已启动 (PID={os.getpid()}, interval={watcher.interval}s, cooldown={watcher.cooldown}s)。",
        log_file=log_file,
        echo=sys.stdout is not None,
    )
    cycles = 0
    try:
        while True:
            try:
                watcher.step()
            except Exception as exc:
                _log_watch("ERROR", f"巡检周期异常（已隔离）: {type(exc).__name__}", log_file=log_file)
            cycles += 1
            if max_cycles > 0 and cycles >= max_cycles:
                break
            sleep_fn(watcher.interval)
    except KeyboardInterrupt:
        _log_watch("INFO", "收到中断信号，常驻守护正常退出。", log_file=log_file, echo=sys.stdout is not None)
    finally:
        lock.release()
    return 0


def guard(attempts: int = 12, interval: int = 10, claude_policy: str | None = None) -> int:
    clash_dir = Path.home() / ".config" / "clash"
    for attempt in range(attempts):
        exe = find_clash_executable()
        profile = find_active_profile(clash_dir)
        if exe and profile:
            try:
                rules_changed = ensure_rules(clash_dir, profile, exe, claude_policy=claude_policy)
                if rules_changed:
                    reload_clash_smoothly(clash_dir, profile)

                if not ensure_proxy_dns_relay():
                    raise RuntimeError("本地代理 DNS 中继启动或探活失败，未修改 DNS 上游")

                dns_changed = ensure_dns_config(clash_dir, profile, exe, relay_addr=RELAY_ADDR)
                # 若规则或 DNS 发生变更，或者首次检查需要保证运行态与磁盘一致，均平滑重载。
                if dns_changed or not rules_changed:
                    reload_clash_smoothly(clash_dir, profile)

                if not probe_tun_dns(timeout=3)[0]:
                    result = subprocess.run(
                        [sys.executable, str(FIX), "--relay", RELAY_ADDR],
                        timeout=120,
                        creationflags=_no_window_flags(),
                    )
                    if result.returncode != 0 or not probe_tun_dns(timeout=3)[0]:
                        raise RuntimeError("DNS 修复失败")

                flush_windows_dns_cache()
                verify_routes_and_close_old(clash_dir)
                _safe_print("[通过] 本地代理 DoH 中继、DNS 配置与测试域名代理路径均已验证。")
                return 0
            except Exception as exc:
                _safe_print("[错误] 启动守护未完成：", str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
                if attempt + 1 == attempts:
                    return 1
        if attempt + 1 < attempts:
            time.sleep(interval)
    _safe_print("[跳过] 等待 Clash 启动超时，未修改配置。")
    return 1


def _startup_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _startup_shortcuts() -> tuple[tuple[str, Path, str, str], ...]:
    pyw = _find_pythonw()
    return (
        ("Net Guard DNS Relay.lnk", Path(pyw), f'"{RELAY}"', "Net Guard Kit local proxy DoH DNS relay (127.0.0.1:1054)"),
        ("Net Guard Clash DNS.lnk", Path(pyw), f'"{SCRIPT}" --watch', "Net Guard Kit Clash DNS & TUN continuous runtime guard"),
    )


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def manage_startup_shortcuts(action: str) -> int:
    """管理当前用户 Startup 文件夹中的中继与登录守护无窗口快捷方式（无需管理员权限）。"""
    sdir = _startup_dir()
    if action == "install-startup":
        sdir.mkdir(parents=True, exist_ok=True)
        lines = ["$ws = New-Object -ComObject WScript.Shell"]
        for name, target, args_str, desc in _startup_shortcuts():
            lnk = sdir / name
            lines.extend([
                f"$s = $ws.CreateShortcut({_ps_quote(str(lnk))})",
                f"$s.TargetPath = {_ps_quote(str(target))}",
                f"$s.Arguments = {_ps_quote(args_str)}",
                f"$s.WorkingDirectory = {_ps_quote(str(SCRIPT.parent))}",
                f"$s.Description = {_ps_quote(desc)}",
                "$s.Save()",
            ])
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "; ".join(lines)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_no_window_flags(),
        )
        if res.returncode != 0:
            _safe_print("[错误] 创建启动文件夹快捷方式失败:", res.stderr.strip())
            return res.returncode
        _safe_print(f"[通过] 已在启动文件夹创建/更新中继与守护快捷方式: {sdir}")
        return 0
    if action == "uninstall-startup":
        removed = 0
        for name, _, _, _ in _startup_shortcuts():
            lnk = sdir / name
            if lnk.exists():
                lnk.unlink()
                removed += 1
        _safe_print(f"[完成] 已移除 {removed} 个启动文件夹快捷方式。")
        return 0
    return 1


def show_status() -> int:
    try:
        task_res = subprocess.run(
            task_command("status"),
            capture_output=True,
            creationflags=_no_window_flags(),
        )
        rc_task = int(task_res.returncode)
    except OSError:
        rc_task = 1
    _safe_print(f"[计划任务] {TASK}: {'已安装' if rc_task == 0 else '未安装'}")

    sdir = _startup_dir()
    _safe_print(f"[启动项] 目录: {sdir}")
    for name, _, _, _ in _startup_shortcuts():
        lnk = sdir / name
        _safe_print(f"  - {name}: {'存在' if lnk.exists() else '未安装'}")

    watch_st = get_watch_daemon_status()
    if watch_st["running"]:
        _safe_print(f"[守护] 常驻 --watch 守护: 运行中 (PID={watch_st['pid']})")
    elif watch_st["stale"]:
        _safe_print(f"[守护] 常驻 --watch 守护: 未运行 (检测到陈旧 PID={watch_st['pid']})")
    else:
        _safe_print("[守护] 常驻 --watch 守护: 未运行")

    cfw_risk = detect_cfw_tun_override_risk()
    _safe_print(
        f"[CFW覆写风险] level={cfw_risk['level']} | isTunEnabled={cfw_risk['is_tun_enabled']} "
        f"| tunSettings={'已保存' if cfw_risk['has_tun_settings'] else '缺失'} | {cfw_risk['summary']}"
    )

    ok, ms, info = probe_dns_relay(RELAY_HOST, RELAY_PORT, timeout=3.0)
    _safe_print(f"[中继] {RELAY_ADDR} 探活: {'正常' if ok else '未响应'} ({ms:.1f} ms, {info})")

    tun_probe = probe_tun_dns(timeout=2.0)
    tun_ok, tun_ms, tun_info = tun_probe
    _safe_print(f"[TUN] 198.18.0.2:53 探活: {'正常' if tun_ok else '未响应'} ({tun_ms:.1f} ms, {tun_info})")

    drift = detect_runtime_dns_drift(tun_probe=tun_probe)
    _safe_print(
        f"[运行态漂移] drifted={drift['drifted']} | clash={'存活' if drift['clash_running'] else '未运行'} "
        f"| tun_adapter={'Up' if drift['tun_adapter_up'] else 'Down'} | {drift['summary']}"
    )

    rb = get_route_bypass_summary()
    if rb["configured"]:
        apps_txt = ", ".join(rb["enabled_apps"])
        _safe_print(f"[路由旁路] 已启用模板: {apps_txt} (受管 CIDR: {rb['managed_cidr_count']} 条)")
    else:
        _safe_print("[路由旁路] 未配置")
    return 0 if (ok and tun_ok) else (rc_task if rc_task != 0 else 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clash 登录后 TUN DNS、代理 DoH 中继与 Google 规则守护")
    group = parser.add_mutually_exclusive_group(required=True)
    for option in ("install", "uninstall", "install-startup", "uninstall-startup", "status", "run", "watch"):
        group.add_argument("--" + option, action="store_true")
    parser.add_argument("--claude-policy", default=None, help="可选：指定 Claude/Anthropic 专属规则绑定的策略组")
    parser.add_argument("--interval", type=float, default=DEFAULT_WATCH_INTERVAL, help="--watch 巡检间隔（秒，默认 5）")
    parser.add_argument("--cooldown", type=float, default=DEFAULT_WATCH_COOLDOWN, help="--watch 修复防抖冷却（秒，默认 20）")
    parser.add_argument("--max-cycles", type=int, default=0, help="--watch 最大巡检轮数（0 表示无限循环，仅用于测试/受控运行）")
    args = parser.parse_args(argv)
    if args.run:
        return guard(claude_policy=args.claude_policy)
    if args.watch:
        return watch(
            interval=args.interval,
            cooldown=args.cooldown,
            max_cycles=args.max_cycles,
            claude_policy=args.claude_policy,
        )
    if args.install_startup:
        return manage_startup_shortcuts("install-startup")
    if args.uninstall_startup:
        return manage_startup_shortcuts("uninstall-startup")
    if args.status:
        return show_status()
    action = "install" if args.install else "uninstall"
    return subprocess.run(task_command(action)).returncode


if __name__ == "__main__":
    raise SystemExit(main())
