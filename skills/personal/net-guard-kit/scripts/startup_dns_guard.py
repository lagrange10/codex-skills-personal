"""登录后检查 Clash TUN DNS、Google/DoH 分流规则与本地代理 DoH 中继。"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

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
                    result = subprocess.run([sys.executable, str(FIX), "--relay", RELAY_ADDR], timeout=120)
                    if result.returncode != 0 or not probe_tun_dns(timeout=3)[0]:
                        raise RuntimeError("DNS 修复失败")

                verify_routes_and_close_old(clash_dir)
                print("[通过] 本地代理 DoH 中继、DNS 配置与测试域名代理路径均已验证。")
                return 0
            except Exception as exc:
                print("[错误] 启动守护未完成：", str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
                if attempt + 1 == attempts:
                    return 1
        if attempt + 1 < attempts:
            time.sleep(interval)
    print("[跳过] 等待 Clash 启动超时，未修改配置。")
    return 1


def _startup_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _startup_shortcuts() -> tuple[tuple[str, Path, str, str], ...]:
    pyw = _find_pythonw()
    return (
        ("Net Guard DNS Relay.lnk", Path(pyw), f'"{RELAY}"', "Net Guard Kit local proxy DoH DNS relay (127.0.0.1:1054)"),
        ("Net Guard Clash DNS.lnk", Path(pyw), f'"{SCRIPT}" --run', "Net Guard Kit Clash DNS & Google rules startup guard"),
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
        res = subprocess.run(["powershell", "-NoProfile", "-Command", "; ".join(lines)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0:
            print("[错误] 创建启动文件夹快捷方式失败:", res.stderr.strip())
            return res.returncode
        print(f"[通过] 已在启动文件夹创建/更新中继与守护快捷方式: {sdir}")
        return 0
    if action == "uninstall-startup":
        removed = 0
        for name, _, _, _ in _startup_shortcuts():
            lnk = sdir / name
            if lnk.exists():
                lnk.unlink()
                removed += 1
        print(f"[完成] 已移除 {removed} 个启动文件夹快捷方式。")
        return 0
    return 1


def show_status() -> int:
    rc_task = subprocess.run(task_command("status")).returncode
    sdir = _startup_dir()
    print(f"[启动项] 目录: {sdir}")
    for name, _, _, _ in _startup_shortcuts():
        lnk = sdir / name
        print(f"  - {name}: {'存在' if lnk.exists() else '未安装'}")
    ok, ms, info = probe_dns_relay(RELAY_HOST, RELAY_PORT, timeout=3.0)
    print(f"[中继] {RELAY_ADDR} 探活: {'正常' if ok else '未响应'} ({ms:.1f} ms, {info})")
    tun_ok, tun_ms, tun_info = probe_tun_dns(timeout=2.0)
    print(f"[TUN] 198.18.0.2:53 探活: {'正常' if tun_ok else '未响应'} ({tun_ms:.1f} ms, {tun_info})")
    return 0 if (ok and tun_ok) else (rc_task if rc_task != 0 else 1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Clash 登录后 TUN DNS、代理 DoH 中继与 Google 规则守护")
    group = parser.add_mutually_exclusive_group(required=True)
    for option in ("install", "uninstall", "install-startup", "uninstall-startup", "status", "run"):
        group.add_argument("--" + option, action="store_true")
    parser.add_argument("--claude-policy", default=None, help="可选：指定 Claude/Anthropic 专属规则绑定的策略组")
    args = parser.parse_args()
    if args.run:
        return guard(claude_policy=args.claude_policy)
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
