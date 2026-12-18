"""登录后检查 Clash TUN DNS；仅在故障时调用带备份的修复脚本。"""
from __future__ import annotations
import argparse
import datetime
import json
import shutil
import socket
import urllib.parse
import subprocess
import sys
import time
from pathlib import Path
from fix_clash_dns_tun import (find_active_profile, find_clash_executable, probe_tun_dns,
    reload_clash_smoothly, read_controller_from_yaml, api_call)

TASK = "NetGuardKit-Clash-DNS"
SCRIPT = Path(__file__).resolve()
FIX = SCRIPT.with_name("fix_clash_dns_tun.py")


def task_command(action: str) -> list[str]:
    if action == "install":
        # 计划任务使用绝对路径，Python 或工具包移动后需重新安装。
        command = subprocess.list2cmdline([sys.executable, str(SCRIPT), "--run"])
        return ["schtasks", "/Create", "/TN", TASK, "/SC", "ONLOGON", "/DELAY", "0001:00", "/TR", command]
    if action == "uninstall":
        return ["schtasks", "/Delete", "/TN", TASK, "/F"]
    return ["schtasks", "/Query", "/TN", TASK, "/V", "/FO", "LIST"]


DOMAINS = ("google-analytics.com", "gstatic.com", "doubleclick.net")
POLICY = "🚀 节点选择"


def ensure_rules(clash_dir: Path, profile: Path, exe: Path) -> None:
    text = profile.read_text(encoding="utf-8")
    marker = "rules:\n"
    if text.count(marker) != 1 or f"MATCH,{POLICY}" not in text:
        raise RuntimeError("无法确认规则段或代理策略组，未修改")
    rules = "".join(f"  - 'DOMAIN-SUFFIX,{domain},{POLICY}'\n" for domain in DOMAINS)
    if text.split(marker, 1)[1].startswith(rules):
        return
    candidate = profile.with_name(profile.name + ".guard-candidate")
    try:
        candidate.write_text(text.replace(marker, marker + rules, 1), encoding="utf-8")
        result = subprocess.run([str(exe), "-d", str(clash_dir), "-t", "-f", str(candidate)],
                                capture_output=True, timeout=30)
        if result.returncode:
            raise RuntimeError("配置语法校验失败，未修改")
        backup = profile.with_name(profile.name + ".before-guard-" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + ".bak")
        shutil.copy2(profile, backup)
        candidate.replace(profile)
    finally:
        candidate.unlink(missing_ok=True)


def verify_routes_and_close_old(clash_dir: Path) -> None:
    ctrl, secret = read_controller_from_yaml(clash_dir / "config.yaml")
    if not ctrl or ctrl.rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
        raise RuntimeError("未找到本机控制接口")
    for domain in DOMAINS:
        host = "www." + domain
        with socket.create_connection(("127.0.0.1", 7890), timeout=8) as sock:
            port = str(sock.getsockname()[1])
            sock.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode())
            sock.settimeout(8)
            if b" 200 " not in sock.recv(1024).split(b"\r\n", 1)[0]:
                raise RuntimeError(f"{host} 代理测试连接失败")
            time.sleep(0.5)
            _, raw = api_call(ctrl, secret, "/connections")
            connections = json.loads(raw).get("connections", [])
            match = [c for c in connections if str(c.get("metadata", {}).get("sourcePort")) == port
                     and c.get("metadata", {}).get("host") == host]
            if not match or any("DIRECT" in c.get("chains", []) or "REJECT" in c.get("chains", []) for c in match):
                raise RuntimeError(f"{host} 新连接未确认经过代理")
    _, raw = api_call(ctrl, secret, "/connections")
    for conn in json.loads(raw).get("connections", []):
        host = conn.get("metadata", {}).get("host", "").lower()
        if any(host == d or host.endswith("." + d) for d in DOMAINS) and "DIRECT" in conn.get("chains", []):
            api_call(ctrl, secret, "/connections/" + urllib.parse.quote(conn["id"], safe=""), method="DELETE")


def guard(attempts: int = 12, interval: int = 10) -> int:
    clash_dir = Path.home() / ".config" / "clash"
    for attempt in range(attempts):
        exe = find_clash_executable()
        profile = find_active_profile(clash_dir)
        if exe and profile:
            try:
                ensure_rules(clash_dir, profile, exe)
                # 重载以保证磁盘规则进入运行态，即使 DNS 当前已经正常。
                reload_clash_smoothly(clash_dir, profile)
                if not probe_tun_dns(timeout=3)[0]:
                    result = subprocess.run([sys.executable, str(FIX)], timeout=120)
                    if result.returncode != 0 or not probe_tun_dns(timeout=3)[0]:
                        raise RuntimeError("DNS 修复失败")
                verify_routes_and_close_old(clash_dir)
                print("[通过] DNS 和三个域名的新连接均已验证。")
                return 0
            except Exception as exc:
                print("[错误] 启动守护未完成：", str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
                if attempt + 1 == attempts:
                    return 1
        if attempt + 1 < attempts:
            time.sleep(interval)
    print("[跳过] 等待 Clash 启动超时，未修改配置。")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Clash 登录后 TUN DNS 检测与修复")
    group = parser.add_mutually_exclusive_group(required=True)
    for option in ("install", "uninstall", "status", "run"):
        group.add_argument("--" + option, action="store_true")
    args = parser.parse_args()
    if args.run:
        return guard()
    action = "install" if args.install else "uninstall" if args.uninstall else "status"
    return subprocess.run(task_command(action)).returncode


if __name__ == "__main__":
    raise SystemExit(main())
