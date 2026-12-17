"""登录后检查 Clash TUN DNS；仅在故障时调用带备份的修复脚本。"""
from __future__ import annotations
import argparse
import subprocess
import sys
import time
from pathlib import Path
from fix_clash_dns_tun import find_active_profile, find_clash_executable, probe_tun_dns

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


def guard(attempts: int = 12, interval: int = 10) -> int:
    clash_dir = Path.home() / ".config" / "clash"
    for attempt in range(attempts):
        if find_clash_executable() and find_active_profile(clash_dir):
            ok, _, _ = probe_tun_dns(timeout=2)
            if ok:
                print("[通过] TUN DNS 正常，无需修复。")
                return 0
            # 等待启动过程稳定，避免首次启动短暂超时触发修复。
            time.sleep(interval)
            if probe_tun_dns(timeout=2)[0]:
                print("[通过] TUN DNS 已恢复，无需修复。")
                return 0
            print("[修复] Clash 已运行但 TUN DNS 连续超时，调用现有修复脚本。", flush=True)
            result = subprocess.run([sys.executable, str(FIX)], timeout=120)
            if result.returncode != 0 or not probe_tun_dns(timeout=3)[0]:
                print("[错误] 修复或 DNS 复测失败。")
                return 1
            print("[通过] 修复后 TUN DNS 已响应。")
            return 0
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
