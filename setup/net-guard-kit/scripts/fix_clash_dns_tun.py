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

DEFAULT_FAKE_IP_FILTERS: tuple[str, ...] = (
    "*.lan",
    "localhost.ptlogin2.qq.com",
    "+.srv.nintendo.net",
    "+.stun.playstation.net",
    "stun.*.*.*",
    "stun.*.*",
    "time.*.com",
    "time.*.gov",
    "time.*.apple.com",
    "time1.*.com",
    "ntp.*.com",
    "+.msftconnecttest.com",
    "+.msftncsi.com",
)


def _format_fake_ip_filter_lines(extra_filters: list[str] | None = None) -> str:
    items: list[str] = list(DEFAULT_FAKE_IP_FILTERS)
    seen = {x.lower() for x in items}
    for entry in extra_filters or []:
        cleaned = entry.strip().strip("'\"")
        if not cleaned or cleaned.lower() in seen:
            continue
        seen.add(cleaned.lower())
        items.append(cleaned)
    return "\n".join(f"    - '{item.replace(chr(39), chr(39) * 2)}'" for item in items)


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


CN_DIRECT_DNS = "223.5.5.5"

# 国内常用直连站点的 DNS 基线（仅后缀，统一写为 '+.domain'）。
# 背景：使用本地代理 DoH 中继时，未进入 nameserver-policy 的国内 .com/.net 域名会经海外 DoH
# 解析出港/日/韩 CDN IP；直连规则（如 B 站）随后从国内硬连境外边缘，表现为超时、10054 或 302 跳国际版。
DEFAULT_CN_DIRECT_POLICY_DOMAINS: tuple[str, ...] = (
    # 哔哩哔哩
    "bilibili.com", "biliapi.com", "biliapi.net", "bilivideo.com", "bilivideo.net",
    "hdslb.com", "hdslb.org", "acgvideo.com", "biliimg.com", "bilicomics.com",
    "bilicdn1.com", "bilicdn2.com", "bilicdn3.com", "bilicdn4.com", "bilicdn5.com",
    "bilibilipay.com", "biligame.com", "biligame.net",
    # 百度
    "baidu.com", "bdstatic.com", "bdimg.com", "baidubce.com", "bcebos.com",
    # 腾讯
    "qq.com", "gtimg.com", "qpic.cn", "qlogo.cn", "qcloud.com", "myqcloud.com", "tencent.com",
    "tenpay.com", "wechat.com",
    # 阿里
    "taobao.com", "tmall.com", "alicdn.com", "alipay.com", "aliyun.com", "aliyuncs.com",
    "alibaba.com", "tbcdn.cn", "mmstat.com", "amap.com", "autonavi.com",
    # 京东 / 美团 / 携程
    "jd.com", "360buyimg.com", "jdcloud.com", "meituan.com", "meituan.net", "dianping.com", "ctrip.com",
    # 知乎 / 微博 / 网易
    "zhihu.com", "zhimg.com", "weibo.com", "sinaimg.com", "sina.com",
    "163.com", "126.com", "126.net", "127.net", "netease.com",
    # 字节 / 小红书
    "douyin.com", "douyinpic.com", "douyinvod.com", "bytedance.com", "byteimg.com",
    "bytecdn.cn", "toutiao.com", "snssdk.com", "pstatp.com", "xiaohongshu.com", "xhscdn.com",
    # 视频 / 终端厂商
    "youku.com", "iqiyi.com", "iqiyipic.com", "mgtv.com", "mi.com", "xiaomi.com", "huawei.com",
    "hicloud.com", "vivo.com", "oppo.com",
)

# 硬性风控排除（Fail-Closed）：海外敏感/AI/检测类域名绝不允许走国内 DNS（代理节点自身防死锁例外）。
SENSITIVE_POLICY_KEYWORDS: tuple[str, ...] = (
    "claude", "anthropic", "openai", "chatgpt", "oaistatic", "oaiusercontent",
    "google", "gstatic", "googleapis", "googlevideo", "gemini", "youtube", "ytimg",
    "doubleclick", "checkmyip", "ipinfo", "ipify", "ipleak", "browserleaks", "dnsleak",
    "whoer", "cloudflare", "github", "twitter", "telegram", "discord", "reddit",
    "facebook", "instagram", "whatsapp", "bing", "perplexity", "poe.com", "x.ai",
)
SENSITIVE_POLICY_SUFFIXES: tuple[str, ...] = (
    "x.com", "t.co", "t.me", "youtu.be", "ggpht.com", "meta.com", "fb.com", "goo.gl",
    "1.1.1.1", "dns.google",
)
# 国际版或海外专用分支：即使规则直连也不放进国内 DNS，避免拿到不适配的解析。
INTL_VARIANT_KEYWORDS: tuple[str, ...] = ("biliintl", "bilibili.tv")

_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")


def is_sensitive_policy_domain(domain: str) -> bool:
    """判断域名是否命中海外敏感关键词/后缀（命中即禁止写入国内 nameserver-policy）。"""
    d = domain.strip().lower().lstrip("+*.")
    if not d:
        return True
    if any(kw in d for kw in SENSITIVE_POLICY_KEYWORDS):
        return True
    return any(d == s or d.endswith("." + s) for s in SENSITIVE_POLICY_SUFFIXES)


def _normalize_domain(domain: str) -> str | None:
    """规范化为不带前缀的小写域名；非法、单标签或含通配符时返回 None。"""
    d = domain.strip().strip("'\"").lower().rstrip(".")
    if d.startswith("+."):
        d = d[2:]
    elif d.startswith("."):
        d = d[1:]
    if not d or "*" in d or "+" in d or "." not in d or not _DOMAIN_RE.match(d):
        return None
    return d


def _is_safe_cn_policy_key(key: str) -> bool:
    """国内直连 policy 键的最终闸门：非宽泛通配、合法域名且未命中敏感/国际版名单。"""
    d = _normalize_domain(key)
    if d is None:
        return False
    return not is_sensitive_policy_domain(d) and not any(kw in d for kw in INTL_VARIANT_KEYWORDS)


def _top_sections(profile_text: str):
    """逐行状态机：产出 (顶级段名, 行)，只按无缩进的顶级键切段，防止跨段误读。"""
    section = ""
    for line in profile_text.splitlines():
        if line and not line.startswith((" ", "\t", "#", "-")) and ":" in line:
            section = line.split(":", 1)[0].strip().lower()
            continue
        yield section, line


def _strip_yaml_scalar(value: str) -> str:
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        v = v[1:-1]
        if value.strip().startswith("'"):
            v = v.replace("''", "'")
    return v.strip()


def parse_proxy_groups(profile_text: str) -> dict[str, list[str]]:
    """离线解析 proxy-groups：返回 {组名: [按顺序的候选项]}，兼容块式与 {name:..., proxies:[...]} 流式写法。"""
    groups: dict[str, list[str]] = {}
    item_indent: int | None = None
    name: str | None = None
    opts: list[str] = []
    in_proxies = False
    proxies_key_indent = -1

    def flush() -> None:
        if name is not None and name not in groups:
            groups[name] = [o for o in opts if o]

    for section, line in _top_sections(profile_text):
        if section != "proxy-groups":
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if stripped.startswith("-") and (item_indent is None or indent == item_indent):
            item_indent = indent
            flush()
            name, opts, in_proxies = None, [], False
            rest = stripped[1:].strip()
            if not rest:
                continue
            flow = re.match(r"^\{(.*)\}$", rest)
            if flow:
                body = flow.group(1)
                m_name = re.search(r"\bname\s*:\s*('[^']*'|\"[^\"]*\"|[^,}]+)", body)
                m_px = re.search(r"\bproxies\s*:\s*\[([^\]]*)\]", body)
                if m_name:
                    name = _strip_yaml_scalar(m_name.group(1))
                    opts = [_strip_yaml_scalar(x) for x in m_px.group(1).split(",")] if m_px else []
                continue
            stripped = rest
            indent = indent + (len(line.lstrip(" ")) - len(line.lstrip(" ")[1:].lstrip(" ")))
        if in_proxies:
            if stripped.startswith("-") and indent >= proxies_key_indent:
                opts.append(_strip_yaml_scalar(stripped[1:]))
                continue
            in_proxies = False
        m_kv = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", stripped)
        if not m_kv:
            continue
        key, val = m_kv.group(1).lower(), m_kv.group(2).strip()
        if key == "name":
            name = _strip_yaml_scalar(val)
        elif key == "proxies":
            inline = re.match(r"^\[(.*)\]$", val)
            if inline:
                opts = [_strip_yaml_scalar(x) for x in inline.group(1).split(",") if x.strip()]
            elif not val:
                in_proxies = True
                proxies_key_indent = indent
    flush()
    return groups


def resolve_direct_groups(groups: dict[str, list[str]]) -> set[str]:
    """按各组默认首选项（第一项）递归判定最终是否落到 DIRECT（离线、幂等，不受临时手动切换影响）。"""
    result: set[str] = set()
    for name in groups:
        seen: set[str] = set()
        cur = name
        while cur in groups and cur not in seen:
            seen.add(cur)
            opts = groups[cur]
            if not opts:
                break
            cur = opts[0]
        if cur == "DIRECT":
            result.add(name)
    return result


def extract_rule_domain_targets(profile_text: str) -> list[tuple[str, str, str]]:
    """提取 rules 中的 (类型, 规范化域名, 目标) ，仅限 DOMAIN / DOMAIN-SUFFIX。"""
    out: list[tuple[str, str, str]] = []
    for section, line in _top_sections(profile_text):
        if section != "rules":
            continue
        s = line.strip()
        if not s.startswith("-"):
            continue
        parts = [p.strip() for p in _strip_yaml_scalar(s[1:]).split(",")]
        if len(parts) < 3:
            continue
        rt = parts[0].upper()
        if rt not in ("DOMAIN", "DOMAIN-SUFFIX"):
            continue
        d = _normalize_domain(parts[1])
        if d:
            out.append((rt, d, parts[2]))
    return out


def extract_direct_rule_domains(profile_text: str, live_direct_groups: set[str] | None = None) -> list[str]:
    """提取明确直连（DIRECT 或默认首选为 DIRECT 的策略组）的规则域名，返回 policy 键（后缀为 '+.x'，精确为 'x'）。

    默认只按配置文件静态判定（保证幂等）；live_direct_groups 可额外传入运行态 now==DIRECT 的组名。
    已过滤海外敏感域名与国际版分支。
    """
    direct_targets = {"DIRECT"} | resolve_direct_groups(parse_proxy_groups(profile_text))
    if live_direct_groups:
        direct_targets |= set(live_direct_groups)
    keys: list[str] = []
    for rt, d, target in extract_rule_domain_targets(profile_text):
        if target not in direct_targets:
            continue
        key = f"+.{d}" if rt == "DOMAIN-SUFFIX" else d
        if _is_safe_cn_policy_key(key):
            keys.append(key)
    return sorted(dict.fromkeys(keys))


def _covered_by_suffix(domain: str, suffixes: set[str]) -> bool:
    parts = domain.split(".")
    return any(".".join(parts[i:]) in suffixes for i in range(len(parts)))


def build_cn_direct_policy_keys(
    profile_text: str,
    include_default_list: bool = True,
    include_rule_domains: bool = True,
    cn_tld_covered: bool = True,
    live_direct_groups: set[str] | None = None,
) -> list[str]:
    """合并内置国内基线与规则直连域名，生成去重、折叠、排序后的国内 DNS policy 键。

    - 内置基线中被配置显式分流到代理的后缀会跳过（尊重用户意图）；
    - '+.cn' 已覆盖的 .cn 域名不重复写入；
    - 被父级 '+.' 后缀覆盖的子域/精确键折叠掉；
    - 全部键再次经过敏感黑名单与宽泛通配闸门。
    """
    candidates: list[str] = []
    if include_default_list:
        direct_targets = {"DIRECT"} | resolve_direct_groups(parse_proxy_groups(profile_text))
        if live_direct_groups:
            direct_targets |= set(live_direct_groups)
        proxied_suffixes = {
            d for rt, d, target in extract_rule_domain_targets(profile_text)
            if rt == "DOMAIN-SUFFIX" and target not in direct_targets
        }
        candidates.extend(f"+.{d}" for d in DEFAULT_CN_DIRECT_POLICY_DOMAINS if d not in proxied_suffixes)
    if include_rule_domains:
        candidates.extend(extract_direct_rule_domains(profile_text, live_direct_groups))

    safe = [k for k in dict.fromkeys(candidates) if _is_safe_cn_policy_key(k)]
    suffixes = {k[2:] for k in safe if k.startswith("+.")}
    if cn_tld_covered:
        suffixes.add("cn")
    result: list[str] = []
    for key in safe:
        d = key[2:] if key.startswith("+.") else key
        parent = d.split(".", 1)[1] if key.startswith("+.") and "." in d else None
        if key.startswith("+."):
            if parent and _covered_by_suffix(parent, suffixes):
                continue
        elif _covered_by_suffix(d, suffixes):
            continue
        result.append(key)
    return sorted(result)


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
            [shutil.which("pwsh") or shutil.which("powershell") or "powershell", "-NoProfile", "-Command", ps],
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


def _is_safe_custom_fake_ip_filter(entry: str) -> bool:
    """校验用户自定义 fake-ip-filter 条目：拒绝宽泛通配与海外敏感域名（Fail-Closed）。"""
    cleaned = entry.strip().strip("'\"").lower()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return False
    if cleaned in {x.lower() for x in DEFAULT_FAKE_IP_FILTERS}:
        return True
    # 禁止直接放行整网或顶级域宽泛通配
    if cleaned in ("*", "*.*", "+.*", "+.**", "**.**"):
        return False
    if cleaned.startswith((".", "*.")):
        core = cleaned.lstrip("*.")
    elif cleaned.startswith("+."):
        core = cleaned[2:]
    else:
        core = cleaned
    if not core or "*" in core or "+" in core or "." not in core:
        return False
    return _is_safe_cn_policy_key(core)


def extract_custom_fake_ip_filters(profile_text: str) -> list[str]:
    """提取原 Profile dns.fake-ip-filter 中的安全自定义条目（排除默认项、敏感域名与宽泛通配）。"""
    defaults_lower = {x.lower() for x in DEFAULT_FAKE_IP_FILTERS}
    custom: list[str] = []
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
            low = val.lower()
            if val and low not in defaults_lower and low not in seen and _is_safe_custom_fake_ip_filter(val):
                seen.add(low)
                custom.append(val)
            continue
        if indent <= filter_indent:
            in_filter = False
    return custom


def build_dns_tun_block(
    relay_addr: str | None = None,
    direct_policy_domains: list[str] | None = None,
    include_cn_policy: bool = True,
    cn_direct_domains: list[str] | None = None,
    extra_fake_ip_filters: list[str] | None = None,
) -> str:
    """构建 ipv6/dns/tun 区块；启用 --relay 时仅使用本地代理 DoH 中继作为默认上游。

    direct_policy_domains：域名形式代理节点（防死锁，豁免敏感名单）；
    cn_direct_domains：国内直连域名 policy 键，任何一项未通过敏感/宽泛闸门即抛 ValueError 拒绝生成（Fail-Closed）；
    extra_fake_ip_filters：需保留的用户自定义 fake-ip-filter（如国内游戏/语音域名），同样受敏感/宽泛闸门约束。
    """
    bad_filters = [f for f in (extra_fake_ip_filters or []) if not _is_safe_custom_fake_ip_filter(f)]
    if bad_filters:
        raise ValueError(f"拒绝写入 {len(bad_filters)} 个不安全的 fake-ip-filter 条目（敏感/宽泛/非法）")
    filter_lines = _format_fake_ip_filter_lines(extra_fake_ip_filters)

    if not relay_addr:
        if not extra_fake_ip_filters:
            return DEFAULT_DNS_TUN_BLOCK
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
{filter_lines}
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

    policy_entries: list[tuple[str, str]] = []
    seen_keys: set[str] = set()

    def add(key: str) -> None:
        if key and key not in seen_keys:
            seen_keys.add(key)
            policy_entries.append((key, CN_DIRECT_DNS))

    if include_cn_policy:
        add("+.cn")
    for domain in direct_policy_domains or []:
        if domain and domain != "+.cn":
            add(domain)
    bad = [k for k in (cn_direct_domains or []) if not _is_safe_cn_policy_key(k)]
    if bad:
        raise ValueError(f"拒绝写入 {len(bad)} 个不安全的国内 DNS 分流键（敏感/宽泛/非法）")
    for key in cn_direct_domains or []:
        add(key)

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
{filter_lines}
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
    parser.add_argument("--no-cn-policy", action="store_true", help="配合 --relay 使用时，不写入任何国内 nameserver-policy（+.cn、内置国内基线与规则直连域名），仅保留代理节点防死锁条目")
    parser.add_argument("--no-cn-direct-list", action="store_true", help="配合 --relay 使用时，不写入内置国内常用 .com/.net 直连域名基线")
    parser.add_argument("--no-cn-rule-domains", action="store_true", help="配合 --relay 使用时，不从 rules 提取明确直连的域名")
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
    cn_direct_keys: list[str] = []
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
        if not args.no_cn_policy:
            cn_direct_keys = build_cn_direct_policy_keys(
                orig_text,
                include_default_list=not args.no_cn_direct_list,
                include_rule_domains=not args.no_cn_rule_domains,
            )
        print(
            f"[信息] nameserver-policy：{len(policy_domains)} 个域名代理节点防死锁（已脱敏），"
            f"{len(cn_direct_keys)} 个国内直连域名走 {CN_DIRECT_DNS}"
            + ("" if args.no_cn_policy else "，另含 +.cn")
        )

    custom_fake_ip_filters = extract_custom_fake_ip_filters(orig_text)
    if custom_fake_ip_filters:
        print(f"[信息] fake-ip-filter：保留 {len(custom_fake_ip_filters)} 个安全的自定义国内直连条目")

    dns_tun_block = build_dns_tun_block(
        relay_addr=relay_addr,
        direct_policy_domains=policy_domains,
        include_cn_policy=not args.no_cn_policy,
        cn_direct_domains=cn_direct_keys,
        extra_fake_ip_filters=custom_fake_ip_filters,
    )
    patched_text = patch_profile_content(orig_text, dns_tun_block)

    if args.dry_run:
        print("[预览] --dry-run 模式：将写入以下 ipv6 / dns / tun 配置块（保留原 proxies/groups/rules，节点域名已隐藏）：")
        print("-" * 60)
        preview_block = build_dns_tun_block(
            relay_addr=relay_addr,
            direct_policy_domains=[f"<proxy-domain-{i+1}>" for i in range(len(policy_domains))],
            include_cn_policy=not args.no_cn_policy,
            cn_direct_domains=cn_direct_keys,
            extra_fake_ip_filters=custom_fake_ip_filters,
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
