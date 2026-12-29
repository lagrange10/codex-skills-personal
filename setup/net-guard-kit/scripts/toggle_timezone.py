"""电脑版（Windows）时区查询 / 切换 / 一键恢复脚本，并附手机版（iOS / Android）操作指南。

设计原则：
1. 仅使用 Python 3.10+ 标准库，跨电脑即用。
2. 只修改系统时区（不改 UTC 系统时钟，不影响 TOTP 动态验证码）。
3. 电脑版（Windows）：首次切换前自动将原始 Windows 时区持久化备份至 %LOCALAPPDATA%\\net-guard-kit\\timezone_backup.json；
   后续连续切换不会覆盖原始备份，支持随时 --restore 一键恢复；优先直调 tzutil /s，权限不足走标准 UAC。
4. 手机版（Android ADB）：传入 --adb 自动检测唯一在线设备（支持 --serial），首次切换备份 auto_time_zone 与 persist.sys.timezone
   至 %LOCALAPPDATA%\\net-guard-kit\\android_timezone_backup.json（按脱敏设备键隔离），写后强制回读校验，支持 --restore 一键恢复。
5. 手机版（手动指南）：通过 --mobile 输出 iOS / Android 手动与 ADB 恢复/切换步骤。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 常见国家码 / IANA -> Windows 时区 ID 映射表
TIMEZONE_PRESETS: dict[str, tuple[str, str]] = {
    "CN": ("China Standard Time", "Asia/Shanghai"),
    "HK": ("China Standard Time", "Asia/Hong_Kong"),
    "MO": ("China Standard Time", "Asia/Macau"),
    "TW": ("Taipei Standard Time", "Asia/Taipei"),
    "SG": ("Singapore Standard Time", "Asia/Singapore"),
    "JP": ("Tokyo Standard Time", "Asia/Tokyo"),
    "KR": ("Korea Standard Time", "Asia/Seoul"),
    "US": ("Pacific Standard Time", "America/Los_Angeles"),
    "US-WEST": ("Pacific Standard Time", "America/Los_Angeles"),
    "US-EAST": ("Eastern Standard Time", "America/New_York"),
    "US-CENTRAL": ("Central Standard Time", "America/Chicago"),
    "CA": ("Eastern Standard Time", "America/Toronto"),
    "GB": ("GMT Standard Time", "Europe/London"),
    "UK": ("GMT Standard Time", "Europe/London"),
    "DE": ("W. Europe Standard Time", "Europe/Berlin"),
    "FR": ("Romance Standard Time", "Europe/Paris"),
    "NL": ("W. Europe Standard Time", "Europe/Amsterdam"),
    "FI": ("FLE Standard Time", "Europe/Helsinki"),
    "UA": ("FLE Standard Time", "Europe/Kyiv"),
    "AU": ("AUS Eastern Standard Time", "Australia/Sydney"),
    "NZ": ("New Zealand Standard Time", "Pacific/Auckland"),
}

IANA_TO_WINDOWS: dict[str, str] = {iana.lower(): win_id for win_id, iana in TIMEZONE_PRESETS.values()}
IANA_TO_WINDOWS.update({
    "asia/chongqing": "China Standard Time",
    "asia/harbin": "China Standard Time",
    "america/san_francisco": "Pacific Standard Time",
    "america/seattle": "Pacific Standard Time",
    "america/new_york": "Eastern Standard Time",
    "europe/zurich": "W. Europe Standard Time",
    "europe/stockholm": "W. Europe Standard Time",
    "australia/melbourne": "AUS Eastern Standard Time",
})

WINDOWS_TO_IANA: dict[str, str] = {}
for _win, _iana in TIMEZONE_PRESETS.values():
    WINDOWS_TO_IANA.setdefault(_win, _iana)


def default_backup_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "net-guard-kit" / "timezone_backup.json"


def default_android_backup_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "net-guard-kit" / "android_timezone_backup.json"


def resolve_android_iana_timezone(raw: str) -> str:
    """将国家码（如 JP/SG/US）或 IANA 时区 ID 解析为 Android Olson 时区 ID。"""
    token = (raw or "").strip()
    if not token:
        raise ValueError("目标时区不能为空")
    upper = token.upper()
    if upper in TIMEZONE_PRESETS:
        return TIMEZONE_PRESETS[upper][1]
    lower = token.lower()
    for _, iana in TIMEZONE_PRESETS.values():
        if iana.lower() == lower:
            return iana
    if "/" in token and re.fullmatch(r"[A-Za-z0-9_+\-/]+", token):
        return token
    raise ValueError(f"无法识别的 Android IANA 时区: {token}（示例：JP / SG / US / Asia/Tokyo）")


def save_android_backup(
    backup_path: Path,
    device_key: str,
    label: str,
    original_auto_tz: str,
    original_tz_id: str,
    target_tz_id: str,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """按脱敏设备键保存 Android 原始时区状态；连续切换保留最早原始备份。"""
    root = load_backup(backup_path) or {}
    devices: dict[str, Any] = dict(root.get("devices") or {})
    existing = devices.get(device_key)
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    if isinstance(existing, dict) and existing.get("original_tz_id") and not overwrite:
        entry = dict(existing)
        entry["last_target_tz_id"] = target_tz_id
        entry["updated_at"] = now_iso
    else:
        entry = {
            "label": label,
            "original_auto_tz": original_auto_tz,
            "original_tz_id": original_tz_id,
            "created_at": now_iso,
            "last_target_tz_id": target_tz_id,
            "updated_at": now_iso,
        }
    devices[device_key] = entry
    payload = {"updated_at": now_iso, "devices": devices}
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return entry


def mark_android_backup_restored(backup_path: Path, device_key: str) -> None:
    root = load_backup(backup_path)
    if not root or not isinstance(root.get("devices"), dict):
        return
    entry = root["devices"].get(device_key)
    if not isinstance(entry, dict):
        return
    entry["restored_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    root["updated_at"] = entry["restored_at"]
    backup_path.write_text(json.dumps(root, ensure_ascii=False, indent=2), encoding="utf-8")


def _print_android_status(state: dict[str, str], backup_path: Path) -> None:
    print("[手机版 - Android ADB] 当前时区状态:")
    print(f"  设备信息       : {state['label']} (Android {state['android_version']}) | 标识={state['masked_serial']} (key={state['backup_key']})")
    print(f"  自动设置时区   : {state['auto_time_zone']} (1=自动, 0=手动)")
    print(f"  当前 IANA 时区 : {state['timezone'] or '未知'}")
    root = load_backup(backup_path) or {}
    entry = (root.get("devices") or {}).get(state["backup_key"])
    if isinstance(entry, dict) and entry.get("original_tz_id"):
        restored_note = f", 已于 {entry['restored_at']} 恢复" if entry.get("restored_at") else ""
        print(
            f"  原始备份       : auto={entry.get('original_auto_tz')}, tz={entry.get('original_tz_id')} "
            f"| 文件={backup_path}{restored_note}"
        )
    else:
        print(f"  原始备份       : 暂无（首次 --adb --set 时会自动保存至 {backup_path}）")


def handle_android_adb(args: argparse.Namespace) -> int:
    import android_adb_check

    serial, _, err = android_adb_check.resolve_adb_serial(args.serial)
    if err or not serial:
        print(f"[错误] {err}", file=sys.stderr)
        return 1

    backup_path = args.backup_file or default_android_backup_path()
    state = android_adb_check.get_android_timezone_state(serial)

    if not args.target_tz and not args.restore:
        _print_android_status(state, backup_path)
        return 0

    if args.restore:
        root = load_backup(backup_path) or {}
        entry = (root.get("devices") or {}).get(state["backup_key"])
        if not isinstance(entry, dict) or not entry.get("original_tz_id"):
            print(f"[错误] 未找到该设备的 Android 时区备份记录: {backup_path}（可手动执行 --adb --set CN 或开启手机自动设置时区）。")
            return 1
        orig_auto = str(entry.get("original_auto_tz") or "1")
        orig_tz = str(entry.get("original_tz_id") or "")
        if args.dry_run:
            print(
                f"[预览] 将恢复手机 {state['label']} ({state['masked_serial']}): "
                f"auto={state['auto_time_zone']} -> {orig_auto}, tz={state['timezone']} -> {orig_tz}"
            )
            return 0
        if orig_auto == "1":
            rc1, out1, err1 = android_adb_check.adb_run(serial, "shell", "settings", "put", "global", "auto_time_zone", "1", timeout=8)
            if rc1 != 0:
                print(f"[错误] 恢复 auto_time_zone=1 失败 (rc={rc1}): {err1 or out1}", file=sys.stderr)
                return 1
            after = android_adb_check.get_android_timezone_state(serial)
            if after["auto_time_zone"] != "1":
                print(f"[警告] 命令已执行但回读 auto_time_zone={after['auto_time_zone']}，该机型 ROM 可能限制了非 root ADB 写入。", file=sys.stderr)
                return 2
            mark_android_backup_restored(backup_path, state["backup_key"])
            print("已恢复手机「自动设置时区」，复核最新状态:")
            _print_android_status(after, backup_path)
            if after["timezone"] != orig_tz:
                print(f"提示：当前时区仍为 {after['timezone']}，如未自动刷新至 {orig_tz}，可等待基站/网络校时或在系统设置确认。")
            return 0

        rc1, out1, err1 = android_adb_check.adb_run(serial, "shell", "settings", "put", "global", "auto_time_zone", "0", timeout=8)
        rc2, out2, err2 = android_adb_check.adb_run(serial, "shell", "cmd", "alarm", "set-timezone", orig_tz, timeout=8)
        if rc1 != 0 or rc2 != 0:
            print(f"[错误] 恢复手动时区失败: {err1 or out1} | {err2 or out2}", file=sys.stderr)
            return 1
        after = android_adb_check.get_android_timezone_state(serial)
        if after["timezone"] != orig_tz:
            print(f"[警告] 回读时区仍为 {after['timezone']}（预期 {orig_tz}），该机型 ROM 可能限制了非 root ADB 修改。", file=sys.stderr)
            return 2
        mark_android_backup_restored(backup_path, state["backup_key"])
        print("恢复完成，复核最新状态:")
        _print_android_status(after, backup_path)
        return 0

    # --adb --set 模式
    target_iana = resolve_android_iana_timezone(args.target_tz)
    if args.dry_run:
        root = load_backup(backup_path) or {}
        entry = (root.get("devices") or {}).get(state["backup_key"])
        keep_orig = entry["original_tz_id"] if (isinstance(entry, dict) and entry.get("original_tz_id") and not args.overwrite_backup) else state["timezone"]
        print(f"[预览] 将切换手机 {state['label']} ({state['masked_serial']}) 时区: {state['timezone']} (auto={state['auto_time_zone']}) -> {target_iana} (auto=0)")
        print(f"[预览] 备份文件: {backup_path}（保留原始时区={keep_orig}）")
        print("[预览] 提示：若需恢复，执行 `python scripts\\toggle_timezone.py --adb --restore`。")
        return 0

    if state["auto_time_zone"] == "0" and state["timezone"] == target_iana:
        print(f"[跳过] 手机当前已手动处于目标时区: {target_iana}")
        return 0

    entry = save_android_backup(
        backup_path,
        state["backup_key"],
        state["label"],
        state["auto_time_zone"] or "1",
        state["timezone"],
        target_iana,
        overwrite=args.overwrite_backup,
    )
    print(f"[备份] 手机原始时区已记录: auto={entry['original_auto_tz']}, tz={entry['original_tz_id']} -> {backup_path}")
    print(f"准备切换手机时区: {state['timezone']} -> {target_iana}")
    rc1, out1, err1 = android_adb_check.adb_run(serial, "shell", "settings", "put", "global", "auto_time_zone", "0", timeout=8)
    rc2, out2, err2 = android_adb_check.adb_run(serial, "shell", "cmd", "alarm", "set-timezone", target_iana, timeout=8)
    if rc1 != 0 or rc2 != 0:
        print(f"[错误] ADB 修改时区失败 (rc={rc1}/{rc2}): {err1 or out1} | {err2 or out2}", file=sys.stderr)
        print("提示：部分厂商 ROM 限制非 root shell 修改时区，请在手机「设置 → 系统 → 日期和时间」手动切换。", file=sys.stderr)
        return 1
    after = android_adb_check.get_android_timezone_state(serial)
    if after["timezone"] != target_iana or after["auto_time_zone"] != "0":
        print(
            f"[警告] 命令返回 0 但回读未生效（auto={after['auto_time_zone']}, tz={after['timezone']}, 预期 0 / {target_iana}）。"
            "该机型可能限制了非 root ADB 修改时区，请在手机系统设置中手动调整。",
            file=sys.stderr,
        )
        return 2
    print("切换完成，复核最新状态:")
    _print_android_status(after, backup_path)
    print("提示：请刷新或重开手机浏览器标签页使 JS 时区更新；恢复请运行: python scripts\\toggle_timezone.py --adb --restore")
    return 0


def run_ps(script: str, timeout: int = 15) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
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


def get_current_timezone() -> dict[str, Any]:
    ps = (
        "$tz = Get-TimeZone; "
        "[PSCustomObject]@{ Id=$tz.Id; DisplayName=$tz.DisplayName; "
        "UtcOffset=[double]$tz.BaseUtcOffset.TotalHours; "
        "SupportsDst=[bool]$tz.SupportsDaylightSavingTime; "
        "LocalTime=(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') } | ConvertTo-Json -Compress"
    )
    rc, out, err = run_ps(ps)
    if rc != 0 or not out:
        raise RuntimeError(f"无法读取当前 Windows 时区: {err or out}")
    info = json.loads(out)
    tz_id = str(info.get("Id") or "")
    info["IanaHint"] = WINDOWS_TO_IANA.get(tz_id, "")
    return info


def list_available_windows_timezones() -> set[str]:
    proc = subprocess.run(
        ["tzutil", "/l"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
    )
    if proc.returncode != 0:
        return set()
    zones: set[str] = set()
    for line in proc.stdout.splitlines():
        s = line.strip()
        # tzutil /l 隔行输出：显示名 / 时区 ID（ASCII 且不含括号偏移）
        if s and not s.startswith("(") and all(ord(ch) < 128 for ch in s):
            zones.add(s)
    return zones


def resolve_target_timezone(raw: str, available_ids: set[str] | None = None) -> tuple[str, str]:
    """将国家码、IANA 名称或 Windows 时区 ID 解析为 (Windows 时区 ID, IANA 参考名)。"""
    token = raw.strip()
    if not token:
        raise ValueError("目标时区不能为空")

    upper = token.upper()
    if upper in TIMEZONE_PRESETS:
        win_id, iana = TIMEZONE_PRESETS[upper]
    elif token.lower() in IANA_TO_WINDOWS:
        win_id = IANA_TO_WINDOWS[token.lower()]
        iana = token
    else:
        win_id = token
        iana = WINDOWS_TO_IANA.get(win_id, "")

    if available_ids:
        matched = next((z for z in available_ids if z.lower() == win_id.lower()), None)
        if not matched:
            raise ValueError(f"本机 Windows 不支持时区 ID: {win_id}（可运行 tzutil /l 查看全部可用值）")
        win_id = matched
    return win_id, iana


def load_backup(backup_path: Path) -> dict[str, Any] | None:
    if not backup_path.exists():
        return None
    try:
        data = json.loads(backup_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def save_original_backup(
    backup_path: Path,
    original_tz_id: str,
    target_tz_id: str,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """首次切换时保存原始时区；连续切换时保留最早的 original_tz_id 以防覆盖。"""
    existing = load_backup(backup_path)
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    if existing and existing.get("original_tz_id") and not overwrite:
        data = dict(existing)
        data["last_target_tz_id"] = target_tz_id
        data["updated_at"] = now_iso
    else:
        data = {
            "original_tz_id": original_tz_id,
            "original_iana_hint": WINDOWS_TO_IANA.get(original_tz_id, ""),
            "created_at": now_iso,
            "last_target_tz_id": target_tz_id,
            "updated_at": now_iso,
        }
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def mark_backup_restored(backup_path: Path) -> None:
    data = load_backup(backup_path)
    if not data:
        return
    data["restored_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    backup_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def apply_windows_timezone(tz_id: str, *, allow_uac: bool = True) -> int:
    """优先直接执行 tzutil /s；权限不足时走标准 Windows UAC 弹窗提权。"""
    proc = subprocess.run(
        ["tzutil", "/s", tz_id],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    if proc.returncode == 0:
        return 0

    err_msg = (proc.stderr or proc.stdout).strip()
    if is_admin() or not allow_uac:
        print(f"[错误] 修改时区失败 (rc={proc.returncode}): {err_msg}", file=sys.stderr)
        return proc.returncode or 1

    print("当前权限不足以直接修改系统时区，即将弹出 Windows UAC 授权窗口，请点击「是」确认...")
    safe_id = tz_id.replace("'", "''")
    cmd = f"Set-TimeZone -Id '{safe_id}'"
    escaped_cmd = cmd.replace('"', '`"')
    elevate_ps = (
        f'$p = Start-Process powershell -ArgumentList "-NoProfile","-ExecutionPolicy","Bypass","-Command","{escaped_cmd}" '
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


def format_mobile_guide(platform: str = "all") -> str:
    sections: list[str] = []
    if platform in ("ios", "all"):
        sections.append(
            """[手机版 - iOS / iPadOS]（系统限制：无越狱时不支持脚本静默修改，需在系统设置中操作）
  切换时区：
    1. 打开「设置」→「通用」→「日期与时间」
    2. 关闭「自动设置」
    3. 点击「时区」，搜索并选择目标城市（如东京 / 新加坡 / 洛杉矶）
  恢复默认：
    1. 回到「设置」→「通用」→「日期与时间」
    2. 重新开启「自动设置」（系统自动恢复当前网络所在时区）
  注意：仅改时区即可，不要手动改动时间，否则可能导致 2FA/TOTP 动态验证码失效或证书异常。"""
        )
    if platform in ("android", "all"):
        sections.append(
            """[手机版 - Android]（区分常规手动方式与可选 ADB 调试方式）
  方式 A — 常规手动（推荐，适用所有无 root 手机）：
    切换时区：
      1. 打开「设置」→「系统」→「日期和时间」（部分机型在「更多设置 / 系统管理 → 日期和时间」）
      2. 关闭「使用网络提供的时区 / 自动设置时区」
      3. 点击「时区」，选择目标地区（如日本标准时间 Asia/Tokyo、新加坡标准时间 Asia/Singapore）
    恢复默认：
      1. 回到同一菜单，重新开启「自动设置时区」
  方式 B — 已连接 ADB 时可直接用本脚本自动备份与回读校验（部分厂商 ROM 可能限制非 root 权限）：
    python scripts\\toggle_timezone.py --adb --status
    python scripts\\toggle_timezone.py --adb --set JP --dry-run
    python scripts\\toggle_timezone.py --adb --set JP
    python scripts\\toggle_timezone.py --adb --restore
    等价底层 ADB 命令（示例：东京）：
      adb shell settings put global auto_time_zone 0
      adb shell cmd alarm set-timezone Asia/Tokyo
    恢复默认：
      adb shell settings put global auto_time_zone 1
    说明：改时区只改变显示偏移，不改 UTC 时间，但会影响闹钟、日历日程和聊天软件本地显示时间；切换后请重启浏览器标签页刷新 JS 时区缓存。"""
        )
    return "\n\n".join(sections)


def print_status(backup_path: Path) -> None:
    info = get_current_timezone()
    offset = float(info.get("UtcOffset") or 0.0)
    iana = info.get("IanaHint") or "未映射"
    print("[电脑版 - Windows] 当前系统时区状态:")
    print(f"  Windows ID   : {info.get('Id')}  (显示名: {info.get('DisplayName')})")
    print(f"  IANA 参考名  : {iana}  | UTC 偏移: UTC{offset:+.1f}  | 本地时间: {info.get('LocalTime')}")
    bak = load_backup(backup_path)
    if bak and bak.get("original_tz_id"):
        restored_note = f", 已于 {bak['restored_at']} 恢复" if bak.get("restored_at") else ""
        print(f"  原始备份     : {bak['original_tz_id']} ({bak.get('original_iana_hint') or '-'}) | 文件={backup_path}{restored_note}")
    else:
        print(f"  原始备份     : 暂无（首次 --set 时会自动保存至 {backup_path}）")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="电脑版（Windows）时区查询、切换与一键恢复工具，并附手机版（iOS/Android）步骤"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--status", action="store_true", help="查看当前电脑时区与备份状态（默认）")
    group.add_argument("--set", dest="target_tz", default=None, help="切换电脑时区（支持国家码如 JP/SG/US、IANA 如 Asia/Tokyo 或 Windows 时区 ID）")
    group.add_argument("--restore", action="store_true", help="从备份一键恢复原始电脑时区")
    group.add_argument("--mobile", choices=("all", "ios", "android"), nargs="?", const="all", default=None, help="显示手机版（iOS/Android）切换与恢复指南")
    parser.add_argument("--dry-run", action="store_true", help="仅预览将执行的变更与备份路径，不修改系统")
    parser.add_argument("--adb", action="store_true", help="操作已通过 ADB 连接的 Android 手机（配合 --status / --set / --restore）")
    parser.add_argument("--serial", default=None, help="配合 --adb 使用，指定设备序列号或 ip:port")
    parser.add_argument("--no-uac", action="store_true", help="权限不足时不弹出 UAC，直接返回失败码")
    parser.add_argument("--overwrite-backup", action="store_true", help="强制用当前时区覆盖已有原始备份")
    parser.add_argument("--backup-file", type=Path, default=None, help="自定义备份 JSON 路径（电脑版默认 timezone_backup.json，--adb 默认 android_timezone_backup.json）")
    args = parser.parse_args(argv)

    if args.mobile is not None:
        print(format_mobile_guide(args.mobile))
        return 0

    if args.adb:
        return handle_android_adb(args)

    backup_path = args.backup_file or default_backup_path()

    if not args.target_tz and not args.restore:
        print_status(backup_path)
        return 0

    available = list_available_windows_timezones()
    current = get_current_timezone()
    cur_id = str(current.get("Id") or "")

    if args.restore:
        bak = load_backup(backup_path)
        if not bak or not bak.get("original_tz_id"):
            print(f"[错误] 未找到原始时区备份文件: {backup_path}。可手动执行 --set CN 或 --set \"China Standard Time\" 恢复。")
            return 1
        target_id, iana = resolve_target_timezone(str(bak["original_tz_id"]), available or None)
        if args.dry_run:
            print(f"[预览] 将从当前时区 ({cur_id}) 恢复至原始备份时区: {target_id} ({iana or '-'})")
            return 0
        if cur_id.lower() == target_id.lower():
            print(f"[跳过] 当前已经是原始备份时区: {target_id}")
            mark_backup_restored(backup_path)
            return 0
        print(f"准备恢复时区: {cur_id} -> {target_id}")
        rc = apply_windows_timezone(target_id, allow_uac=not args.no_uac)
        if rc != 0:
            return rc
        mark_backup_restored(backup_path)
        print("恢复完成，复核最新状态:")
        print_status(backup_path)
        print("提示：请刷新或重启浏览器，使页面读取到新时区。")
        return 0

    # --set 模式
    target_id, iana = resolve_target_timezone(args.target_tz, available or None)
    if args.dry_run:
        bak = load_backup(backup_path)
        keep_orig = bak["original_tz_id"] if (bak and bak.get("original_tz_id") and not args.overwrite_backup) else cur_id
        print(f"[预览] 将切换时区: {cur_id} -> {target_id} ({iana or '-'})")
        print(f"[预览] 备份文件: {backup_path}（保留原始时区={keep_orig}）")
        print("[预览] 注意：仅修改时区偏移，不改变 UTC 时钟；恢复时运行 --restore。")
        return 0

    if cur_id.lower() == target_id.lower():
        print(f"[跳过] 当前已经是目标时区: {target_id} ({iana or '-'})")
        return 0

    bak = save_original_backup(backup_path, cur_id, target_id, overwrite=args.overwrite_backup)
    print(f"[备份] 原始时区已记录: {bak['original_tz_id']} -> {backup_path}")
    print(f"准备切换时区: {cur_id} -> {target_id} ({iana or '-'})")
    rc = apply_windows_timezone(target_id, allow_uac=not args.no_uac)
    if rc != 0:
        return rc

    print("切换完成，复核最新状态:")
    print_status(backup_path)
    print("提示：请刷新或重启浏览器使新时区生效；需要恢复时运行: python scripts\\toggle_timezone.py --restore")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
