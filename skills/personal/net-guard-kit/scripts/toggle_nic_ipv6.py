"""Windows 物理网卡 IPv6 一键查询 / 关闭 / 恢复脚本（纯 Python 标准库）。

用途：
- 解决开启 Clash TUN 后，Windows 物理网卡（以太网/WLAN）仍走公网 IPv6 直连，导致暴露真实国内 IP 的问题。
- 默认自动识别物理网卡并跳过虚拟网卡（Clash / VMware / WSL / Hyper-V / Bluetooth）。
- 若当前不是管理员权限，自动通过 Windows 标准 UAC 请求提权执行，不绕过系统权限控制。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

VIRTUAL_KEYWORDS = ("clash", "mihomo", "wintun", "tun", "vmware", "vethernet", "hyper-v", "virtual", "bluetooth", "蓝牙", "loopback")


def run_ps(script: str, timeout: int = 15) -> tuple[int, str, str]:
    proc = subprocess.run(
        [shutil.which("pwsh") or shutil.which("powershell") or "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def is_admin() -> bool:
    ps = "([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)"
    _, out, _ = run_ps(ps)
    return out.strip().lower() == "true"


def get_ipv6_bindings() -> list[dict[str, Any]]:
    ps = (
        "$nics = Get-NetAdapter | Select-Object Name,InterfaceDescription,Status; "
        "$v6 = Get-NetAdapterBinding -ComponentID ms_tcpip6 | Select-Object Name,Enabled; "
        "$map = @{}; foreach ($n in $nics) { $map[$n.Name] = $n }; "
        "$res = foreach ($b in $v6) { "
        "$info = $map[$b.Name]; "
        "[PSCustomObject]@{ Name=$b.Name; Enabled=[bool]$b.Enabled; Status=$info.Status; Description=$info.InterfaceDescription } }; "
        "$res | ConvertTo-Json -Compress"
    )
    _, out, _ = run_ps(ps)
    if not out:
        return []
    data = json.loads(out)
    return data if isinstance(data, list) else [data]


def is_physical_adapter(row: dict[str, Any]) -> bool:
    text = f"{row.get('Name', '')} {row.get('Description', '')}".lower()
    return not any(k in text for k in VIRTUAL_KEYWORDS)


def print_status(rows: list[dict[str, Any]]) -> None:
    print("当前网卡 IPv6 (ms_tcpip6) 绑定状态:")
    for r in rows:
        kind = "物理" if is_physical_adapter(r) else "虚拟/其他"
        state = "已开启" if r.get("Enabled") else "已关闭"
        print(f"  [{kind:<5}] {r.get('Name', ''):<28} | IPv6={state:<4} | 状态={r.get('Status', '')}")


def apply_ipv6_change(target_names: list[str], enable: bool) -> int:
    action = "Enable-NetAdapterBinding" if enable else "Disable-NetAdapterBinding"
    # 安全转义网卡名称
    quoted = ",".join("'" + n.replace("'", "''") + "'" for n in target_names)
    cmd = f"{action} -Name {quoted} -ComponentID ms_tcpip6 -ErrorAction SilentlyContinue; ipconfig /flushdns"

    if is_admin():
        rc, out, err = run_ps(cmd, timeout=30)
        if out:
            print(out)
        if err:
            print(err, file=sys.stderr)
        return rc

    print("当前非管理员权限，即将弹出 Windows UAC 授权窗口，请点击「是」确认...")
    escaped_cmd = cmd.replace('"', '`"')
    elevate_ps = (
        f'$p = Start-Process -FilePath (Get-Process -Id $PID).Path -ArgumentList "-NoProfile","-ExecutionPolicy","Bypass","-Command","{escaped_cmd}" '
        "-Verb RunAs -PassThru -Wait; Write-Output $p.ExitCode"
    )
    rc, out, err = run_ps(elevate_ps, timeout=120)
    if rc != 0:
        print(f"[错误] UAC 授权取消或执行失败: {err or out}", file=sys.stderr)
        return 1
    try:
        return int(out.splitlines()[-1].strip())
    except Exception:
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="查询、关闭或恢复 Windows 物理网卡的 IPv6 绑定（堵住 IPv6 直连泄露）")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--status", action="store_true", help="仅查看当前各网卡 IPv6 绑定状态（默认）")
    group.add_argument("--disable", action="store_true", help="关闭物理网卡 IPv6 并刷新系统 DNS 缓存")
    group.add_argument("--enable", action="store_true", help="一键恢复物理网卡 IPv6 绑定")
    parser.add_argument("--adapters", type=str, default=None, help="手动指定网卡名，逗号分隔（如: 以太网,WLAN）")
    args = parser.parse_args(argv)

    rows = get_ipv6_bindings()
    if not args.disable and not args.enable:
        print_status(rows)
        return 0

    if args.adapters:
        targets = [x.strip() for x in args.adapters.split(",") if x.strip()]
    else:
        targets = [str(r["Name"]) for r in rows if is_physical_adapter(r)]

    if not targets:
        print("[提示] 未找到可操作的物理网卡，请用 --status 查看后通过 --adapters 手动指定。")
        return 1

    action_zh = "开启" if args.enable else "关闭"
    print(f"准备{action_zh}以下网卡的 IPv6: {targets}")
    rc = apply_ipv6_change(targets, enable=bool(args.enable))
    if rc != 0:
        print(f"[错误] 执行返回异常退出码: {rc}")
        return rc

    print("\n执行完成，复核最新状态:")
    print_status(get_ipv6_bindings())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
