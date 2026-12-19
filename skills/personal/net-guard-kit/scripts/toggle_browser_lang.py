"""电脑版（Edge / Chrome）浏览器 Accept-Languages 查询、切换与一键恢复工具，并附手机版指南。

设计原则：
1. 仅使用 Python 3.10+ 标准库，不修改 Cookie、登录态、书签或 Windows 界面显示语言。
2. 首次切换自动将原始 intl.accept_languages / intl.selected_languages 备份至
   %LOCALAPPDATA%\\net-guard-kit\\browser_lang_backup.json；连续切换保留最早原始备份。
3. 安全保护：检测到 Edge / Chrome 正在运行时默认拒绝直接改写 Preferences（防止退出时被浏览器刷回），
   绝不强杀浏览器进程；可按提示关闭浏览器后重跑，或在浏览器设置页手动调整。
4. 通过 --mobile 输出 iOS (Safari / Chrome) 与 Android (Chrome / Edge) 的手动切换与恢复步骤。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 常见出口国家 -> 推荐 Accept-Languages（主语言优先 + 英文兜底，兼容大多数网页阅读）
COUNTRY_LANG_PRESETS: dict[str, str] = {
    "JP": "ja-JP,ja,en-US,en",
    "KR": "ko-KR,ko,en-US,en",
    "SG": "en-SG,en,zh-CN,zh",
    "TW": "zh-TW,zh,en-US,en",
    "HK": "zh-HK,zh,en-US,en",
    "CN": "zh-CN,zh,en-US,en",
    "US": "en-US,en",
    "CA": "en-CA,en,fr-CA,fr",
    "GB": "en-GB,en",
    "UK": "en-GB,en",
    "DE": "de-DE,de,en-US,en",
    "FR": "fr-FR,fr,en-US,en",
    "NL": "nl-NL,nl,en-US,en",
    "FI": "fi-FI,fi,en-US,en",
    "AU": "en-AU,en",
    "NZ": "en-NZ,en",
}

BROWSER_DEFS: dict[str, tuple[str, str]] = {
    "edge": ("Microsoft/Edge/User Data", "msedge"),
    "chrome": ("Google/Chrome/User Data", "chrome"),
}


def default_backup_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "net-guard-kit" / "browser_lang_backup.json"


def discover_browser_profiles(
    browser: str = "all",
    local_app_data: Path | None = None,
) -> list[dict[str, Any]]:
    """发现本机 Edge / Chrome 的 Preferences 文件及其当前 intl 语言设置。"""
    base = local_app_data or Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    keys = ("edge", "chrome") if browser == "all" else (browser,)
    found: list[dict[str, Any]] = []
    for bkey in keys:
        rel, proc_name = BROWSER_DEFS[bkey]
        ud = base / rel
        if not ud.exists():
            continue
        candidates = [ud / "Default" / "Preferences", *sorted(ud.glob("Profile */Preferences"))]
        for pf in candidates:
            if not pf.exists():
                continue
            try:
                data = json.loads(pf.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError):
                continue
            intl = data.get("intl") if isinstance(data.get("intl"), dict) else {}
            found.append({
                "browser": bkey,
                "proc_name": proc_name,
                "profile": pf.parent.name,
                "path": pf,
                "accept_languages": str(intl.get("accept_languages") or ""),
                "selected_languages": str(intl.get("selected_languages") or ""),
            })
    return found


def is_browser_running(proc_name: str) -> bool:
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", f"(Get-Process -Name '{proc_name}' -ErrorAction SilentlyContinue | Measure-Object).Count"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        return r.returncode == 0 and int((r.stdout or "0").strip() or "0") > 0
    except Exception:
        return False


def resolve_target_languages(raw: str) -> str:
    """将国家码（如 JP/US/SG）或自定义语言列表解析为逗号分隔的 Accept-Languages。"""
    token = raw.strip()
    if not token:
        raise ValueError("目标语言不能为空")
    upper = token.upper()
    if upper in COUNTRY_LANG_PRESETS:
        return COUNTRY_LANG_PRESETS[upper]
    # 自定义列表做最简合法清洗
    parts = [p.strip() for p in token.split(",") if p.strip()]
    if not parts:
        raise ValueError("目标语言列表为空")
    return ",".join(parts)


def primary_lang_tag(accept_languages: str) -> str:
    """提取首选语言主标签（如 'ja-JP,en' -> 'ja'）。"""
    if not accept_languages:
        return ""
    first = accept_languages.split(",", 1)[0].strip().lower()
    return first.split("-", 1)[0] if first else ""


def load_backup(backup_path: Path) -> dict[str, Any] | None:
    if not backup_path.exists():
        return None
    try:
        data = json.loads(backup_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def save_profile_backup(backup_path: Path, profiles: list[dict[str, Any]], *, overwrite: bool = False) -> dict[str, Any]:
    existing = load_backup(backup_path) or {}
    saved_map: dict[str, Any] = dict(existing.get("profiles") or {})
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    for p in profiles:
        key = str(p["path"])
        if key not in saved_map or overwrite:
            saved_map[key] = {
                "browser": p["browser"],
                "profile": p["profile"],
                "accept_languages": p["accept_languages"],
                "selected_languages": p["selected_languages"],
                "saved_at": now_iso,
            }
    data = {"updated_at": now_iso, "profiles": saved_map}
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def write_preferences_languages(pref_path: Path, accept_languages: str) -> None:
    """仅修改 Preferences JSON 中的 intl.accept_languages 与 intl.selected_languages，其余字段原封不动。"""
    data = json.loads(pref_path.read_text(encoding="utf-8"))
    intl = data.get("intl") if isinstance(data.get("intl"), dict) else {}
    intl["accept_languages"] = accept_languages
    intl["selected_languages"] = accept_languages
    data["intl"] = intl
    tmp = pref_path.with_name(pref_path.name + ".netguard-tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(pref_path)


def format_mobile_guide() -> str:
    return """[手机版 - 浏览器语言切换与恢复]（不影响系统底层时钟，与电脑版独立）
  iOS / iPadOS（Safari / Chrome）：
    1. 切换：打开「设置」→「通用」→「语言与地区」→ 添加目标语言（或「设置 → Apps → Safari / Chrome → 语言」单独调整）
    2. 恢复：在同一位置将首选语言改回「简体中文」（或移除新增语言）
  Android（Chrome / Edge）：
    1. 切换：打开浏览器「设置」→「语言」→ 在「首选语言」中添加目标语言（如 日本語 / English）并上移至第一位
    2. 恢复：将「简体中文」移回第一位或删除新增语言
  注意：仅调整浏览器网页请求语言（Accept-Language）即可；无需修改手机整机系统语言，改后刷新网页即可生效。"""


def print_status(profiles: list[dict[str, Any]], backup_path: Path) -> None:
    print("[电脑版 - Edge / Chrome] 浏览器语言 (Accept-Languages) 状态:")
    if not profiles:
        print("  未发现本地 Edge / Chrome Preferences 文件")
        return
    bak = load_backup(backup_path)
    saved_map = (bak or {}).get("profiles") or {}
    for p in profiles:
        running = is_browser_running(p["proc_name"])
        orig = saved_map.get(str(p["path"]), {}).get("accept_languages")
        orig_txt = f" | 原始备份={orig}" if orig else ""
        print(
            f"  [{p['browser']:<6} | {p['profile']:<10}] running={'是' if running else '否'} "
            f"| accept_languages={p['accept_languages'] or '<未设置>'}{orig_txt}"
        )
    print(f"  备份文件: {backup_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="电脑版（Edge/Chrome）Accept-Languages 切换与一键恢复工具")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--status", action="store_true", help="查看当前浏览器语言与备份状态（默认）")
    group.add_argument("--set", dest="target", default=None, help="切换浏览器首选语言（如 JP / SG / US 或自定义逗号列表）")
    group.add_argument("--restore", action="store_true", help="从备份一键恢复原始浏览器语言列表")
    group.add_argument("--mobile", action="store_true", help="显示手机版（iOS/Android）浏览器语言切换与恢复步骤")
    parser.add_argument("--browser", choices=("all", "edge", "chrome"), default="all")
    parser.add_argument("--dry-run", action="store_true", help="仅预览变更，不写入磁盘")
    parser.add_argument("--overwrite-backup", action="store_true", help="强制覆盖已有原始备份")
    parser.add_argument("--backup-file", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.mobile:
        print(format_mobile_guide())
        return 0

    backup_path = args.backup_file or default_backup_path()
    profiles = discover_browser_profiles(args.browser)

    if not args.target and not args.restore:
        print_status(profiles, backup_path)
        return 0

    if not profiles:
        print("[提示] 未找到可操作的 Edge / Chrome 配置文件。")
        return 1

    if args.restore:
        bak = load_backup(backup_path)
        saved_map = (bak or {}).get("profiles") or {}
        if not saved_map:
            print(f"[错误] 未找到浏览器语言备份: {backup_path}")
            return 1
        pending = [p for p in profiles if str(p["path"]) in saved_map]
        if not pending:
            print("[提示] 当前筛选的浏览器没有匹配的备份记录。")
            return 1
        if args.dry_run:
            for p in pending:
                print(f"[预览] 将恢复 [{p['browser']}/{p['profile']}]: {p['accept_languages']} -> {saved_map[str(p['path'])]['accept_languages']}")
            return 0
        running = sorted({p["browser"] for p in pending if is_browser_running(p["proc_name"])})
        if running:
            print(f"[保护] 检测到浏览器正在运行 ({', '.join(running)})，已拒绝直接修改 Preferences（关闭后退出会被内存覆盖且可能丢失标签页）。请完全退出浏览器后重试。")
            return 2
        for p in pending:
            orig_val = str(saved_map[str(p["path"])]["accept_languages"])
            write_preferences_languages(p["path"], orig_val)
            print(f"[恢复] [{p['browser']}/{p['profile']}] -> {orig_val}")
        return 0

    # --set 模式
    new_langs = resolve_target_languages(args.target)
    if args.dry_run:
        for p in profiles:
            print(f"[预览] 将切换 [{p['browser']}/{p['profile']}]: {p['accept_languages']} -> {new_langs}")
        print(f"[预览] 备份文件: {backup_path}")
        return 0

    running = sorted({p["browser"] for p in profiles if is_browser_running(p["proc_name"])})
    if running:
        print(f"[保护] 检测到浏览器正在运行 ({', '.join(running)})，为避免覆盖或丢失标签页，未写入 Preferences。")
        settings_urls = " / ".join(f"{b}://settings/languages" for b in running)
        print(f"  方式 1（推荐不关页面）：在浏览器地址栏打开 {settings_urls}，手动添加目标语言（{new_langs.split(',')[0]}）并置顶。")
        print("  方式 2（脚本自动备份与一键恢复）：先完全退出浏览器，再重新运行本命令。")
        return 2

    save_profile_backup(backup_path, profiles, overwrite=args.overwrite_backup)
    for p in profiles:
        write_preferences_languages(p["path"], new_langs)
        print(f"[写入] [{p['browser']}/{p['profile']}] {p['accept_languages']} -> {new_langs}")
    print(f"[备份] 原始语言已保存至: {backup_path}（需要恢复时关闭浏览器运行 --restore）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
