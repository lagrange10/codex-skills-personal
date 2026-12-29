"""数据驱动的 Clash 应用/游戏三层直连引擎（纯 Python 3.10+ 标准库）。

核心能力：
1. 将“三层直连引擎”与“应用/游戏规则数据（direct_apps.json / --registry 扩展）”解耦，
   新增国内游戏或应用仅需追加 JSON 数据，无需改动引擎代码。
2. 三层直连闭环：
   - 第 1 层 rules: 写入按模板 ID 隔离的幂等托管块
     `# net-guard-direct-app:<app_id>-start` ... `# net-guard-direct-app:<app_id>-end`，
     精准插入 `# net-guard-google-end` 之后（若不存在则插在普通规则/RULE-SET/GEOIP 之前），
     绝不覆盖防送中的 DoH / Claude / Google 规则；
   - 第 2 层 dns.fake-ip-filter: 合并模板域名，避免长连接/语音/登录域被解析为 198.18.x.x；
   - 第 3 层 dns.nameserver-policy: 同步模板域名走国内 DNS（223.5.5.5），且在复用
     fix_clash_dns_tun.py / startup_dns_guard.py 重新生成 dns/tun 区块时 100% 完整保留。
3. Fail-Closed 安全护栏：拒绝任何海外敏感域名（Google/OpenAI/Claude/Anthropic/GitHub/
   Cloudflare/Riot 国际服等）、宽泛通配符（*）以及跨区共用进程（如 RiotClientServices.exe）。
4. 严格复用 fix_clash_dns_tun.py 的 Profile 定位、语法校验（-t）、备份回滚与平滑热重载，
   绝不泄露 proxies、订阅链接、节点域名或 secret。
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from fix_clash_dns_tun import (  # noqa: E402
    CN_DIRECT_DNS,
    DEFAULT_FAKE_IP_FILTERS,
    _is_safe_cn_policy_key,
    _is_safe_custom_fake_ip_filter,
    _normalize_domain,
    _strip_yaml_scalar,
    _top_sections,
    build_cn_direct_policy_keys,
    build_dns_tun_block,
    extract_custom_fake_ip_filters,
    extract_domain_proxy_servers,
    find_active_profile,
    find_clash_executable,
    patch_profile_content,
    probe_dns_relay,
    reload_clash_smoothly,
)

DEFAULT_REGISTRY_PATH = Path(__file__).resolve().with_name("direct_apps.json")
GOOGLE_END_MARKER = "# net-guard-google-end"

_APP_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_MANAGED_START_RE = re.compile(r"^#\s*net-guard-direct-app:([a-z0-9][a-z0-9_-]{0,63})-start\s*$")
_MANAGED_END_RE = re.compile(r"^#\s*net-guard-direct-app:([a-z0-9][a-z0-9_-]{0,63})-end\s*$")
_FORBIDDEN_PROC_CHARS = set("/\\,*?'\"\r\n\t;")

# 国际服 / 跨区敏感域名保护名单（Fail-Closed，补充 fix_clash_dns_tun 的海外敏感名单）
PROTECTED_INTL_DOMAINS: tuple[str, ...] = (
    "riotgames.com",
    "riotcdn.net",
    "playvalorant.com",
    "pvp.net",
    "valorant.com",
)

# 跨区共用或反作弊进程保护名单（如国服 LOL 与国际服 VALORANT 共用 RiotClientServices.exe）
PROTECTED_INTL_PROCESSES: tuple[str, ...] = (
    "riotclientservices.exe",
    "riotclientux.exe",
    "riotclientuxrender.exe",
    "riotclientcrashhandler.exe",
    "vgc.exe",
    "vgtray.exe",
)


def block_start_marker(app_id: str) -> str:
    return f"# net-guard-direct-app:{app_id}-start"


def block_end_marker(app_id: str) -> str:
    return f"# net-guard-direct-app:{app_id}-end"


@dataclass(frozen=True)
class DirectAppTemplate:
    id: str
    name: str
    description: str
    processes: tuple[str, ...]
    domains: tuple[str, ...]
    fake_ip_filter: tuple[str, ...]
    category: str = "app-cn"
    isolation_note: str = ""
    excluded_processes: tuple[str, ...] = ()
    excluded_domains: tuple[str, ...] = ()
    source: str = ""


# ---------------------------------------------------------------------------
# Fail-Closed 安全校验
# ---------------------------------------------------------------------------

def _matches_domain_suffix(domain: str, suffix: str) -> bool:
    d = domain.lower()
    s = suffix.lower().lstrip("+*.")
    return bool(s) and (d == s or d.endswith("." + s))


def is_safe_direct_domain(domain: str, extra_excluded: set[str] | None = None) -> bool:
    """校验国内直连域名：拒绝非法格式、宽泛通配、海外敏感域名与国际服域名。"""
    norm = _normalize_domain(domain)
    if norm is None:
        return False
    if not _is_safe_cn_policy_key(norm):
        return False
    if any(_matches_domain_suffix(norm, bad) for bad in PROTECTED_INTL_DOMAINS):
        return False
    if extra_excluded and any(_matches_domain_suffix(norm, bad) for bad in extra_excluded):
        return False
    return True


def is_safe_direct_fake_ip_filter(entry: str, extra_excluded: set[str] | None = None) -> bool:
    """校验直连模板的 fake-ip-filter 条目（Fail-Closed）。"""
    cleaned = entry.strip().strip("'\"")
    if not cleaned:
        return False
    if not _is_safe_custom_fake_ip_filter(cleaned):
        return False
    low = cleaned.lower()
    if low.startswith("+."):
        core = low[2:]
    elif low.startswith("*."):
        core = low[2:]
    elif low.startswith("."):
        core = low[1:]
    else:
        core = low
    return is_safe_direct_domain(core, extra_excluded=extra_excluded)


def is_safe_direct_process(proc: str, extra_excluded: set[str] | None = None) -> bool:
    """校验 PROCESS-NAME 进程名：拒绝非法字符与跨区共用国际服进程。"""
    cleaned = proc.strip()
    if not cleaned or any(ch in _FORBIDDEN_PROC_CHARS for ch in cleaned):
        return False
    low = cleaned.lower()
    if low in PROTECTED_INTL_PROCESSES:
        return False
    if extra_excluded and low in {p.lower() for p in extra_excluded}:
        return False
    return True


def validate_app_template(app: DirectAppTemplate) -> None:
    """对单条模板执行 Fail-Closed 全量校验，任一违规立即抛出 ValueError。"""
    if not _APP_ID_RE.match(app.id):
        raise ValueError(f"非法模板 ID（须匹配 {_APP_ID_RE.pattern}）: {app.id!r}")
    if not app.processes and not app.domains:
        raise ValueError(f"模板 {app.id!r} 至少需要声明一个 process 或 domain")

    excl_procs = {p.strip().lower() for p in app.excluded_processes if p.strip()}
    excl_domains = {d.strip().lower().lstrip("+*.") for d in app.excluded_domains if d.strip()}

    for proc in app.processes:
        if not is_safe_direct_process(proc, extra_excluded=excl_procs):
            raise ValueError(f"模板 {app.id!r} 包含受保护或非法的进程名（Fail-Closed 拒绝）: {proc!r}")

    for dom in app.domains:
        if not is_safe_direct_domain(dom, extra_excluded=excl_domains):
            raise ValueError(f"模板 {app.id!r} 包含海外敏感/国际服/非法域名（Fail-Closed 拒绝）: {dom!r}")

    for flt in app.fake_ip_filter:
        if not is_safe_direct_fake_ip_filter(flt, extra_excluded=excl_domains):
            raise ValueError(
                f"模板 {app.id!r} 包含不安全的 fake-ip-filter 条目（敏感/宽泛/非法，Fail-Closed 拒绝）: {flt!r}"
            )


# ---------------------------------------------------------------------------
# 数据驱动模板库加载
# ---------------------------------------------------------------------------

def _as_str_tuple(raw: Any, field: str, app_id: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise ValueError(f"模板 {app_id!r} 字段 {field!r} 必须为字符串数组")
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        cleaned = item.strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            result.append(cleaned)
    return tuple(result)


def _load_single_registry_file(path: Path) -> list[DirectAppTemplate]:
    if not path.exists():
        raise FileNotFoundError(f"模板库文件不存在: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("apps"), list):
        raise ValueError(f"模板库 {path} 格式无效：顶层必须包含 'apps' 数组")
    templates: list[DirectAppTemplate] = []
    for idx, item in enumerate(data["apps"]):
        if not isinstance(item, dict):
            raise ValueError(f"模板库 {path} 第 {idx} 项不是对象")
        app_id = str(item.get("id", "")).strip()
        name = str(item.get("name", app_id)).strip() or app_id
        desc = str(item.get("description", "")).strip()
        category = str(item.get("category", "app-cn")).strip() or "app-cn"
        iso_note = str(item.get("isolation_note", "")).strip()
        tpl = DirectAppTemplate(
            id=app_id,
            name=name,
            description=desc,
            category=category,
            isolation_note=iso_note,
            processes=_as_str_tuple(item.get("processes"), "processes", app_id),
            domains=_as_str_tuple(item.get("domains"), "domains", app_id),
            fake_ip_filter=_as_str_tuple(item.get("fake_ip_filter"), "fake_ip_filter", app_id),
            excluded_processes=_as_str_tuple(item.get("excluded_processes"), "excluded_processes", app_id),
            excluded_domains=_as_str_tuple(item.get("excluded_domains"), "excluded_domains", app_id),
            source=str(path.name),
        )
        validate_app_template(tpl)
        templates.append(tpl)
    return templates


def load_registry(
    extra_registries: list[Path] | None = None,
    builtin_path: Path = DEFAULT_REGISTRY_PATH,
    include_builtin: bool = True,
) -> dict[str, DirectAppTemplate]:
    """加载内置与可选外部 JSON 模板库；后加载的同 ID 模板可覆盖内置条目。"""
    registry: dict[str, DirectAppTemplate] = {}
    files: list[Path] = []
    if include_builtin:
        files.append(builtin_path)
    if extra_registries:
        files.extend(extra_registries)
    for path in files:
        for tpl in _load_single_registry_file(path):
            registry[tpl.id] = tpl
    return registry


# ---------------------------------------------------------------------------
# Profile 只读解析与状态检查
# ---------------------------------------------------------------------------

def _find_top_section_bounds(lines: list[str], target_section: str) -> tuple[int, int] | None:
    """定位顶级键（如 rules / dns）的行范围 [header_idx, end_idx)。"""
    target_low = target_section.lower()
    start: int | None = None
    for idx, line in enumerate(lines):
        if line and not line.startswith((" ", "\t", "#", "-")) and ":" in line:
            key = line.split(":", 1)[0].strip().lower()
            if start is None:
                if key == target_low:
                    start = idx
            else:
                return start, idx
    if start is not None:
        return start, len(lines)
    return None


def detect_existing_relay(profile_text: str) -> str | None:
    """从原 Profile 的 dns.nameserver 自动检测本地代理 DoH 中继地址（如 127.0.0.1:1054）。"""
    in_ns = False
    ns_indent = -1
    for section, line in _top_sections(profile_text):
        if section != "dns":
            in_ns = False
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if not in_ns:
            if stripped == "nameserver:":
                in_ns = True
                ns_indent = indent
            continue
        if stripped.startswith("-") and indent >= ns_indent:
            val = _strip_yaml_scalar(stripped[1:])
            m = re.fullmatch(r"(127\.0\.0\.1|localhost):(\d{1,5})", val, flags=re.IGNORECASE)
            if m:
                port = int(m.group(2))
                if 1 <= port <= 65535:
                    return f"{m.group(1)}:{port}"
            continue
        if indent <= ns_indent:
            in_ns = False
    return None


def extract_managed_app_ids(profile_text: str) -> list[str]:
    """提取 rules 段中所有已安装的托管直连模板 ID（保持出现顺序）。"""
    ids: list[str] = []
    seen: set[str] = set()
    for section, line in _top_sections(profile_text):
        if section != "rules":
            continue
        m = _MANAGED_START_RE.match(line.strip())
        if m:
            app_id = m.group(1)
            if app_id not in seen:
                seen.add(app_id)
                ids.append(app_id)
    return ids


def extract_managed_block_domains(profile_text: str, app_id: str) -> list[str]:
    """从指定 app_id 的托管规则块中提取 DOMAIN-SUFFIX 域名（用于移除未注册模板时的清理兜底）。"""
    start_m = block_start_marker(app_id)
    end_m = block_end_marker(app_id)
    inside = False
    domains: list[str] = []
    for section, line in _top_sections(profile_text):
        if section != "rules":
            continue
        s = line.strip()
        if s == start_m:
            inside = True
            continue
        if s == end_m:
            inside = False
            continue
        if inside and s.startswith("-"):
            parts = [p.strip() for p in _strip_yaml_scalar(s[1:]).split(",")]
            if len(parts) >= 3 and parts[0].upper() == "DOMAIN-SUFFIX" and parts[2].upper() == "DIRECT":
                d = _normalize_domain(parts[1])
                if d:
                    domains.append(d)
    return domains


def extract_all_fake_ip_filters(profile_text: str) -> list[str]:
    """提取 dns.fake-ip-filter 中的全部条目（含默认与自定义）。"""
    items: list[str] = []
    seen: set[str] = set()
    in_filter = False
    filter_indent = -1
    for section, line in _top_sections(profile_text):
        if section != "dns":
            in_filter = False
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if not in_filter:
            if stripped == "fake-ip-filter:":
                in_filter = True
                filter_indent = indent
            continue
        if stripped.startswith("-") and indent >= filter_indent:
            val = _strip_yaml_scalar(stripped[1:])
            if val and val.lower() not in seen:
                seen.add(val.lower())
                items.append(val)
            continue
        if indent <= filter_indent:
            in_filter = False
    return items


def extract_nameserver_policy(profile_text: str) -> dict[str, str]:
    """提取 dns.nameserver-policy 映射（仅供内存状态核验与局部补丁，绝不原样打印防泄露节点域）。"""
    policy: dict[str, str] = {}
    in_policy = False
    policy_indent = -1
    for section, line in _top_sections(profile_text):
        if section != "dns":
            in_policy = False
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if not in_policy:
            if stripped == "nameserver-policy:":
                in_policy = True
                policy_indent = indent
            continue
        if indent <= policy_indent:
            in_policy = False
            continue
        # 解析形如 "'key': 'server'" 或 "key: server"
        m = re.match(r"^('(?:[^']|'')*'|\"[^\"]*\"|[^:]+?)\s*:\s*(.+?)\s*$", stripped)
        if m:
            k = _strip_yaml_scalar(m.group(1))
            v = _strip_yaml_scalar(m.group(2))
            if k:
                policy[k] = v
    return policy


def _is_direct_dns_server(server: str) -> bool:
    """判定 nameserver-policy 指向是否为国内直连 DNS（而非本地代理中继）。"""
    s = server.strip().lower()
    if not s:
        return False
    if s.startswith(("127.0.0.1:", "localhost:")):
        return False
    return True


def find_policy_coverage(domain: str, policy_map: dict[str, str]) -> str | None:
    """检查域名是否被 nameserver-policy 中指向国内 DNS 的精确键或父级 '+.' 后缀覆盖。"""
    norm = _normalize_domain(domain)
    if not norm:
        return None
    lower_map = {k.lower(): (k, v) for k, v in policy_map.items()}
    # 1. 优先精确键或直接后缀键
    for cand in (f"+.{norm}", norm):
        if cand in lower_map and _is_direct_dns_server(lower_map[cand][1]):
            return lower_map[cand][0]
    # 2. 检查各级父后缀 '+.parent'（如 lol.qq.com -> +.qq.com，wegame.com.cn -> +.cn）
    parts = norm.split(".")
    for i in range(1, len(parts)):
        parent_key = "+." + ".".join(parts[i:])
        if parent_key in lower_map and _is_direct_dns_server(lower_map[parent_key][1]):
            return lower_map[parent_key][0]
    return None


def _extract_rules_entries(profile_text: str) -> tuple[set[str], set[str], bool]:
    """提取 rules 中所有直连 PROCESS-NAME 与 DOMAIN-SUFFIX（小写），并检查是否含 google-end 标记。"""
    direct_procs: set[str] = set()
    direct_domains: set[str] = set()
    has_google_end = False
    for section, line in _top_sections(profile_text):
        if section != "rules":
            continue
        s = line.strip()
        if s == GOOGLE_END_MARKER:
            has_google_end = True
            continue
        if not s.startswith("-"):
            continue
        parts = [p.strip() for p in _strip_yaml_scalar(s[1:]).split(",")]
        if len(parts) < 3 or parts[2].upper() != "DIRECT":
            continue
        rt = parts[0].upper()
        if rt == "PROCESS-NAME":
            direct_procs.add(parts[1].lower())
        elif rt == "DOMAIN-SUFFIX":
            d = _normalize_domain(parts[1])
            if d:
                direct_domains.add(d)
    return direct_procs, direct_domains, has_google_end


def _is_block_after_google_end(profile_text: str, app_id: str) -> bool | None:
    """检查托管块是否位于 # net-guard-google-end 之后（无 google-end 标记时返回 None）。"""
    google_idx: int | None = None
    block_idx: int | None = None
    start_m = block_start_marker(app_id)
    for idx, (section, line) in enumerate(_top_sections(profile_text)):
        if section != "rules":
            continue
        s = line.strip()
        if s == GOOGLE_END_MARKER:
            google_idx = idx
        elif s == start_m:
            block_idx = idx
    if google_idx is None:
        return None
    if block_idx is None:
        return False
    return block_idx > google_idx


def inspect_app_status(profile_text: str, template: DirectAppTemplate) -> dict[str, Any]:
    """只读检查指定模板在 Profile 中的三层直连闭环完整度。"""
    managed_ids = set(extract_managed_app_ids(profile_text))
    managed_present = template.id in managed_ids
    direct_procs, direct_domains, _ = _extract_rules_entries(profile_text)
    after_google_end = _is_block_after_google_end(profile_text, template.id)

    procs_present = [p for p in template.processes if p.lower() in direct_procs]
    procs_missing = [p for p in template.processes if p.lower() not in direct_procs]
    doms_present = [d for d in template.domains if (_normalize_domain(d) or "") in direct_domains]
    doms_missing = [d for d in template.domains if (_normalize_domain(d) or "") not in direct_domains]

    all_filters_lower = {f.lower() for f in extract_all_fake_ip_filters(profile_text)}
    filters_present = [f for f in template.fake_ip_filter if f.lower() in all_filters_lower]
    filters_missing = [f for f in template.fake_ip_filter if f.lower() not in all_filters_lower]

    relay_addr = detect_existing_relay(profile_text)
    policy_map = extract_nameserver_policy(profile_text)
    policy_covered: dict[str, str] = {}
    policy_missing: list[str] = []
    for d in template.domains:
        cov = find_policy_coverage(d, policy_map)
        if cov is not None:
            policy_covered[d] = cov
        else:
            policy_missing.append(d)

    rules_ok = managed_present and not procs_missing and not doms_missing and (after_google_end is not False)
    filter_ok = not filters_missing
    # 若使用 relay，则 nameserver-policy 必须全部覆盖；非 relay 默认国内上游也建议显式写入 policy，均按 policy_missing 严格评估
    policy_ok = not policy_missing

    return {
        "id": template.id,
        "name": template.name,
        "managed_block": managed_present,
        "after_google_end": after_google_end,
        "relay_detected": relay_addr,
        "rules": {
            "ok": rules_ok,
            "processes_present": procs_present,
            "processes_missing": procs_missing,
            "domains_present": doms_present,
            "domains_missing": doms_missing,
        },
        "fake_ip_filter": {
            "ok": filter_ok,
            "present": filters_present,
            "missing": filters_missing,
        },
        "nameserver_policy": {
            "ok": policy_ok,
            "covered": policy_covered,
            "missing": policy_missing,
        },
        "complete": rules_ok and filter_ok and policy_ok,
    }


# ---------------------------------------------------------------------------
# 核心三层转换引擎（纯文本转换，无副作用）
# ---------------------------------------------------------------------------

def render_app_rule_block(template: DirectAppTemplate, indent: str = "  ") -> list[str]:
    """渲染指定模板的 rules 托管块。"""
    validate_app_template(template)
    lines = [f"{indent}{block_start_marker(template.id)}"]
    for proc in template.processes:
        lines.append(f"{indent}- 'PROCESS-NAME,{proc},DIRECT'")
    for dom in template.domains:
        norm = _normalize_domain(dom)
        assert norm is not None
        lines.append(f"{indent}- 'DOMAIN-SUFFIX,{norm},DIRECT'")
    lines.append(f"{indent}{block_end_marker(template.id)}")
    return lines


def _detect_rules_indent(rules_lines: list[str]) -> str:
    """优先继承 # net-guard-google-end 或首条规则行缩进，默认 2 空格。"""
    for line in rules_lines:
        if line.strip() == GOOGLE_END_MARKER:
            return line[: len(line) - len(line.lstrip(" "))]
    for line in rules_lines:
        s = line.strip()
        if s.startswith("-"):
            return line[: len(line) - len(line.lstrip(" "))]
    return "  "


def upsert_app_rules(profile_text: str, template: DirectAppTemplate) -> str:
    """在 rules 段幂等插入或原地更新模板托管块，严格位于 # net-guard-google-end 之后。"""
    validate_app_template(template)
    lines = profile_text.splitlines()
    bounds = _find_top_section_bounds(lines, "rules")
    if bounds is None:
        raise ValueError("Profile 中未找到顶级 'rules:' 段，无法写入直连规则")
    header_idx, end_idx = bounds
    body = lines[header_idx + 1 : end_idx]

    start_m = block_start_marker(template.id)
    end_m = block_end_marker(template.id)
    start_positions = [i for i, ln in enumerate(body) if ln.strip() == start_m]
    end_positions = [i for i, ln in enumerate(body) if ln.strip() == end_m]

    if start_positions or end_positions:
        if len(start_positions) != 1 or len(end_positions) != 1 or start_positions[0] >= end_positions[0]:
            raise ValueError(f"托管块 {template.id!r} 起止标记配对异常，已中止修改")
        existing_indent = body[start_positions[0]][: len(body[start_positions[0]]) - len(body[start_positions[0]].lstrip(" "))]
        block = render_app_rule_block(template, indent=existing_indent or "  ")
        new_body = body[: start_positions[0]] + block + body[end_positions[0] + 1 :]
    else:
        indent = _detect_rules_indent(body)
        block = render_app_rule_block(template, indent=indent)

        # 插入点优先级：
        # 1) 若已有其他 net-guard-direct-app 托管块，紧插在最后一个直连托管块之后；
        # 2) 否则若存在 # net-guard-google-end，紧插在它之后；
        # 3) 否则插在第一条普通规则（- 开头）之前（若 rules 为空则直接写入）。
        last_direct_end: int | None = None
        google_end: int | None = None
        first_rule: int | None = None
        for i, ln in enumerate(body):
            s = ln.strip()
            if _MANAGED_END_RE.match(s):
                last_direct_end = i
            elif s == GOOGLE_END_MARKER:
                google_end = i
            elif first_rule is None and s.startswith("-"):
                first_rule = i

        if last_direct_end is not None:
            insert_at = last_direct_end + 1
        elif google_end is not None:
            insert_at = google_end + 1
        elif first_rule is not None:
            insert_at = first_rule
        else:
            insert_at = len(body)

        new_body = body[:insert_at] + block + body[insert_at:]

    rebuilt = lines[: header_idx + 1] + new_body + lines[end_idx:]
    return "\n".join(rebuilt) + "\n"


def remove_app_rules(profile_text: str, app_id: str) -> str:
    """从 rules 段幂等移除指定 app_id 的托管规则块。"""
    if not _APP_ID_RE.match(app_id):
        raise ValueError(f"非法模板 ID: {app_id!r}")
    lines = profile_text.splitlines()
    bounds = _find_top_section_bounds(lines, "rules")
    if bounds is None:
        return profile_text
    header_idx, end_idx = bounds
    body = lines[header_idx + 1 : end_idx]

    start_m = block_start_marker(app_id)
    end_m = block_end_marker(app_id)
    start_positions = [i for i, ln in enumerate(body) if ln.strip() == start_m]
    end_positions = [i for i, ln in enumerate(body) if ln.strip() == end_m]
    if not start_positions and not end_positions:
        return profile_text
    if len(start_positions) != 1 or len(end_positions) != 1 or start_positions[0] >= end_positions[0]:
        raise ValueError(f"托管块 {app_id!r} 起止标记配对异常，无法安全移除")

    new_body = body[: start_positions[0]] + body[end_positions[0] + 1 :]
    rebuilt = lines[: header_idx + 1] + new_body + lines[end_idx:]
    return "\n".join(rebuilt) + "\n"


def _patch_dns_section_in_place(
    profile_text: str,
    target_custom_filters: list[str],
    add_policy_domains: list[str] | None = None,
    remove_policy_domains: list[str] | None = None,
) -> str:
    """无 relay 模式下精准原地更新 dns.fake-ip-filter 与 dns.nameserver-policy，保留原 dns 其他字段。"""
    bad_filters = [f for f in target_custom_filters if not _is_safe_custom_fake_ip_filter(f)]
    if bad_filters:
        raise ValueError(f"拒绝写入 {len(bad_filters)} 个不安全的 fake-ip-filter 条目")

    text = profile_text
    lines = text.splitlines()
    bounds = _find_top_section_bounds(lines, "dns")
    if bounds is None:
        base_block = build_dns_tun_block(relay_addr=None, extra_fake_ip_filters=target_custom_filters)
        text = patch_profile_content(text, base_block)
        lines = text.splitlines()
        bounds = _find_top_section_bounds(lines, "dns")
        assert bounds is not None

    header_idx, end_idx = bounds
    dns_body = lines[header_idx + 1 : end_idx]

    # 检测 dns 子键缩进（默认 2 空格）
    child_indent = "  "
    for ln in dns_body:
        s = ln.strip()
        if s and not s.startswith("#") and not s.startswith("-") and ":" in s:
            child_indent = ln[: len(ln) - len(ln.lstrip(" "))]
            break
    item_indent = child_indent + "  "

    # 1. 重建 fake-ip-filter 块
    all_filters: list[str] = list(DEFAULT_FAKE_IP_FILTERS)
    seen_f = {x.lower() for x in all_filters}
    for entry in target_custom_filters:
        cleaned = entry.strip().strip("'\"")
        if cleaned and cleaned.lower() not in seen_f:
            seen_f.add(cleaned.lower())
            all_filters.append(cleaned)
    filter_block = [f"{child_indent}fake-ip-filter:"] + [
        f"{item_indent}- '{item.replace(chr(39), chr(39) * 2)}'" for item in all_filters
    ]

    def _find_subkey_span(body_lines: list[str], subkey: str) -> tuple[int, int] | None:
        key_idx: int | None = None
        key_indent = -1
        for i, ln in enumerate(body_lines):
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            ind = len(ln) - len(ln.lstrip(" "))
            if key_idx is None:
                if s == f"{subkey}:":
                    key_idx = i
                    key_indent = ind
            else:
                if ind <= key_indent and not s.startswith("-"):
                    return key_idx, i
        if key_idx is not None:
            return key_idx, len(body_lines)
        return None

    fspan = _find_subkey_span(dns_body, "fake-ip-filter")
    if fspan is not None:
        dns_body = dns_body[: fspan[0]] + filter_block + dns_body[fspan[1] :]
    else:
        dns_body = dns_body + filter_block

    # 2. 更新 nameserver-policy 块（保留所有非目标条目，支持新增与精确移除）
    existing_policy = extract_nameserver_policy("\n".join(lines[: header_idx + 1] + dns_body + lines[end_idx:]) + "\n")
    pspan = _find_subkey_span(dns_body, "nameserver-policy")

    remove_keys_lower: set[str] = set()
    for d in remove_policy_domains or []:
        norm = _normalize_domain(d)
        if norm:
            remove_keys_lower.add(f"+.{norm}")
            remove_keys_lower.add(norm)

    keys_to_add: list[str] = []
    for d in add_policy_domains or []:
        norm = _normalize_domain(d)
        if not norm:
            continue
        if not is_safe_direct_domain(norm):
            raise ValueError(f"拒绝写入不安全的 nameserver-policy 域名: {d!r}")
        if find_policy_coverage(norm, existing_policy) is None:
            key = f"+.{norm}"
            if key not in keys_to_add:
                keys_to_add.append(key)

    if pspan is not None:
        p_header = dns_body[pspan[0]]
        p_entries = dns_body[pspan[0] + 1 : pspan[1]]
        kept_entries: list[str] = []
        existing_lower: set[str] = set()
        for ln in p_entries:
            s = ln.strip()
            if not s or s.startswith("#"):
                kept_entries.append(ln)
                continue
            m = re.match(r"^('(?:[^']|'')*'|\"[^\"]*\"|[^:]+?)\s*:\s*(.+?)\s*$", s)
            if m:
                k = _strip_yaml_scalar(m.group(1))
                if k.lower() in remove_keys_lower:
                    continue
                existing_lower.add(k.lower())
            kept_entries.append(ln)
        for key in keys_to_add:
            if key.lower() not in existing_lower:
                escaped = key.replace("'", "''")
                kept_entries.append(f"{item_indent}'{escaped}': '{CN_DIRECT_DNS}'")
                existing_lower.add(key.lower())
        if any(ln.strip() and not ln.strip().startswith("#") for ln in kept_entries):
            new_p_block = [p_header] + kept_entries
        else:
            new_p_block = []
        dns_body = dns_body[: pspan[0]] + new_p_block + dns_body[pspan[1] :]
    elif keys_to_add:
        new_p_block = [f"{child_indent}nameserver-policy:"] + [
            f"{item_indent}'{key.replace(chr(39), chr(39) * 2)}': '{CN_DIRECT_DNS}'" for key in keys_to_add
        ]
        dns_body = dns_body + new_p_block

    rebuilt = lines[: header_idx + 1] + dns_body + lines[end_idx:]
    return "\n".join(rebuilt) + "\n"


def apply_templates_to_profile(
    profile_text: str,
    templates: list[DirectAppTemplate],
    relay_override: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """将一组应用模板应用到 Profile 文本（纯函数），返回 (新文本, 脱敏摘要)。"""
    if not templates:
        raise ValueError("未指定要应用的模板")
    for tpl in templates:
        validate_app_template(tpl)

    updated = profile_text
    for tpl in templates:
        updated = upsert_app_rules(updated, tpl)

    # 合并自定义 fake-ip-filter（保留原自定义条目 + 追加模板条目）
    existing_custom = extract_custom_fake_ip_filters(profile_text)
    merged_filters = list(existing_custom)
    seen_f = {x.lower() for x in merged_filters}
    added_filters: list[str] = []
    for tpl in templates:
        for flt in tpl.fake_ip_filter:
            if flt.lower() not in seen_f:
                seen_f.add(flt.lower())
                merged_filters.append(flt)
                added_filters.append(flt)

    effective_relay = relay_override if relay_override is not None else detect_existing_relay(profile_text)
    if effective_relay:
        # 复用 fix_clash_dns_tun 完全一致的构建管线，保证后续重跑 fix/guard 字节级幂等
        policy_domains = extract_domain_proxy_servers(updated)
        cn_direct_keys = build_cn_direct_policy_keys(updated)
        dns_tun_block = build_dns_tun_block(
            relay_addr=effective_relay,
            direct_policy_domains=policy_domains,
            include_cn_policy=True,
            cn_direct_domains=cn_direct_keys,
            extra_fake_ip_filters=merged_filters,
        )
        updated = patch_profile_content(updated, dns_tun_block)
    else:
        all_tpl_domains = [d for tpl in templates for d in tpl.domains]
        updated = _patch_dns_section_in_place(
            updated,
            target_custom_filters=merged_filters,
            add_policy_domains=all_tpl_domains,
        )

    statuses = [inspect_app_status(updated, tpl) for tpl in templates]
    summary = {
        "action": "apply",
        "applied_ids": [tpl.id for tpl in templates],
        "changed": updated != profile_text,
        "relay_addr": effective_relay,
        "added_fake_ip_filters": added_filters,
        "total_custom_fake_ip_filters": len(merged_filters),
        "statuses": statuses,
    }
    return updated, summary


def remove_templates_from_profile(
    profile_text: str,
    app_ids: list[str],
    registry: dict[str, DirectAppTemplate],
    relay_override: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """幂等移除指定应用模板（规则块 + 专属 fake-ip-filter + 专属 nameserver-policy）。"""
    if not app_ids:
        raise ValueError("未指定要移除的模板 ID")

    # 1. 收集拟移除模板关联的 fake-ip-filter 和 domains
    candidate_filters_to_drop: set[str] = set()
    candidate_domains_to_drop: list[str] = []
    for app_id in app_ids:
        tpl = registry.get(app_id)
        if tpl is not None:
            candidate_filters_to_drop.update(f.lower() for f in tpl.fake_ip_filter)
            candidate_domains_to_drop.extend(tpl.domains)
        else:
            block_doms = extract_managed_block_domains(profile_text, app_id)
            candidate_domains_to_drop.extend(block_doms)
            candidate_filters_to_drop.update(f"+.{d}".lower() for d in block_doms)

    # 2. 移除托管规则块
    updated = profile_text
    for app_id in app_ids:
        updated = remove_app_rules(updated, app_id)

    # 3. 保护仍处于启用状态的其他模板的共享条目
    remaining_ids = extract_managed_app_ids(updated)
    protected_filters: set[str] = set()
    protected_domains: set[str] = set()
    for rid in remaining_ids:
        rtpl = registry.get(rid)
        if rtpl is not None:
            protected_filters.update(f.lower() for f in rtpl.fake_ip_filter)
            protected_domains.update((_normalize_domain(d) or "") for d in rtpl.domains)
        else:
            rdoms = extract_managed_block_domains(updated, rid)
            protected_domains.update(rdoms)
            protected_filters.update(f"+.{d}".lower() for d in rdoms)

    existing_custom = extract_custom_fake_ip_filters(profile_text)
    kept_filters: list[str] = []
    removed_filters: list[str] = []
    for flt in existing_custom:
        low = flt.lower()
        if low in candidate_filters_to_drop and low not in protected_filters:
            removed_filters.append(flt)
        else:
            kept_filters.append(flt)

    domains_to_drop = [
        d for d in candidate_domains_to_drop if (_normalize_domain(d) or "") not in protected_domains
    ]

    effective_relay = relay_override if relay_override is not None else detect_existing_relay(profile_text)
    if effective_relay:
        policy_domains = extract_domain_proxy_servers(updated)
        cn_direct_keys = build_cn_direct_policy_keys(updated)
        dns_tun_block = build_dns_tun_block(
            relay_addr=effective_relay,
            direct_policy_domains=policy_domains,
            include_cn_policy=True,
            cn_direct_domains=cn_direct_keys,
            extra_fake_ip_filters=kept_filters,
        )
        updated = patch_profile_content(updated, dns_tun_block)
    else:
        updated = _patch_dns_section_in_place(
            updated,
            target_custom_filters=kept_filters,
            remove_policy_domains=domains_to_drop,
        )

    summary = {
        "action": "remove",
        "removed_ids": list(app_ids),
        "remaining_ids": remaining_ids,
        "changed": updated != profile_text,
        "relay_addr": effective_relay,
        "removed_fake_ip_filters": removed_filters,
        "total_custom_fake_ip_filters": len(kept_filters),
    }
    return updated, summary


# ---------------------------------------------------------------------------
# 写盘前验证、备份与 CLI 入口
# ---------------------------------------------------------------------------

def _validate_and_write_profile(
    clash_dir: Path,
    profile_path: Path,
    new_text: str,
    clash_exe: Path | None = None,
) -> Path:
    """写临时候选文件 -> Clash -t 语法校验 -> 备份原文件 -> 原子替换，返回备份路径。"""
    candidate = profile_path.with_name(f"{profile_path.name}.direct-app-candidate")
    try:
        candidate.write_text(new_text, encoding="utf-8")
        exe = clash_exe or find_clash_executable()
        if exe and exe.exists():
            print(f"[校验] 使用核心校验语法: {exe.name}")
            proc = subprocess.run(
                [str(exe), "-d", str(clash_dir), "-t", "-f", str(candidate)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            if proc.returncode != 0:
                raise RuntimeError("Clash 语法校验未通过，已放弃修改并保留原配置。")
            print("[校验] 新配置语法校验通过")
        else:
            print("[提示] 未找到 clash-win64.exe / mihomo.exe，跳过离线语法校验。")

        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = profile_path.with_name(f"{profile_path.name}.before-direct-app-{ts}.bak")
        shutil.copy2(profile_path, backup_path)
        candidate.replace(profile_path)
        return backup_path
    finally:
        candidate.unlink(missing_ok=True)


def _parse_id_list(raw: str) -> list[str]:
    ids: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        if item not in seen:
            seen.add(item)
            ids.append(item)
    if not ids:
        raise ValueError("模板 ID 列表不能为空")
    return ids


def _print_list(registry: dict[str, DirectAppTemplate], as_json: bool = False) -> None:
    if as_json:
        payload = [
            {
                "id": t.id,
                "name": t.name,
                "category": t.category,
                "description": t.description,
                "isolation_note": t.isolation_note,
                "processes": list(t.processes),
                "domains": list(t.domains),
                "fake_ip_filter": list(t.fake_ip_filter),
                "source": t.source,
            }
            for t in registry.values()
        ]
        print(json.dumps({"apps": payload}, ensure_ascii=False, indent=2))
        return

    print(f"[模板库] 共加载 {len(registry)} 个可用国内直连模板：")
    for tpl in registry.values():
        print(f"  - {tpl.id} ({tpl.name}) [{tpl.category}] 来源={tpl.source}")
        if tpl.description:
            print(f"      说明: {tpl.description}")
        print(
            f"      规则: {len(tpl.processes)} 进程 | {len(tpl.domains)} 域名 | "
            f"{len(tpl.fake_ip_filter)} fake-ip-filter"
        )
        if tpl.isolation_note:
            print(f"      隔离: {tpl.isolation_note}")


def _print_status(
    clash_dir: Path,
    profile_path: Path,
    profile_text: str,
    registry: dict[str, DirectAppTemplate],
    as_json: bool = False,
) -> None:
    managed_ids = extract_managed_app_ids(profile_text)
    relay_addr = detect_existing_relay(profile_text)
    statuses: list[dict[str, Any]] = []
    unknown_ids: list[str] = []
    for app_id in managed_ids:
        tpl = registry.get(app_id)
        if tpl is None:
            unknown_ids.append(app_id)
        else:
            statuses.append(inspect_app_status(profile_text, tpl))

    if as_json:
        print(
            json.dumps(
                {
                    "clash_dir": str(clash_dir),
                    "profile": profile_path.name,
                    "relay_detected": relay_addr,
                    "enabled_ids": managed_ids,
                    "unknown_enabled_ids": unknown_ids,
                    "templates": statuses,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    print(f"[目标] Clash 目录 : {clash_dir}")
    print(f"[目标] 活跃配置   : {profile_path.name}")
    print(f"[DNS]  本地中继   : {relay_addr or '未检测到（普通/直连上游）'}")
    print(f"[状态] 已启用模板 : {', '.join(managed_ids) if managed_ids else '无'}")
    if unknown_ids:
        print(f"[提示] 未在当前模板库中定义的已启用 ID: {', '.join(unknown_ids)}（可用 --registry 加载外部库）")

    for st in statuses:
        tag = "完整闭环" if st["complete"] else "存在缺口"
        r = st["rules"]
        f = st["fake_ip_filter"]
        p = st["nameserver_policy"]
        pos_txt = (
            "位于 google-end 之后"
            if st["after_google_end"] is True
            else ("无 google-end 标记" if st["after_google_end"] is None else "位置异常（未在 google-end 之后）")
        )
        print(f"\n  [{tag}] {st['id']} ({st['name']})")
        print(
            f"    1. rules           : {'通过' if r['ok'] else '缺失'} "
            f"(进程 {len(r['processes_present'])}/{len(r['processes_present']) + len(r['processes_missing'])}, "
            f"域名 {len(r['domains_present'])}/{len(r['domains_present']) + len(r['domains_missing'])}, {pos_txt})"
        )
        if r["processes_missing"]:
            print(f"       缺失进程: {', '.join(r['processes_missing'])}")
        if r["domains_missing"]:
            print(f"       缺失域名: {', '.join(r['domains_missing'])}")
        print(
            f"    2. fake-ip-filter  : {'通过' if f['ok'] else '缺失'} "
            f"({len(f['present'])}/{len(f['present']) + len(f['missing'])})"
        )
        if f["missing"]:
            print(f"       缺失条目: {', '.join(f['missing'])}")
        cov_total = len(p["covered"]) + len(p["missing"])
        print(
            f"    3. nameserver-policy: {'通过' if p['ok'] else '缺失'} "
            f"({len(p['covered'])}/{cov_total})"
        )
        if p["covered"]:
            cov_preview = ", ".join(f"{d}->{k}" for d, k in p["covered"].items())
            print(f"       覆盖映射: {cov_preview}")
        if p["missing"]:
            print(f"       未覆盖域: {', '.join(p['missing'])}")

    if not managed_ids:
        print(f"[提示] 可用模板：{', '.join(registry.keys())}；使用 --apply <id> --dry-run 预览效果。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="数据驱动的 Clash 国内应用/游戏三层直连管理工具（rules + fake-ip-filter + nameserver-policy）"
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--list", action="store_true", help="列出可用直连模板")
    action.add_argument("--status", action="store_true", help="只读查看当前活跃 Profile 已启用的直连模板与三层闭环状态")
    action.add_argument("--apply", metavar="IDS", help="应用一个或多个模板（逗号分隔，如 lol-cn 或 lol-cn,wechat-cn）")
    action.add_argument("--remove", metavar="IDS", help="幂等移除一个或多个模板（逗号分隔）")
    action.add_argument("--restore", type=Path, metavar="BAK", help="从备份文件一键回滚 Profile 并重载")

    parser.add_argument("--registry", type=Path, action="append", default=None, help="追加外部 JSON 模板库（可多次指定）")
    parser.add_argument("--clash-dir", type=Path, default=Path.home() / ".config" / "clash", help="Clash 配置目录（默认 ~/.config/clash）")
    parser.add_argument("--profile", type=Path, default=None, help="手动指定目标 Profile YAML 路径（默认自动识别当前激活配置）")
    parser.add_argument("--clash-exe", type=Path, default=None, help="手动指定 clash-win64.exe / mihomo.exe 路径用于语法校验")
    parser.add_argument("--relay", default=None, help="可选：显式指定本地代理 DoH 中继（如 127.0.0.1:1054）；默认自动继承当前配置")
    parser.add_argument("--dry-run", action="store_true", help="仅预览变更，不写入磁盘、不重载")
    parser.add_argument("--no-reload", action="store_true", help="仅修改配置文件，不通过 REST API 触发热重载")
    parser.add_argument("--json", action="store_true", help="以脱敏 JSON 格式输出 --list / --status 结果")
    args = parser.parse_args(argv)

    try:
        registry = load_registry(extra_registries=args.registry)
    except Exception as exc:
        print(f"[错误] 加载模板库失败: {exc}")
        return 1

    if args.list:
        _print_list(registry, as_json=args.json)
        return 0

    clash_dir: Path = args.clash_dir
    if not clash_dir.exists():
        print(f"[错误] 未找到 Clash 配置目录: {clash_dir}")
        return 1

    profile_path = args.profile or find_active_profile(clash_dir)
    if profile_path is None or not profile_path.exists():
        print(f"[错误] 未能在 {clash_dir} 下识别当前激活的 Profile，请使用 --profile 手动指定。")
        return 1

    # 回滚模式
    if args.restore is not None:
        if not args.restore.exists():
            print(f"[错误] 备份文件不存在: {args.restore}")
            return 1
        if args.dry_run:
            print(f"[预览] --dry-run：将从 {args.restore.name} 恢复至 {profile_path.name}")
            return 0
        shutil.copy2(args.restore, profile_path)
        print(f"[信息] 已从备份恢复: {args.restore.name} -> {profile_path.name}")
        if not args.no_reload:
            reload_clash_smoothly(clash_dir, profile_path)
        return 0

    orig_text = profile_path.read_text(encoding="utf-8", errors="replace")

    if args.status:
        _print_status(clash_dir, profile_path, orig_text, registry, as_json=args.json)
        return 0

    # 若显式传入 --relay，校验格式并在非 dry-run 时探活防断网
    if args.relay is not None:
        if ":" not in args.relay:
            print(f"[错误] --relay 参数须为 host:port 格式: {args.relay}")
            return 1
        rhost, rport_s = args.relay.rsplit(":", 1)
        if not rport_s.isdigit():
            print(f"[错误] --relay 端口无效: {args.relay}")
            return 1
        if not args.dry_run:
            ok, ms, info = probe_dns_relay(rhost, int(rport_s))
            if not ok:
                print(f"[错误] 本地 DNS 中继 {args.relay} 探活失败 ({ms:.1f} ms, {info})，已放弃写入以防断网。")
                return 1
            print(f"[校验] 本地 DNS 中继 {args.relay} 探活通过 ({ms:.1f} ms, {info})")

    print(f"[目标] Clash 目录 : {clash_dir}")
    print(f"[目标] 活跃配置   : {profile_path.name}")

    try:
        if args.apply:
            req_ids = _parse_id_list(args.apply)
            missing_ids = [i for i in req_ids if i not in registry]
            if missing_ids:
                print(f"[错误] 未知模板 ID: {', '.join(missing_ids)}（可用: {', '.join(registry.keys())}）")
                return 1
            target_templates = [registry[i] for i in req_ids]
            new_text, summary = apply_templates_to_profile(
                orig_text,
                target_templates,
                relay_override=args.relay,
            )
        else:
            req_ids = _parse_id_list(args.remove)
            managed_now = set(extract_managed_app_ids(orig_text))
            unknown = [i for i in req_ids if i not in registry and i not in managed_now]
            if unknown:
                print(f"[错误] 未知且未启用的模板 ID: {', '.join(unknown)}")
                return 1
            new_text, summary = remove_templates_from_profile(
                orig_text,
                req_ids,
                registry=registry,
                relay_override=args.relay,
            )
    except Exception as exc:
        print(f"[错误] 规则转换失败: {exc}")
        return 1

    # 脱敏预览（绝不打印 proxies、节点域名或 secret）
    if args.dry_run:
        print(f"[预览] --dry-run 模式（操作={summary['action']}，是否产生变更={summary['changed']}）：")
        print(f"  - DNS 中继模式 : {summary.get('relay_addr') or '无（保留原上游）'}")
        if summary["action"] == "apply":
            for tpl in [registry[i] for i in summary["applied_ids"]]:
                print(f"  - 将写入/更新规则块 ({tpl.id}):")
                for ln in render_app_rule_block(tpl):
                    print(f"    {ln}")
            print(
                f"  - fake-ip-filter 新增 {len(summary['added_fake_ip_filters'])} 项，"
                f"自定义总数 {summary['total_custom_fake_ip_filters']} 项"
            )
            if summary["added_fake_ip_filters"]:
                print(f"    新增条目: {', '.join(summary['added_fake_ip_filters'])}")
            for st in summary["statuses"]:
                cov = ", ".join(f"{d}->{k}" for d, k in st["nameserver_policy"]["covered"].items())
                print(f"  - nameserver-policy ({st['id']}) 完整={st['nameserver_policy']['ok']}: {cov}")
        else:
            print(f"  - 将移除模板   : {', '.join(summary['removed_ids'])}")
            print(f"  - 移除后仍启用 : {', '.join(summary['remaining_ids']) or '无'}")
            print(f"  - 移除 fake-ip-filter: {', '.join(summary['removed_fake_ip_filters']) or '无'}")
        return 0

    if not summary["changed"]:
        print("[跳过] 目标配置已是最新状态（幂等无变更），未写盘。")
        return 0

    try:
        backup_path = _validate_and_write_profile(
            clash_dir=clash_dir,
            profile_path=profile_path,
            new_text=new_text,
            clash_exe=args.clash_exe,
        )
    except Exception as exc:
        print(f"[错误] 写盘校验失败: {exc}")
        return 1

    print(f"[备份] 已备份原配置至: {backup_path.name}")
    print(f"[写入] 已更新 Profile: {profile_path.name}")

    if not args.no_reload:
        reload_clash_smoothly(clash_dir, profile_path)

    print("[完成] 如后续需回滚，可执行：")
    print(f'  python "{Path(__file__).name}" --restore "{backup_path}"')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
