"""Windows 所有 CLI 的全面防护（代理防直连保险丝）管理工具。

设计原则：
1. 仅使用 Python 3.10+ 标准库，零外部依赖，跨电脑即用。
2. 针对开了 TUN 模式但未配置 HTTP_PROXY / HTTPS_PROXY 的场景：一旦关闭代理软件，
   TUN 虚拟网卡撤掉，Go/Python/Node 等命令行工具与后台托盘监控（如定时调用 `agy usage`
   的工具）就会沿默认路由直连外网。把用户级 HTTP_PROXY / HTTPS_PROXY 死死绑在本地代理
   端口（如 http://127.0.0.1:7890）后，代理一关就会秒报 connection refused，绝不偷跑直连。
3. 所有修改前自动将原始环境变量与（可选）User PATH 持久化备份至
   %LOCALAPPDATA%\\net-guard-kit\\cli_proxy_guard_backup.json；连续 --apply 保留最早原始备份，
   随时支持 --restore 一键无痛还原；支持 --dry-run 预览不落盘。
4. 严格脱敏：代理 URL 含账号密码时自动隐藏凭据；默认拒绝将全局环境变量绑到非回环地址。
"""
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
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DEFAULT_PROXY_PORT = 7890
DEFAULT_NO_PROXY = "localhost,127.0.0.1,::1"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
PROXY_ENV_NAMES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")

REFUSED_MARKERS = (
    "actively refused",
    "connection refused",
    "proxyconnect",
    "winerror 10061",
    "econnrefused",
    "cannot connect to proxy",
    "proxy error",
    "could not connect to server",
    "failed to connect to",
)

TIMEOUT_MARKERS = (
    "timed out",
    "timeout",
    "deadline exceeded",
    "i/o timeout",
)


def default_backup_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "net-guard-kit" / "cli_proxy_guard_backup.json"


def redact_proxy_url(url: str | None) -> str:
    """脱敏代理 URL 中的用户名与密码，空值返回 <未设置>。"""
    if not url:
        return "<未设置>"
    raw = url.strip()
    if not raw:
        return "<未设置>"
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return "<无效URL>"
    if not parsed.scheme or not parsed.netloc:
        return re.sub(r"://[^/@]+@", "://***@", raw)
    if parsed.username is not None or parsed.password is not None:
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = f":{parsed.port}" if parsed.port is not None else ""
        netloc = f"***@{host}{port}"
        return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
    return raw


def normalize_proxy_url(proxy: str | None, port: int, *, allow_non_local: bool = False) -> str:
    """规范化并校验代理地址；默认只允许本地回环地址以防误绑远程/公网代理。"""
    if proxy and proxy.strip():
        candidate = proxy.strip()
        if "://" not in candidate:
            candidate = f"http://{candidate}"
    else:
        if not (1 <= port <= 65535):
            raise ValueError(f"代理端口超出范围 (1-65535): {port}")
        candidate = f"http://127.0.0.1:{port}"

    parsed = urllib.parse.urlsplit(candidate)
    if parsed.scheme.lower() not in {"http", "https", "socks5", "socks5h"}:
        raise ValueError(f"不支持的代理协议: {parsed.scheme!r}（仅支持 http/https/socks5/socks5h）")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError(f"代理地址缺少主机名: {redact_proxy_url(candidate)}")
    if parsed.port is None:
        raise ValueError(f"代理地址缺少端口号: {redact_proxy_url(candidate)}")
    if not allow_non_local and host not in LOOPBACK_HOSTS:
        raise ValueError(
            f"已拦截非本地回环代理地址: {redact_proxy_url(candidate)}"
            "（确需绑定其他地址请显式传入 --allow-non-local）"
        )
    return candidate


def merge_no_proxy(existing: str | None, required: str = DEFAULT_NO_PROXY) -> str:
    """合并并去重 NO_PROXY 列表，保留已有顺序与自定义条目。"""
    seen: set[str] = set()
    merged: list[str] = []
    for raw in (existing or "", required or ""):
        for item in raw.split(","):
            token = item.strip()
            if not token:
                continue
            key = token.lower()
            if key not in seen:
                seen.add(key)
                merged.append(token)
    return ",".join(merged)


def split_path_entries(raw_path: str | None) -> list[str]:
    if not raw_path:
        return []
    return [part for part in raw_path.split(";") if part.strip() != ""]


def remove_path_entries(raw_path: str | None, remove_dirs: list[str]) -> tuple[str, list[str]]:
    """从 PATH 字符串中精确剔除指定目录（忽略大小写与末尾斜杠），返回 (新PATH, 实际移除项)。"""
    targets = {d.strip().rstrip("\\/").lower() for d in remove_dirs if d.strip()}
    if not targets:
        return raw_path or "", []
    kept: list[str] = []
    removed: list[str] = []
    for entry in split_path_entries(raw_path):
        norm = entry.strip().rstrip("\\/").lower()
        if norm in targets:
            removed.append(entry)
        else:
            kept.append(entry)
    return ";".join(kept), removed


def parse_proxy_host_port(proxy_url: str | None, fallback_port: int = DEFAULT_PROXY_PORT) -> tuple[str, int]:
    if proxy_url:
        try:
            parsed = urllib.parse.urlsplit(proxy_url if "://" in proxy_url else f"http://{proxy_url}")
            if parsed.hostname and parsed.port:
                return parsed.hostname, int(parsed.port)
        except ValueError:
            pass
    return "127.0.0.1", fallback_port


def probe_tcp_port(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def pick_unused_local_port() -> int:
    """申请一个当前空闲的 127.0.0.1 临时端口后立即关闭，用于模拟代理已关闭。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def classify_fuse_output(exit_code: int, output: str) -> tuple[bool, str]:
    """判定死端口熔断测试结果：拒绝连接算通过，超时或成功退出算失败。"""
    text = (output or "").lower()
    if exit_code == 0:
        return False, "命令在死代理下仍返回 ExitCode=0（可能绕过环境变量直连或未触发联网）"
    if any(marker in text for marker in REFUSED_MARKERS):
        return True, "命中代理端口拒绝连接报错（已确认 fail-closed，未回退直连）"
    if any(marker in text for marker in TIMEOUT_MARKERS):
        return False, "仅命中超时报错（疑似绕过本地代理或目标仍卡在网络等待）"
    return False, "命令失败，但未命中明确的代理拒绝连接报错，请人工复核原始输出"


def _winreg_module():
    if os.name != "nt":
        raise RuntimeError("注册表读写仅支持 Windows 系统")
    import winreg  # noqa: PLC0415

    return winreg


def read_user_env_raw(name: str) -> tuple[bool, str | None, int | None]:
    """读取 HKCU\\Environment 的原始值（不展开 %VAR%）及类型。"""
    winreg = _winreg_module()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ) as key:
            value, kind = winreg.QueryValueEx(key, name)
            return True, str(value), int(kind)
    except FileNotFoundError:
        return False, None, None


def read_machine_path_raw() -> str:
    winreg = _winreg_module()
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
            0,
            winreg.KEY_READ,
        ) as key:
            value, _ = winreg.QueryValueEx(key, "Path")
            return os.path.expandvars(str(value))
    except FileNotFoundError:
        return ""


def write_user_env_raw(name: str, value: str | None, kind: int | None = None) -> None:
    """写入或删除 HKCU\\Environment 中的键值；value 为 None 时删除。"""
    winreg = _winreg_module()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        if value is None:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
        else:
            reg_kind = int(kind) if kind is not None else winreg.REG_SZ
            winreg.SetValueEx(key, name, 0, reg_kind, value)


def broadcast_env_change() -> bool:
    """广播 WM_SETTINGCHANGE，通知 Explorer 及后续新拉起的进程刷新环境变量。"""
    if os.name != "nt":
        return False
    try:
        import ctypes  # noqa: PLC0415

        hwnd_broadcast = 0xFFFF
        wm_settingchange = 0x001A
        smto_abortifhung = 0x0002
        result = ctypes.c_size_t(0)
        rc = ctypes.windll.user32.SendMessageTimeoutW(
            hwnd_broadcast,
            wm_settingchange,
            0,
            "Environment",
            smto_abortifhung,
            5000,
            ctypes.byref(result),
        )
        return bool(rc)
    except OSError:
        return False


def build_fresh_env(overrides: dict[str, str | None] | None = None) -> dict[str, str]:
    """基于注册表最新值拼出模拟新开终端的环境变量字典。"""
    env = dict(os.environ)
    if os.name == "nt":
        machine_path = read_machine_path_raw()
        exists, user_path_raw, _ = read_user_env_raw("Path")
        user_path = os.path.expandvars(user_path_raw or "") if exists else ""
        if machine_path or user_path:
            env["Path"] = ";".join(p for p in (machine_path, user_path) if p)
        for name in PROXY_ENV_NAMES:
            ex, val, _ = read_user_env_raw(name)
            if ex and val is not None:
                env[name] = val
            else:
                env.pop(name, None)
    if overrides:
        for k, v in overrides.items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v
    return env


def load_backup(backup_path: Path) -> dict[str, Any] | None:
    if not backup_path.exists():
        return None
    try:
        data = json.loads(backup_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def save_initial_backup(
    backup_path: Path,
    current_vars: dict[str, dict[str, Any]],
    *,
    overwrite: bool = False,
) -> tuple[dict[str, Any], bool]:
    """持久化保存首次改动前的原始环境变量；连续 --apply 保留最早原始备份。

    返回 (备份数据, 本次是否新写入了原始备份)。
    """
    existing = load_backup(backup_path)
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    if existing and isinstance(existing.get("original_vars"), dict) and not overwrite:
        # 仅补齐之前备份未记录的新键（如首次没改 Path，这次新传入 --remove-path）
        updated = False
        orig_vars: dict[str, Any] = dict(existing["original_vars"])
        for k, v in current_vars.items():
            if k not in orig_vars:
                orig_vars[k] = v
                updated = True
        if updated:
            payload = dict(existing)
            payload["original_vars"] = orig_vars
            payload["updated_at"] = now_iso
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            backup_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            return payload, False
        return existing, False

    payload = {
        "schema_version": 1,
        "created_at": now_iso,
        "updated_at": now_iso,
        "original_vars": current_vars,
    }
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload, True


def find_executables_in_path(exe_name: str, path_value: str) -> list[Path]:
    """按 PATH 顺序找出全部同名可执行文件，用于识别旧目录撞车。"""
    found: list[Path] = []
    seen: set[str] = set()
    for directory in split_path_entries(path_value):
        expanded = os.path.expandvars(directory.strip())
        if not expanded:
            continue
        candidate = Path(expanded) / exe_name
        try:
            if candidate.is_file():
                key = str(candidate.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    found.append(candidate)
        except OSError:
            continue
    return found


def query_agy_firewall_rules() -> list[dict[str, Any]]:
    """只读查询已存在的 agy/Antigravity 出站阻断防火墙规则。"""
    if os.name != "nt":
        return []
    ps_cmd = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "$rules = Get-NetFirewallRule -Direction Outbound | "
        "Where-Object { $_.DisplayName -match 'agy|antigravity|net-guard' } | "
        "ForEach-Object { "
        "$app = $_ | Get-NetFirewallApplicationFilter; "
        "$addr = $_ | Get-NetFirewallAddressFilter; "
        "[PSCustomObject]@{ DisplayName=$_.DisplayName; Enabled=[string]$_.Enabled; "
        "Action=[string]$_.Action; Program=[string]$app.Program; "
        "RemoteAddress=($addr.RemoteAddress -join ',') } }; "
        "if ($rules) { $rules | ConvertTo-Json -Compress } else { '[]' }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        raw = (proc.stdout or "").strip()
        if not raw:
            return []
        data = json.loads(raw)
        if isinstance(data, dict):
            return [data]
        return data if isinstance(data, list) else []
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return []


def format_firewall_command(program_path: Path) -> str:
    """生成给指定 CLI 可执行文件焊死 Internet 出站阻断（放行 127.0.0.1）的管理员 PowerShell 命令。"""
    name = f"net-guard 限制外联 {program_path.name}"
    safe_path = str(program_path).replace("'", "''")
    safe_name = name.replace("'", "''")
    return (
        f"New-NetFirewallRule -DisplayName '{safe_name}' "
        f"-Direction Outbound -Action Block -Program '{safe_path}' "
        f"-RemoteAddress Internet -Profile Any"
    )


def get_exe_version(exe_path: Path, env: dict[str, str]) -> str | None:
    try:
        proc = subprocess.run(
            [str(exe_path), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=8,
            check=False,
        )
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()
        return out[0].strip() if out else None
    except (OSError, subprocess.SubprocessError):
        return None


def snapshot_current_vars(names: list[str]) -> dict[str, dict[str, Any]]:
    snap: dict[str, dict[str, Any]] = {}
    for name in names:
        exists, val, kind = read_user_env_raw(name)
        snap[name] = {"exists": exists, "value": val, "kind": kind}
    return snap


def cmd_status(args: argparse.Namespace) -> int:
    backup_path = Path(args.backup_path) if args.backup_path else default_backup_path()
    print("=== 所有 CLI 的全面防护（代理防直连保险丝）状态 ===")
    print("\n[1] 用户级环境变量（HKCU\\Environment）")
    proxy_values: dict[str, str | None] = {}
    for name in PROXY_ENV_NAMES:
        exists, val, _ = read_user_env_raw(name)
        proxy_values[name] = val if exists else None
        display = redact_proxy_url(val) if name != "NO_PROXY" else (val if exists and val else "<未设置>")
        print(f"  {name:<12} = {display}")

    has_http = bool(proxy_values["HTTP_PROXY"])
    has_https = bool(proxy_values["HTTPS_PROXY"])
    if has_http and has_https:
        print("  结论: [PASS] HTTP_PROXY 与 HTTPS_PROXY 已锁定")
    else:
        print("  结论: [WARN] 尚未同时配置 HTTP_PROXY 与 HTTPS_PROXY，关掉 TUN 后 CLI 仍可能直连外网")

    target_proxy = proxy_values["HTTPS_PROXY"] or proxy_values["HTTP_PROXY"]
    host, port = parse_proxy_host_port(target_proxy, args.port)
    alive = probe_tcp_port(host, port)
    print(f"\n[2] 本地代理端口探活: {host}:{port} -> {'UP (监听中)' if alive else 'DOWN (未监听/已关闭)'}")

    fresh_env = build_fresh_env()
    print("\n[3] PATH 中命中 agy.exe 的位置（按优先级排序）")
    agy_hits = find_executables_in_path("agy.exe", fresh_env.get("Path", ""))
    if not agy_hits:
        print("  未在 PATH 中找到 agy.exe")
    else:
        for idx, hit in enumerate(agy_hits, start=1):
            ver = get_exe_version(hit, fresh_env) if idx == 1 else None
            tag = " <- 当前默认命中" if idx == 1 else " <- 被前面条目遮蔽"
            ver_text = f" (版本 {ver})" if ver else ""
            print(f"  {idx}. {hit}{ver_text}{tag}")
        if len(agy_hits) > 1:
            print("  提示: [WARN] PATH 中存在多个 agy.exe，建议用 --remove-path 摘除旧遗留目录")

    print("\n[4] 备份文件")
    backup = load_backup(backup_path)
    if backup:
        keys = ", ".join(sorted((backup.get("original_vars") or {}).keys()))
        print(f"  路径: {backup_path}")
        print(f"  创建时间: {backup.get('created_at')}  已备份键: {keys}")
    else:
        print(f"  未找到备份（首次 --apply 时会自动创建于 {backup_path}）")

    if not args.skip_firewall:
        print("\n[5] Windows 防火墙出站阻断规则（只读摘要）")
        rules = query_agy_firewall_rules()
        if not rules:
            print("  未检测到针对 agy / Antigravity 的出站阻断规则（仅靠环境变量防线）")
        else:
            for r in rules:
                print(
                    f"  - {r.get('DisplayName')} | Enabled={r.get('Enabled')} "
                    f"| Action={r.get('Action')} | Remote={r.get('RemoteAddress')} "
                    f"| Program={r.get('Program')}"
                )
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    proxy_url = normalize_proxy_url(args.proxy, args.port, allow_non_local=args.allow_non_local)
    backup_path = Path(args.backup_path) if args.backup_path else default_backup_path()
    names_to_backup = ["HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"]
    if args.include_all_proxy:
        names_to_backup.append("ALL_PROXY")
    if args.remove_path:
        names_to_backup.append("Path")

    current_snap = snapshot_current_vars(names_to_backup)
    existing_no_proxy = current_snap["NO_PROXY"]["value"] if current_snap["NO_PROXY"]["exists"] else ""
    new_no_proxy = merge_no_proxy(existing_no_proxy, args.no_proxy)

    planned: dict[str, tuple[str, int | None]] = {
        "HTTP_PROXY": (proxy_url, None),
        "HTTPS_PROXY": (proxy_url, None),
        "NO_PROXY": (new_no_proxy, None),
    }
    if args.include_all_proxy:
        planned["ALL_PROXY"] = (proxy_url, None)

    removed_paths: list[str] = []
    if args.remove_path:
        orig_path_val = current_snap["Path"]["value"] if current_snap["Path"]["exists"] else ""
        orig_path_kind = current_snap["Path"]["kind"]
        new_path_val, removed_paths = remove_path_entries(orig_path_val, args.remove_path)
        if removed_paths:
            planned["Path"] = (new_path_val, orig_path_kind)

    print("=== 应用计划 ===")
    for k, (val, _) in planned.items():
        if k == "Path":
            print(f"  Path         : 移除 {removed_paths}（保留原注册表类型与其余顺序）")
        elif k == "NO_PROXY":
            print(f"  {k:<12} : {val}")
        else:
            print(f"  {k:<12} : {redact_proxy_url(val)}")
    if args.remove_path and not removed_paths:
        print(f"  Path         : 未在 User PATH 中找到待移除项 {args.remove_path}，保持不变")

    if args.dry_run:
        print("\n[DRY-RUN] 仅预览，未修改注册表或写入备份。")
        return 0

    _, created_new = save_initial_backup(backup_path, current_snap)
    if created_new:
        print(f"\n已创建首次原始备份: {backup_path}")
    else:
        print(f"\n检测到已有原始备份，保留最早回滚点: {backup_path}")

    for k, (val, kind) in planned.items():
        write_user_env_raw(k, val, kind)
    notified = broadcast_env_change()
    print(f"已写入 HKCU\\Environment，WM_SETTINGCHANGE 广播: {'成功' if notified else '跳过/失败'}")
    print("提醒: 已经打开的旧终端与后台程序不会热更新环境变量，请新开终端或重启监控工具！")
    print(f"回滚命令: python \"{Path(__file__).resolve()}\" --restore")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    backup_path = Path(args.backup_path) if args.backup_path else default_backup_path()
    backup = load_backup(backup_path)
    if not backup or not isinstance(backup.get("original_vars"), dict):
        print(f"[ERROR] 未找到有效备份文件: {backup_path}", file=sys.stderr)
        return 1

    orig_vars: dict[str, Any] = backup["original_vars"]
    print("=== 还原计划 ===")
    for name, meta in orig_vars.items():
        if not meta.get("exists"):
            print(f"  {name:<12} -> 删除（备份前不存在）")
        elif name == "Path":
            print(f"  {name:<12} -> 恢复原始 User PATH（共 {len(split_path_entries(meta.get('value')))} 项）")
        elif name == "NO_PROXY":
            print(f"  {name:<12} -> {meta.get('value')}")
        else:
            print(f"  {name:<12} -> {redact_proxy_url(meta.get('value'))}")

    if args.dry_run:
        print("\n[DRY-RUN] 仅预览，未修改注册表。")
        return 0

    for name, meta in orig_vars.items():
        if not meta.get("exists"):
            write_user_env_raw(name, None)
        else:
            write_user_env_raw(name, str(meta.get("value") or ""), meta.get("kind"))
    notified = broadcast_env_change()
    print(f"\n已还原 HKCU\\Environment，WM_SETTINGCHANGE 广播: {'成功' if notified else '跳过/失败'}")
    print("提醒: 新开终端后会恢复到备份前的环境变量状态。")
    return 0


def _run_urllib_probe(url: str, proxy_url: str, timeout: float) -> tuple[int, str]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            return 0, f"HTTP {resp.status}"
    except urllib.error.URLError as exc:
        return 1, f"URLError: {exc.reason}"
    except OSError as exc:
        return 1, f"OSError: {exc}"


def cmd_verify(args: argparse.Namespace) -> int:
    print("=== CLI 防直连保险丝实测验证（不关闭代理软件，用空闲死端口模拟） ===")
    fresh_env = build_fresh_env()
    live_proxy = args.proxy or fresh_env.get("HTTPS_PROXY") or fresh_env.get("HTTP_PROXY")
    if not live_proxy:
        print("[WARN] 当前注册表未设置 HTTP_PROXY / HTTPS_PROXY，仅能用 --port 临时模拟测试")
        live_proxy = f"http://127.0.0.1:{args.port}"
    else:
        live_proxy = normalize_proxy_url(live_proxy, args.port, allow_non_local=args.allow_non_local)

    dead_port = pick_unused_local_port()
    dead_proxy = f"http://127.0.0.1:{dead_port}"
    all_ok = True

    # 1. Python urllib baseline fuse verification
    print(f"\n[1] Python urllib 活代理验证 ({redact_proxy_url(live_proxy)})")
    rc_py_live, out_py_live = _run_urllib_probe("https://www.gstatic.com/generate_204", live_proxy, args.timeout)
    print(f"  结果: {'PASS' if rc_py_live == 0 else 'WARN'} | {out_py_live}")

    print(f"[2] Python urllib 死端口熔断验证 ({dead_proxy})")
    rc_py_dead, out_py_dead = _run_urllib_probe("https://www.gstatic.com/generate_204", dead_proxy, args.timeout)
    ok_py_dead, reason_py_dead = classify_fuse_output(rc_py_dead, out_py_dead)
    print(f"  结果: {'PASS' if ok_py_dead else 'FAIL'} | {reason_py_dead} | {out_py_dead}")
    all_ok = all_ok and ok_py_dead

    # 2. agy usage verification (if installed in fresh PATH)
    agy_hits = find_executables_in_path("agy.exe", fresh_env.get("Path", "")) if args.target in ("auto", "agy") else []
    if args.target == "agy" and not agy_hits:
        print("\n[FAIL] 指定验证 agy，但 PATH 中未找到 agy.exe")
        return 1
    if agy_hits:
        agy_exe = agy_hits[0]
        print(f"\n[3] agy 活代理验证: {agy_exe} usage")
        live_env = build_fresh_env({"HTTP_PROXY": live_proxy, "HTTPS_PROXY": live_proxy})
        try:
            proc_live = subprocess.run(
                [str(agy_exe), "usage"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=live_env,
                timeout=max(args.timeout, 15.0),
                check=False,
            )
            print(f"  ExitCode={proc_live.returncode} | {'PASS' if proc_live.returncode == 0 else 'WARN'}")
            if proc_live.returncode != 0:
                snippet = ((proc_live.stderr or "") + (proc_live.stdout or "")).strip().splitlines()[:2]
                if snippet:
                    print("  输出:", " | ".join(snippet))
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"  [WARN] 执行失败: {exc}")

        print(f"[4] agy 死端口熔断验证 ({dead_proxy})")
        dead_env = build_fresh_env({"HTTP_PROXY": dead_proxy, "HTTPS_PROXY": dead_proxy})
        try:
            proc_dead = subprocess.run(
                [str(agy_exe), "usage"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=dead_env,
                timeout=max(args.timeout, 20.0),
                check=False,
            )
            combined = ((proc_dead.stdout or "") + "\n" + (proc_dead.stderr or "")).strip()
            ok_agy_dead, reason_agy_dead = classify_fuse_output(proc_dead.returncode, combined)
            print(f"  ExitCode={proc_dead.returncode} | {'PASS' if ok_agy_dead else 'FAIL'} | {reason_agy_dead}")
            first_line = combined.splitlines()[0] if combined else ""
            if first_line:
                print(f"  首行报错: {first_line[:220]}")
            all_ok = all_ok and ok_agy_dead
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"  [FAIL] 执行异常: {exc}")
            all_ok = False
    else:
        print("\n[3] 跳过 agy 实测（PATH 中未找到 agy.exe）")

    print("\n结论:", "PASS（死端口熔断验证通过）" if all_ok else "FAIL（存在未通过项，请检查上方明细）")
    return 0 if all_ok else 1


def cmd_print_firewall_cmd(args: argparse.Namespace) -> int:
    fresh_env = build_fresh_env()
    target_path: Path | None = None
    if args.program:
        target_path = Path(args.program)
    else:
        hits = find_executables_in_path("agy.exe", fresh_env.get("Path", ""))
        if hits:
            target_path = hits[0]
        else:
            which = shutil.which("agy")
            if which:
                target_path = Path(which)
    if not target_path:
        print("[ERROR] 未在 PATH 中找到 agy.exe，请通过 --program <绝对路径> 指定", file=sys.stderr)
        return 1
    print("# 如需给程序再叠一道内核级防火墙兜底（防其他程序清空环境变量绕过），请在管理员 PowerShell 中执行：")
    print(format_firewall_command(target_path))
    print("# 注意: 启用该规则后，该程序必须通过 HTTP_PROXY/HTTPS_PROXY 走 127.0.0.1 代理，直走 TUN 公网 IP 也会被拦下。")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Windows 所有 CLI 的全面防护（用户级代理防直连保险丝）管理工具",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--status", action="store_true", help="查看当前代理环境变量、PATH 冲突与备份状态（默认，只读）")
    group.add_argument("--apply", action="store_true", help="备份并写入用户级 HTTP_PROXY / HTTPS_PROXY / NO_PROXY")
    group.add_argument("--restore", action="store_true", help="从备份一键还原原始环境变量与 PATH")
    group.add_argument("--verify", action="store_true", help="用空闲死端口模拟关闭代理，实测 CLI 是否 fail-closed")
    group.add_argument("--print-firewall-cmd", action="store_true", help="打印给指定 CLI 叠加 Windows 防火墙出站阻断的管理员命令")

    parser.add_argument("--port", type=int, default=DEFAULT_PROXY_PORT, help=f"本地代理端口（默认 {DEFAULT_PROXY_PORT}）")
    parser.add_argument("--proxy", type=str, default=None, help="完整本地代理 URL（如 http://127.0.0.1:7890）")
    parser.add_argument("--no-proxy", type=str, default=DEFAULT_NO_PROXY, help=f"合并到 NO_PROXY 的条目（默认 {DEFAULT_NO_PROXY}）")
    parser.add_argument("--include-all-proxy", action="store_true", help="同时写入 ALL_PROXY（默认仅写 HTTP_PROXY 与 HTTPS_PROXY）")
    parser.add_argument("--allow-non-local", action="store_true", help="允许绑定非回环代理地址（默认拦截以防误绑）")
    parser.add_argument("--remove-path", action="append", default=[], help="可选：从 User PATH 中精确移除旧目录（可重复传入）")
    parser.add_argument("--backup-path", type=str, default=None, help="自定义备份 JSON 路径")
    parser.add_argument("--dry-run", action="store_true", help="仅预览变更，不修改注册表或备份")
    parser.add_argument("--skip-firewall", action="store_true", help="--status 时跳过防火墙规则查询")
    parser.add_argument("--target", choices=("auto", "agy", "python"), default="auto", help="--verify 目标（默认 auto）")
    parser.add_argument("--timeout", type=float, default=10.0, help="--verify 单项超时秒数")
    parser.add_argument("--program", type=str, default=None, help="--print-firewall-cmd 指定的程序路径（默认自动查 agy.exe）")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.apply:
            return cmd_apply(args)
        if args.restore:
            return cmd_restore(args)
        if args.verify:
            return cmd_verify(args)
        if args.print_firewall_cmd:
            return cmd_print_firewall_cmd(args)
        return cmd_status(args)
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
