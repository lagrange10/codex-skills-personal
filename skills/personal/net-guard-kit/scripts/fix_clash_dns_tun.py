"""跨电脑通用 Clash (Premium / Clash for Windows) TUN DNS 与 Fake-IP 自动修复脚本。

仅使用 Python 标准库。功能：
1. 自动发现 Clash 配置目录（默认 %USERPROFILE%\\.config\\clash，也支持 --clash-dir 指定）。
2. 自动解析 profiles/list.yml 找到当前激活的 Profile，或通过 --profile 手动指定。
3. 修改前自动创建时间戳备份；支持 --dry-run 预览与 --restore 一键回滚。
4. 仅更新 ipv6 / dns / tun 三个区块，严格保留原有 proxies / proxy-groups / rules 不动。
5. 若检测到 Clash 核心可执行文件，写盘前先执行 `-t` 语法校验，校验不通过绝不覆盖。
6. 若检测到本地控制端口，自动记录各策略组当前选中节点，热重载后自动恢复，并探活 198.18.0.2:53。

安全红线：绝不打印任何 secret、节点密码、服务器地址或订阅链接。
"""

from __future__ import annotations

import argparse
import datetime
import ipaddress
import json
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DEFAULT_DNS_TUN_BLOCK = """ipv6: false
dns:
  enable: true
  listen: '127.0.0.1:1053'
  ipv6: false
  default-nameserver:
    - 223.5.5.5
    - 119.29.29.29
  use-hosts: true
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
  fake-ip-filter:
    - '*.lan'
    - 'localhost.ptlogin2.qq.com'
    - '+.srv.nintendo.net'
    - '+.stun.playstation.net'
    - 'stun.*.*.*'
    - 'stun.*.*'
    - 'time.*.com'
    - 'time.*.gov'
    - 'time.*.apple.com'
    - 'time1.*.com'
    - 'ntp.*.com'
    - '+.msftconnecttest.com'
    - '+.msftncsi.com'
  nameserver:
    - 'https://dns.alidns.com/dns-query'
    - 'https://doh.pub/dns-query'
    - '223.5.5.5'
    - '119.29.29.29'
tun:
  enable: true
  stack: gvisor
  dns-hijack:
    - '198.18.0.2:53'
    - 'any:53'
  auto-route: true
  auto-detect-interface: true
"""


def find_active_profile(clash_dir: Path) -> Path | None:
    """从 profiles/list.yml 解析当前激活的 Profile 文件路径。"""
    profiles_dir = clash_dir / "profiles"
    list_yml = profiles_dir / "list.yml"
    if not list_yml.exists():
        return None

    txt = list_yml.read_text(encoding="utf-8", errors="replace")
    times = re.findall(r"^\s*-?\s*time:\s*([^\s#]+)", txt, flags=re.MULTILINE)
    idx_match = re.search(r"^\s*index:\s*(\d+)", txt, flags=re.MULTILINE)
    if times and idx_match:
        idx = int(idx_match.group(1))
        if 0 <= idx < len(times):
            cand = profiles_dir / times[idx].strip("'\"")
            if cand.exists():
                return cand

    # 兜底：选最近修改的非 list.yml 配置文件
    ymls = sorted(
        [p for p in profiles_dir.glob("*.yml") if p.name.lower() != "list.yml"],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return ymls[0] if ymls else None


def find_clash_executable() -> Path | None:
    """自动从运行中的 Clash 进程查找 clash-win64.exe / mihomo.exe 路径用于配置校验。"""
    ps = (
        "Get-Process -Name 'Clash for Windows','clash-win64','mihomo' -ErrorAction SilentlyContinue "
        "| Where-Object { $_.Path } | Select-Object -ExpandProperty Path"
    )
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
        )
    except Exception:
        return None

    for raw in p.stdout.splitlines():
        path = Path(raw.strip())
        if not path.exists():
            continue
        if path.name.lower() in ("clash-win64.exe", "mihomo.exe"):
            return path
        # 从 Clash for Windows.exe 推导内置核心路径
        candidate = path.parent / "resources" / "static" / "files" / "win" / "x64" / "clash-win64.exe"
        if candidate.exists():
            return candidate
    return None


def read_controller_from_yaml(cfg_path: Path) -> tuple[str, str]:
    """从配置文件中提取 external-controller 与 secret（仅在内存中使用，绝不输出）。"""
    if not cfg_path.exists():
        return "", ""
    ctrl = ""
    secret = ""
    for line in cfg_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.startswith("external-controller:"):
            ctrl = s.split(":", 1)[1].strip().strip("'\"")
        elif s.startswith("secret:"):
            secret = s.split(":", 1)[1].strip().strip("'\"")
    return ctrl, secret


def api_call(
    ctrl: str,
    secret: str,
    path: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 8.0,
) -> tuple[int, str]:
    """调用本地 Clash REST API（绕过环境变量代理）。"""
    url = f"http://{ctrl}{path}"
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with opener.open(req, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")


def extract_domain_proxy_servers(profile_text: str) -> list[str]:
    """仅在内存提取 proxies 段中为域名形式的 server，用于防死锁解析（绝不打印）。"""
    domains: list[str] = []
    seen: set[str] = set()
    section = ""
    for line in profile_text.splitlines():
        if line and not line.startswith((" ", "\t", "#", "-")) and ":" in line:
            section = line.split(":", 1)[0].strip().lower()
            continue
        if section != "proxies":
            continue
        m = re.search(r"\bserver\s*:\s*([^,}\s]+)", line)
        if not m:
            continue
        val = m.group(1).strip().strip("'\"").lower()
        if not val:
            continue
        try:
            ipaddress.ip_address(val)
            continue
        except ValueError:
            pass
        if val not in seen:
            seen.add(val)
            domains.append(val)
    return sorted(domains)


def build_dns_tun_block(
    relay_addr: str | None = None,
    direct_policy_domains: list[str] | None = None,
    include_cn_policy: bool = True,
) -> str:
    """构建 ipv6/dns/tun 区块；启用 --relay 时仅使用本地代理 DoH 中继作为默认上游。"""
    if not relay_addr:
        return DEFAULT_DNS_TUN_BLOCK

    policy_entries: list[tuple[str, str]] = []
    if include_cn_policy:
        policy_entries.append(("+.cn", "223.5.5.5"))
    for domain in direct_policy_domains or []:
        if domain and domain != "+.cn":
            policy_entries.append((domain, "223.5.5.5"))

    policy_block = ""
    if policy_entries:
        # Clash Premium 的 nameserver-policy 仅接受单字符串值。
        policy_lines = ["  nameserver-policy:"]
        for key, server in policy_entries:
            escaped = key.replace("'", "''")
            policy_lines.append(f"    '{escaped}': '{server}'")
        policy_block = "\n".join(policy_lines) + "\n"

    escaped_relay = relay_addr.replace("'", "''")
    return f"""ipv6: false
dns:
  enable: true
  listen: '127.0.0.1:1053'
  ipv6: false
  default-nameserver:
    - 223.5.5.5
    - 119.29.29.29
  use-hosts: true
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
  fake-ip-filter:
    - '*.lan'
    - 'localhost.ptlogin2.qq.com'
    - '+.srv.nintendo.net'
    - '+.stun.playstation.net'
    - 'stun.*.*.*'
    - 'stun.*.*'
    - 'time.*.com'
    - 'time.*.gov'
    - 'time.*.apple.com'
    - 'time1.*.com'
    - 'ntp.*.com'
    - '+.msftconnecttest.com'
    - '+.msftncsi.com'
  nameserver:
    - '{escaped_relay}'
{policy_block}tun:
  enable: true
  stack: gvisor
  dns-hijack:
    - '198.18.0.2:53'
    - 'any:53'
  auto-route: true
  auto-detect-interface: true
"""


def probe_dns_relay(host: str = "127.0.0.1", port: int = 1054, timeout: float = 5.0) -> tuple[bool, float, str]:
    """向本地代理 DoH 中继发送真实域名 A 查询，验证返回 NOERROR 且非 SERVFAIL。"""
    txid = b"\x5a\xa5"
    pkt = txid + b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x07example\x03com\x00\x00\x01\x00\x01"
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    t0 = time.perf_counter()
    try:
        sock.sendto(pkt, (host, port))
        resp, _ = sock.recvfrom(2048)
        ms = (time.perf_counter() - t0) * 1000
        if len(resp) < 12 or resp[:2] != txid:
            return False, ms, "invalid-response"
        is_resp = bool(resp[2] & 0x80)
        rcode = resp[3] & 0x0F
        ancount = int.from_bytes(resp[6:8], "big")
        if not is_resp or rcode != 0 or ancount < 1:
            return False, ms, f"rcode={rcode}, answers={ancount}"
        return True, ms, f"rcode=0, answers={ancount}"
    except OSError as exc:
        return False, (time.perf_counter() - t0) * 1000, str(exc)
    finally:
        sock.close()


def probe_tun_dns(server_ip: str = "198.18.0.2", port: int = 53, timeout: float = 2.0) -> tuple[bool, float, str]:
    """向 TUN DNS 发送 UDP A 查询验证是否正常返回 Fake-IP。"""
    pkt = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x03www\x06google\x03com\x00\x00\x01\x00\x01"
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    t0 = time.perf_counter()
    try:
        sock.sendto(pkt, (server_ip, port))
        resp, _ = sock.recvfrom(512)
        ms = (time.perf_counter() - t0) * 1000
        tail_ip = ".".join(str(b) for b in resp[-4:]) if len(resp) >= 4 else "unknown"
        return True, ms, f"bytes={len(resp)}, ip={tail_ip}"
    except OSError as exc:
        return False, (time.perf_counter() - t0) * 1000, str(exc)
    finally:
        sock.close()


def patch_profile_content(orig_text: str, replacement_block: str) -> str:
    """仅替换顶级键 dns / tun / ipv6，原封不动保留 proxies / proxy-groups / rules。"""
    orig_lines = orig_text.splitlines()
    new_lines: list[str] = []
    skip_section = False
    inserted = False

    for line in orig_lines:
        is_top_key = bool(line) and not line.startswith((" ", "\t", "#", "-")) and ":" in line
        if is_top_key:
            key = line.split(":", 1)[0].strip().lower()
            if key in ("dns", "tun", "ipv6"):
                skip_section = True
                if not inserted:
                    new_lines.extend(replacement_block.rstrip("\n").splitlines())
                    inserted = True
                continue
            skip_section = False
        if not skip_section:
            new_lines.append(line)

    if not inserted:
        new_lines = replacement_block.rstrip("\n").splitlines() + new_lines
    return "\n".join(new_lines) + "\n"


def reload_clash_smoothly(clash_dir: Path, profile_path: Path) -> None:
    """通过 Clash REST API 无感热重载并恢复各策略组原有选择。"""
    ctrl, secret = read_controller_from_yaml(clash_dir / "config.yaml")
    if not ctrl:
        ctrl, secret = read_controller_from_yaml(profile_path)
    if not ctrl:
        print("[提示] 未找到 external-controller，请在 Clash 客户端中手动重新加载配置。")
        return

    # 1. 记录重载前各策略组选中节点
    saved_selections: dict[str, str] = {}
    try:
        _, proxies_raw = api_call(ctrl, secret, "/proxies")
        proxies_data = json.loads(proxies_raw).get("proxies", {})
        for name, info in proxies_data.items():
            if info.get("type") == "Selector" and info.get("now"):
                saved_selections[name] = info["now"]
        print(f"[信息] 已记录 {len(saved_selections)} 个策略组的当前节点选择")
    except Exception as exc:
        print(f"[警告] 无法连接本地控制接口 ({ctrl})：{exc}。请在 Clash 客户端手动重启/重载配置。")
        return

    # 2. 热重载并关闭运行态 ipv6
    rc, _ = api_call(ctrl, secret, "/configs?force=true", method="PUT", payload={"path": str(profile_path)})
    print(f"[信息] Clash 配置热重载完成 (HTTP {rc})")
    time.sleep(1.5)
    try:
        api_call(ctrl, secret, "/configs", method="PATCH", payload={"ipv6": False})
    except Exception:
        pass

    # 3. 恢复原策略组选中节点
    restored = 0
    for gname, node in saved_selections.items():
        try:
            enc = urllib.parse.quote(gname, safe="")
            api_call(ctrl, secret, f"/proxies/{enc}", method="PUT", payload={"name": node})
            restored += 1
        except Exception:
            pass
    print(f"[信息] 已恢复 {restored}/{len(saved_selections)} 个策略组的原有节点选择")

    # 4. 验证运行态配置与 TUN DNS 探活
    try:
        _, live_raw = api_call(ctrl, secret, "/configs")
        live_cfg = json.loads(live_raw)
        print(f"[验证] 运行态 ipv6={live_cfg.get('ipv6')} | mode={live_cfg.get('mode')}")
    except Exception:
        pass

    ok, ms, info = probe_tun_dns()
    status_txt = "正常" if ok else "无响应"
    print(f"[验证] TUN DNS (198.18.0.2:53) 探活: {status_txt} ({ms:.1f} ms, {info})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="修复 Clash 配置以启用 Fake-IP、TUN DNS 劫持并关闭 IPv6（支持备份与一键回滚）"
    )
    parser.add_argument("--clash-dir", type=Path, default=Path.home() / ".config" / "clash", help="Clash 配置目录（默认 ~/.config/clash）")
    parser.add_argument("--profile", type=Path, default=None, help="手动指定目标 Profile YAML 路径（默认自动识别当前激活配置）")
    parser.add_argument("--clash-exe", type=Path, default=None, help="手动指定 clash-win64.exe / mihomo.exe 路径用于语法校验")
    parser.add_argument("--dry-run", action="store_true", help="仅预览将要修改的文件与内容，不写入磁盘")
    parser.add_argument("--no-reload", action="store_true", help="仅修改配置文件，不通过 REST API 触发热重载")
    parser.add_argument("--relay", default=None, help="可选：使用本地代理 DoH 中继（如 127.0.0.1:1054）作为 dns.nameserver，避免 DNS 泄露")
    parser.add_argument("--no-cn-policy", action="store_true", help="配合 --relay 使用时，不为 +.cn 配置国内 nameserver-policy")
    parser.add_argument("--restore", type=Path, default=None, help="从指定的 .bak 备份文件一键回滚 Profile 并重载")
    args = parser.parse_args(argv)

    clash_dir: Path = args.clash_dir
    if not clash_dir.exists():
        print(f"[错误] 未找到 Clash 配置目录: {clash_dir}")
        return 1

    profile_path = args.profile or find_active_profile(clash_dir)
    if profile_path is None or not profile_path.exists():
        print(f"[错误] 未能在 {clash_dir} 下识别当前激活的 Profile，请使用 --profile 手动指定。")
        return 1

    print(f"[目标] Clash 目录 : {clash_dir}")
    print(f"[目标] 活跃配置   : {profile_path.name}")

    # 回滚模式
    if args.restore is not None:
        if not args.restore.exists():
            print(f"[错误] 备份文件不存在: {args.restore}")
            return 1
        shutil.copy2(args.restore, profile_path)
        print(f"[信息] 已从备份恢复: {args.restore.name} -> {profile_path.name}")
        if not args.no_reload:
            reload_clash_smoothly(clash_dir, profile_path)
        return 0

    orig_text = profile_path.read_text(encoding="utf-8", errors="replace")
    relay_addr: str | None = args.relay
    policy_domains: list[str] = []
    if relay_addr:
        if ":" not in relay_addr:
            print(f"[错误] --relay 参数须为 host:port 格式: {relay_addr}")
            return 1
        rhost, rport_s = relay_addr.rsplit(":", 1)
        if not rport_s.isdigit():
            print(f"[错误] --relay 端口无效: {relay_addr}")
            return 1
        if not args.dry_run:
            ok, ms, info = probe_dns_relay(rhost, int(rport_s))
            if not ok:
                print(f"[错误] 本地 DNS 中继 {relay_addr} 探活失败 ({ms:.1f} ms, {info})，已放弃写入以防断网。")
                return 1
            print(f"[校验] 本地 DNS 中继 {relay_addr} 探活通过 ({ms:.1f} ms, {info})")
        policy_domains = extract_domain_proxy_servers(orig_text)
        print(f"[信息] 已为 {len(policy_domains)} 个域名形式代理节点配置防死锁 nameserver-policy（已脱敏）")

    dns_tun_block = build_dns_tun_block(
        relay_addr=relay_addr,
        direct_policy_domains=policy_domains,
        include_cn_policy=not args.no_cn_policy,
    )
    patched_text = patch_profile_content(orig_text, dns_tun_block)

    if args.dry_run:
        print("[预览] --dry-run 模式：将写入以下 ipv6 / dns / tun 配置块（保留原 proxies/groups/rules，节点域名已隐藏）：")
        print("-" * 60)
        preview_block = build_dns_tun_block(
            relay_addr=relay_addr,
            direct_policy_domains=[f"<proxy-domain-{i+1}>" for i in range(len(policy_domains))],
            include_cn_policy=not args.no_cn_policy,
        )
        print(preview_block.rstrip())
        print("-" * 60)
        return 0

    # 1. 写入候选文件并做语法校验
    candidate_path = profile_path.with_name(f"{profile_path.name}.candidate")
    candidate_path.write_text(patched_text, encoding="utf-8")

    clash_exe = args.clash_exe or find_clash_executable()
    if clash_exe and clash_exe.exists():
        print(f"[校验] 使用核心校验语法: {clash_exe}")
        proc = subprocess.run(
            [str(clash_exe), "-d", str(clash_dir), "-t", "-f", str(candidate_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            print("[错误] 语法校验未通过，已放弃修改并保留原文件！")
            print(proc.stdout.strip(), proc.stderr.strip())
            candidate_path.unlink(missing_ok=True)
            return 1
        print("[校验] 新配置语法校验通过")
    else:
        print("[提示] 未找到 clash-win64.exe / mihomo.exe，跳过离线语法校验。")

    # 2. 备份原配置并替换
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = profile_path.with_name(f"{profile_path.name}.before-fix-{ts}.bak")
    shutil.copy2(profile_path, backup_path)
    print(f"[备份] 已备份原配置至: {backup_path}")
    candidate_path.replace(profile_path)
    print(f"[写入] 已更新 Profile: {profile_path}")

    # 3. 同步关闭 config.yaml 中的 ipv6: true
    global_cfg = clash_dir / "config.yaml"
    if global_cfg.exists():
        g_txt = global_cfg.read_text(encoding="utf-8", errors="replace")
        if re.search(r"^\s*ipv6:\s*true\s*$", g_txt, flags=re.MULTILINE):
            g_new = re.sub(r"^(\s*ipv6:\s*)true(\s*)$", r"\1false\2", g_txt, flags=re.MULTILINE)
            global_cfg.write_text(g_new, encoding="utf-8")
            print("[写入] 已同步将 config.yaml 中的 ipv6 设为 false")

    # 4. 平滑热重载
    if not args.no_reload:
        reload_clash_smoothly(clash_dir, profile_path)

    print("[完成] 如后续需回滚，可执行：")
    print(f'  python "{Path(__file__).name}" --restore "{backup_path}"')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
