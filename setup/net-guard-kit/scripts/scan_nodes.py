"""横向扫描代理策略组内各候选节点的 IP 纯净度、Claude/Cloudflare 边缘地区与延迟（纯标准库）。

安全与边界：
1. 仅通过本地 Clash REST API 临时切换指定 Selector 策略组（默认自动识别主选择组），
   无论成功、异常或中断，均在 finally 中 100% 恢复原有选中节点。
2. 严格脱敏：绝不打印任何 API secret、订阅链接、节点服务器地址或密码。
3. 纯测量工具：默认不修改磁盘上的 Clash 配置文件。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import fix_clash_dns_tun  # noqa: E402
import ip_purity  # noqa: E402

SKIP_DEFAULT_KEYWORDS: tuple[str, ...] = (
    "官网", "到期", "剩余", "流量", "禁止", "以下为", "-----", "direct", "reject",
    "国内", "广州", "武汉", "上海", "北京", "深圳", "杭州", "成都", "南京",
)
RESTRICTED_DEFAULT_KEYWORDS: tuple[str, ...] = ("香港", "hk", "hong kong", "澳门", "macau", "mo ", "中国", "大陆")
SUPPORTED_AI_REGIONS: set[str] = {
    "JP", "SG", "US", "TW", "KR", "GB", "DE", "FR", "NL", "FI", "SE", "CH", "CA", "AU", "NZ", "IE", "IT", "ES",
}


def should_skip_candidate(name: str, *, include_restricted: bool = False) -> bool:
    """过滤占位提示行、内置动作、国内中转与默认排除的受限地区节点。"""
    low = name.strip().lower()
    if not low or any(kw in low for kw in SKIP_DEFAULT_KEYWORDS):
        return True
    if not include_restricted and any(kw in low for kw in RESTRICTED_DEFAULT_KEYWORDS):
        return True
    return False


def rank_node_result(row: dict[str, Any]) -> tuple[int, int, int, int, int]:
    """给出可解释的排序键（越小越优）：可用/支持区/非受限owner/高分/低延迟。"""
    if not row.get("ok"):
        return (1, 1, 1, 0, 999999)
    cc = str(row.get("country") or "").upper()
    claude_cc = str(row.get("claude_loc") or "").upper()
    supported = (cc in SUPPORTED_AI_REGIONS) and (not claude_cc or claude_cc in SUPPORTED_AI_REGIONS)
    owner_bad = bool(row.get("owner_region_restricted"))
    score = int(row.get("score") if row.get("score") is not None else -1)
    ms = int(row.get("claude_ms") or 9999)
    # 排序：先按是否支持区、再按底层归属是否干净、再按评分降序、再按延迟升序
    return (0, 0 if supported else 1, 1 if owner_bad else 0, -score, ms)


def _probe_claude_trace(proxy_url: str, timeout: float = 7.0) -> dict[str, Any]:
    resp = ip_purity._http_get(
        "https://claude.ai/cdn-cgi/trace",
        proxy_url=proxy_url,
        headers={"User-Agent": "curl/8.0"},
        timeout=timeout,
    )
    if not resp.ok or not resp.body:
        return {"ok": False, "ms": round(resp.elapsed_ms, 1), "error": resp.error or f"HTTP {resp.status}"}
    kv = dict(line.split("=", 1) for line in resp.body.splitlines() if "=" in line)
    return {
        "ok": True,
        "ms": round(resp.elapsed_ms, 1),
        "ip": kv.get("ip", ""),
        "loc": str(kv.get("loc") or "").upper(),
        "colo": kv.get("colo", ""),
    }


def _find_default_group(proxies: dict[str, Any]) -> str:
    for preferred in ("🚀 节点选择", "PROXY", "Proxy", "节点选择", "GLOBAL"):
        info = proxies.get(preferred)
        if info and info.get("type") == "Selector":
            return preferred
    for name, info in proxies.items():
        if info.get("type") == "Selector" and name != "GLOBAL":
            return name
    return ""


def _read_proxy_port(clash_dir: Path, override: int | None) -> int:
    if override is not None:
        return override
    cfg = clash_dir / "config.yaml"
    if cfg.exists():
        for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if s.startswith("mixed-port:"):
                v = s.split(":", 1)[1].strip().strip("'\"")
                if v.isdigit():
                    return int(v)
    return 7890


def _switch_group(ctrl: str, secret: str, group: str, node: str) -> None:
    enc = urllib.parse.quote(group, safe="")
    fix_clash_dns_tun.api_call(ctrl, secret, f"/proxies/{enc}", method="PUT", payload={"name": node}, timeout=6.0)


def scan_nodes(
    *,
    clash_dir: Path,
    group_override: str | None = None,
    proxy_port_override: int | None = None,
    include_restricted: bool = False,
    only_names: list[str] | None = None,
    timeout: float = 8.0,
    settle_sec: float = 1.0,
) -> tuple[str, str, list[dict[str, Any]]]:
    ctrl, secret = fix_clash_dns_tun.read_controller_from_yaml(clash_dir / "config.yaml")
    if not ctrl or ctrl.rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
        raise RuntimeError("未找到本机 Clash external-controller")

    _, raw = fix_clash_dns_tun.api_call(ctrl, secret, "/proxies", timeout=6.0)
    proxies = json.loads(raw).get("proxies", {})
    group = group_override or _find_default_group(proxies)
    if not group or group not in proxies:
        raise RuntimeError(f"未找到可用 Selector 策略组: {group}")

    info = proxies[group]
    original_node = str(info.get("now") or "")
    all_opts = [str(x) for x in (info.get("all") or [])]

    if only_names:
        targets = [x for x in all_opts if x in set(only_names)]
    else:
        targets = [x for x in all_opts if not should_skip_candidate(x, include_restricted=include_restricted)]

    port = _read_proxy_port(clash_dir, proxy_port_override)
    proxy_url = f"http://127.0.0.1:{port}"
    results: list[dict[str, Any]] = []

    print(f"[信息] 策略组={group} | 原选节点={original_node} | 待测节点={len(targets)} 个（测完自动恢复）")
    try:
        for idx, node in enumerate(targets, 1):
            print(f"  [{idx}/{len(targets)}] 正在测试: {node} ...", flush=True)
            try:
                _switch_group(ctrl, secret, group, node)
                if settle_sec > 0:
                    time.sleep(settle_sec)
                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
                    f_claude = ex.submit(_probe_claude_trace, proxy_url, timeout)
                    f_purity = ex.submit(
                        ip_purity.evaluate_ip_purity,
                        None,
                        proxy_url=proxy_url,
                        timeout=timeout,
                        check_google_risk=True,
                        is_current_egress=True,
                    )
                    claude = f_claude.result()
                    rep = f_purity.result()

                # 若 Claude 边缘返回 IPv6 且不同于 IPv4，补充一次 IPv6 伴随评估
                c_ip = str(claude.get("ip") or "")
                v6_info: dict[str, Any] = {}
                if ":" in c_ip:
                    v6_info = ip_purity._evaluate_ipv6_companion(c_ip, proxy_url, timeout)
                owner_restricted = bool(rep.owner_region_restricted or v6_info.get("owner_region_restricted"))
                row = {
                    "node": node,
                    "ok": bool(rep.ok),
                    "ip": rep.target_ip,
                    "country": rep.country,
                    "city": rep.city,
                    "claude_loc": claude.get("loc", ""),
                    "claude_colo": claude.get("colo", ""),
                    "claude_ip": c_ip,
                    "claude_ms": claude.get("ms"),
                    "score": rep.score,
                    "grade": rep.grade,
                    "ip_type": rep.ip_type,
                    "native_status": rep.native_status,
                    "hosting": bool(rep.proxy_flags.get("hosting")),
                    "proxy_marked": list(rep.proxy_flags.get("marked_by") or []),
                    "risk": rep.proxycheck_risk,
                    "subnet_devices": rep.subnet_devices,
                    "dnsbl_listed": rep.dnsbl_listed,
                    "dynamic_ip_lists": rep.dynamic_ip_lists,
                    "google_blocked": bool(rep.google_risk.get("blocked")),
                    "abuse_country": rep.abuse_country,
                    "v6_abuse_country": v6_info.get("abuse_country", ""),
                    "v6_hosting": v6_info.get("hosting"),
                    "owner_region_restricted": owner_restricted,
                    "deductions": rep.deductions,
                    "error": rep.error or claude.get("error", ""),
                }
                results.append(row)
                print(
                    f"      -> {row['country'] or '-'} | Claude={row['claude_loc'] or '-'}({row['claude_ms'] or '-'}ms) "
                    f"| 分数={row['score']} | {row['ip_type']} | risk={row['risk']} | /24={row['subnet_devices']} "
                    f"| owner受限={owner_restricted} | 黑名单={len(row['dnsbl_listed'])} | 动态={len(row['dynamic_ip_lists'])}",
                    flush=True,
                )
            except Exception as exc:
                results.append({"node": node, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
                print(f"      -> [失败] {type(exc).__name__}: {exc}", flush=True)
    finally:
        if original_node:
            try:
                _switch_group(ctrl, secret, group, original_node)
                print(f"[恢复] 已将策略组 {group} 恢复至原选节点: {original_node}")
            except Exception as exc:
                print(f"[警告] 恢复原选节点 {original_node} 失败: {exc}")

    results.sort(key=rank_node_result)
    return group, original_node, results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="横向扫描 Clash 策略组各节点的 IP 纯净度与 Claude 边缘状态")
    parser.add_argument("--clash-dir", type=Path, default=Path.home() / ".config" / "clash")
    parser.add_argument("--group", default=None, help="目标 Selector 策略组（默认自动识别主选择组）")
    parser.add_argument("--proxy-port", type=int, default=None)
    parser.add_argument("--include-restricted", action="store_true", help="包含香港/澳门/大陆等默认跳过的节点")
    parser.add_argument("--only", nargs="*", default=None, help="仅扫描指定节点名称列表")
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument("--settle", type=float, default=1.0, help="切换节点后等待秒数")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    group, original, rows = scan_nodes(
        clash_dir=args.clash_dir,
        group_override=args.group,
        proxy_port_override=args.proxy_port,
        include_restricted=args.include_restricted,
        only_names=args.only,
        timeout=args.timeout,
        settle_sec=args.settle,
    )

    print("=" * 96)
    print(f"扫描排名汇总（策略组={group}, 原选={original}，越小越推荐）:")
    for i, r in enumerate(rows, 1):
        if not r.get("ok"):
            print(f"  {i:2d}. {r['node']:<14} | FAIL | {r.get('error', '')}")
            continue
        print(
            f"  {i:2d}. {r['node']:<14} | {r['score'] or 0:3d}分 | 出口={r['country'] or '-':<2} | Claude={r['claude_loc'] or '-':<2} "
            f"({str(r['claude_ms'] or '-'):>6}ms) | risk={str(r['risk'] if r['risk'] is not None else '-'):>2} "
            f"| /24={str(r['subnet_devices'] if r['subnet_devices'] is not None else '-'):>3} "
            f"| owner受限={'是' if r['owner_region_restricted'] else '否'} "
            f"| BL={len(r['dnsbl_listed'])} | 动态={len(r['dynamic_ip_lists'])} | G风控={'拦' if r['google_blocked'] else '通'}"
        )

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps({"group": group, "original": original, "results": rows}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"JSON 扫描结果已保存至: {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
