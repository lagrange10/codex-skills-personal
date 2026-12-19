"""net-guard-kit 核心逻辑离线单元测试（纯标准库 unittest，不联网、不改本机配置）。"""
from __future__ import annotations

import io
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import fix_clash_dns_tun  # noqa: E402
import ip_purity  # noqa: E402
import net_check  # noqa: E402
import proxy_dns_relay  # noqa: E402
import scan_nodes  # noqa: E402
import startup_dns_guard  # noqa: E402
import toggle_browser_lang  # noqa: E402
import toggle_timezone  # noqa: E402
import android_adb_check  # noqa: E402


class _FakeSocket:
    def __init__(self, data: bytes) -> None:
        self._buf = io.BytesIO(data)

    def recv(self, n: int) -> bytes:
        return self._buf.read(n)


class TestProxyDnsRelay(unittest.TestCase):
    def test_make_servfail_preserves_id_and_question(self) -> None:
        query = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x07example\x03com\x00\x00\x01\x00\x01"
        resp = proxy_dns_relay._make_servfail(query)
        self.assertEqual(resp[:2], b"\x12\x34")
        self.assertTrue(resp[2] & 0x80)  # QR=1
        self.assertEqual(resp[3] & 0x0F, 2)  # SERVFAIL
        self.assertEqual(resp[6:12], b"\x00\x00\x00\x00\x00\x00")
        self.assertEqual(resp[12:], query[12:])

    def test_make_servfail_short_packet(self) -> None:
        self.assertEqual(proxy_dns_relay._make_servfail(b"\x01\x02"), b"")

    def test_read_http_response_content_length_keep_alive(self) -> None:
        raw = b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: keep-alive\r\n\r\nhello"
        status, body, keep_alive = proxy_dns_relay._read_http_response(_FakeSocket(raw))  # type: ignore[arg-type]
        self.assertEqual(status, 200)
        self.assertEqual(body, b"hello")
        self.assertTrue(keep_alive)

    def test_read_http_response_chunked_close(self) -> None:
        raw = (
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
            b"3\r\nabc\r\n2\r\nde\r\n0\r\n\r\n"
        )
        status, body, keep_alive = proxy_dns_relay._read_http_response(_FakeSocket(raw))  # type: ignore[arg-type]
        self.assertEqual(status, 200)
        self.assertEqual(body, b"abcde")
        self.assertFalse(keep_alive)


class TestFixClashDnsTun(unittest.TestCase):
    SAMPLE_PROFILE = """mixed-port: 7890
ipv6: true
dns:
  enable: true
  nameserver:
    - 223.5.5.5
tun:
  enable: true
proxies:
  - {name: 'ip-node', type: ss, server: 1.2.3.4, port: 443}
  - {name: 'dom-node-1', type: ss, server: secret-node-a.example.invalid, port: 443}
  - {name: 'dom-node-2', type: ss, server: secret-node-a.example.invalid, port: 444}
  - {name: 'dom-node-3', type: ss, server: secret-node-b.example.invalid, port: 443}
proxy-groups:
  - name: 🚀 节点选择
    type: select
    proxies: [ip-node]
rules:
  - 'GEOIP,CN,DIRECT'
  - 'DOMAIN-SUFFIX,github.com,🚀 节点选择'
  - 'IP-CIDR,91.108.4.0/22,🚀 节点选择'
  - 'IP-CIDR,127.0.0.0/8,DIRECT'
  - 'MATCH,🚀 节点选择'
"""

    def test_extract_domain_proxy_servers_dedup_and_skip_ip(self) -> None:
        domains = fix_clash_dns_tun.extract_domain_proxy_servers(self.SAMPLE_PROFILE)
        self.assertEqual(domains, ["secret-node-a.example.invalid", "secret-node-b.example.invalid"])

    def test_build_dns_tun_block_uses_single_string_policy(self) -> None:
        block = fix_clash_dns_tun.build_dns_tun_block(
            relay_addr="127.0.0.1:1054",
            direct_policy_domains=["secret-node-a.example.invalid"],
            include_cn_policy=True,
        )
        self.assertIn("- '127.0.0.1:1054'", block)
        self.assertIn("'+.cn': '223.5.5.5'", block)
        self.assertIn("'secret-node-a.example.invalid': '223.5.5.5'", block)
        self.assertNotIn("alidns", block)

    def test_patch_profile_content_idempotent(self) -> None:
        block = fix_clash_dns_tun.build_dns_tun_block(
            relay_addr="127.0.0.1:1054",
            direct_policy_domains=["secret-node-a.example.invalid"],
        )
        once = fix_clash_dns_tun.patch_profile_content(self.SAMPLE_PROFILE, block)
        twice = fix_clash_dns_tun.patch_profile_content(once, block)
        self.assertEqual(once, twice)


class TestCnDirectDnsSplit(unittest.TestCase):
    """国内直连域名 DNS 分流：B 站等直连域名不得再经海外 DoH 解析，且敏感域名绝不进国内 DNS。"""

    PROFILE = """mixed-port: 7890
dns:
  enable: true
  nameserver:
    - '127.0.0.1:1054'
  nameserver-policy:
    '+.cn': '223.5.5.5'
proxies:
  - {name: 'dom-node', type: ss, server: secret-node-a.example.invalid, port: 443}
  - {name: 'ip-node', type: ss, server: 198.51.100.7, port: 443}
proxy-groups:
  -
    name: '🚀 节点选择'
    type: select
    proxies:
      - 'dom-node'
      - DIRECT
  -
    name: '📺 哔哩哔哩'
    type: select
    proxies:
      - DIRECT
      - '🚀 节点选择'
  - {name: '🇨🇳 中国大陆', type: select, proxies: [DIRECT, ip-node]}
  - {name: '🔁 嵌套直连', type: select, proxies: ['📺 哔哩哔哩', dom-node]}
  - name: '⭕️ 代理组'
    type: select
    proxies: ['🚀 节点选择', DIRECT]
rules:
  - 'DOMAIN-SUFFIX,claude.ai,🚀 节点选择'
  - 'DOMAIN-SUFFIX,bilibili.com,📺 哔哩哔哩'
  - 'DOMAIN-SUFFIX,hdslb.com,📺 哔哩哔哩'
  - 'DOMAIN,manga.bilibili.com,📺 哔哩哔哩'
  - 'DOMAIN-SUFFIX,bilibili.cn,📺 哔哩哔哩'
  - 'DOMAIN-SUFFIX,biliintl.com,📺 哔哩哔哩'
  - 'DOMAIN-SUFFIX,example-cn-site.com,🔁 嵌套直连'
  - 'DOMAIN-SUFFIX,google.com,DIRECT'
  - 'DOMAIN-SUFFIX,checkmyip.com,🇨🇳 中国大陆'
  - 'DOMAIN,direct-only.example.org,DIRECT'
  - 'DOMAIN-SUFFIX,zhihu.com,⭕️ 代理组'
  - 'DOMAIN-SUFFIX,local,DIRECT'
  - 'GEOIP,CN,🇨🇳 中国大陆'
  - 'MATCH,🚀 节点选择'
"""

    def test_parse_proxy_groups_block_and_flow_styles(self) -> None:
        groups = fix_clash_dns_tun.parse_proxy_groups(self.PROFILE)
        self.assertEqual(groups["📺 哔哩哔哩"], ["DIRECT", "🚀 节点选择"])
        self.assertEqual(groups["🇨🇳 中国大陆"], ["DIRECT", "ip-node"])
        self.assertEqual(groups["⭕️ 代理组"], ["🚀 节点选择", "DIRECT"])
        direct = fix_clash_dns_tun.resolve_direct_groups(groups)
        self.assertEqual(direct, {"📺 哔哩哔哩", "🇨🇳 中国大陆", "🔁 嵌套直连"})

    def test_extract_direct_rule_domains_filters_proxy_sensitive_and_intl(self) -> None:
        keys = fix_clash_dns_tun.extract_direct_rule_domains(self.PROFILE)
        self.assertIn("+.bilibili.com", keys)
        self.assertIn("+.hdslb.com", keys)
        self.assertIn("manga.bilibili.com", keys)  # 精确 DOMAIN 不加 +.
        self.assertIn("+.example-cn-site.com", keys)  # 嵌套组默认首选递归落到 DIRECT
        self.assertIn("direct-only.example.org", keys)
        for bad in ("+.claude.ai", "+.google.com", "+.checkmyip.com", "+.biliintl.com", "+.zhihu.com", "+.local"):
            self.assertNotIn(bad, keys)

    def test_build_cn_direct_policy_keys_dedup_fold_and_respect_proxy(self) -> None:
        keys = fix_clash_dns_tun.build_cn_direct_policy_keys(self.PROFILE)
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(keys), len(set(keys)))
        self.assertIn("+.bilibili.com", keys)
        self.assertIn("+.baidu.com", keys)  # 内置基线
        self.assertNotIn("manga.bilibili.com", keys)  # 被 +.bilibili.com 折叠
        self.assertNotIn("+.bilibili.cn", keys)  # 已由 +.cn 覆盖
        self.assertNotIn("+.qpic.cn", keys)
        self.assertNotIn("+.zhihu.com", keys)  # 用户显式分流到代理组，内置基线跳过
        self.assertFalse(any(fix_clash_dns_tun.is_sensitive_policy_domain(k) for k in keys))
        self.assertNotIn("secret-node-a.example.invalid", keys)
        minimal = fix_clash_dns_tun.build_cn_direct_policy_keys(self.PROFILE, include_default_list=False)
        self.assertNotIn("+.baidu.com", minimal)
        self.assertIn("+.bilibili.com", minimal)

    def test_sensitive_guard_keywords_and_suffixes(self) -> None:
        for d in ("claude.ai", "api.anthropic.com", "chatgpt.com", "www.google.com.hk", "checkmyip.com",
                  "x.com", "abs.twimg.x.com", "youtu.be", "cn.bing.com", "cloudflare-dns.com", "1.1.1.1"):
            self.assertTrue(fix_clash_dns_tun.is_sensitive_policy_domain(d), d)
        for d in ("bilibili.com", "box.com", "hdslb.com", "baidu.com"):
            self.assertFalse(fix_clash_dns_tun.is_sensitive_policy_domain(d), d)

    def test_build_dns_tun_block_writes_single_string_cn_entries_and_fails_closed(self) -> None:
        keys = fix_clash_dns_tun.build_cn_direct_policy_keys(self.PROFILE)
        block = fix_clash_dns_tun.build_dns_tun_block(
            relay_addr="127.0.0.1:1054",
            direct_policy_domains=["secret-node-a.example.invalid"],
            include_cn_policy=True,
            cn_direct_domains=keys,
        )
        self.assertIn("    '+.cn': '223.5.5.5'\n", block)
        self.assertIn("    '+.bilibili.com': '223.5.5.5'\n", block)
        self.assertIn("    'secret-node-a.example.invalid': '223.5.5.5'\n", block)
        for bad in ("claude.ai", "google.com", "checkmyip.com", "- 223.5.5.5'\n    -"):
            self.assertNotIn(bad, block.split("nameserver-policy:", 1)[1])
        # 只允许单字符串值：policy 段内不得出现 YAML 列表
        policy = block.split("nameserver-policy:\n", 1)[1].split("tun:", 1)[0]
        for line in policy.splitlines():
            self.assertRegex(line, r"^    '[^']+': '223\.5\.5\.5'$")
        self.assertIn("  nameserver:\n    - '127.0.0.1:1054'\n", block)
        for unsafe in (["+.google.com"], ["+.com"], ["*"], ["+.claude.ai"], ["+.biliintl.com"]):
            with self.assertRaises(ValueError):
                fix_clash_dns_tun.build_dns_tun_block("127.0.0.1:1054", [], True, unsafe)

    def test_patch_profile_idempotent_and_preserves_other_sections(self) -> None:
        keys = fix_clash_dns_tun.build_cn_direct_policy_keys(self.PROFILE)
        block = fix_clash_dns_tun.build_dns_tun_block("127.0.0.1:1054", ["secret-node-a.example.invalid"], True, keys)
        once = fix_clash_dns_tun.patch_profile_content(self.PROFILE, block)
        keys2 = fix_clash_dns_tun.build_cn_direct_policy_keys(once)
        self.assertEqual(keys, keys2)
        twice = fix_clash_dns_tun.patch_profile_content(
            once, fix_clash_dns_tun.build_dns_tun_block("127.0.0.1:1054", ["secret-node-a.example.invalid"], True, keys2)
        )
        self.assertEqual(once, twice)
        for section in ("proxies:", "proxy-groups:", "rules:"):
            self.assertEqual(self.PROFILE.split(section, 1)[1], once.split(section, 1)[1])

    def test_startup_guard_does_not_roll_back_cn_policy(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            profile = Path(td) / "p.yml"
            profile.write_text(self.PROFILE, encoding="utf-8")
            written: list[str] = []

            def fake_write(_clash_dir, prof, _exe, new_text):
                written.append(new_text)
                prof.write_text(new_text, encoding="utf-8")

            with mock.patch.object(startup_dns_guard, "_write_validated_profile", side_effect=fake_write):
                self.assertTrue(startup_dns_guard.ensure_dns_config(Path(td), profile, Path("clash.exe")))
                self.assertFalse(startup_dns_guard.ensure_dns_config(Path(td), profile, Path("clash.exe")))
            self.assertEqual(len(written), 1)
            self.assertIn("'+.bilibili.com': '223.5.5.5'", written[0])
            self.assertIn("'+.hdslb.com': '223.5.5.5'", written[0])

    def test_custom_fake_ip_filters_preserved_and_filtered_fail_closed(self) -> None:
        import tempfile

        profile_with_custom = """mixed-port: 7890
dns:
  enable: true
  fake-ip-filter:
    - '*.lan'
    - '+.mihoyo.com'
    - '+.yuanshen.com'
    - '+.google.com'
    - '+.claude.ai'
    - '*'
    - '+.com'
  nameserver:
    - '127.0.0.1:1054'
proxies:
  - {name: 'ip-node', type: ss, server: 198.51.100.7, port: 443}
proxy-groups:
  - {name: '🚀 节点选择', type: select, proxies: [ip-node]}
rules:
  - 'PROCESS-NAME,YuanShen.exe,DIRECT'
  - 'DOMAIN-SUFFIX,mihoyo.com,DIRECT'
  - 'DOMAIN-SUFFIX,yuanshen.com,DIRECT'
  - 'MATCH,🚀 节点选择'
"""
        extracted = fix_clash_dns_tun.extract_custom_fake_ip_filters(profile_with_custom)
        self.assertEqual(extracted, ["+.mihoyo.com", "+.yuanshen.com"])

        for unsafe in (["+.google.com"], ["+.claude.ai"], ["*"], ["+.com"], ["+.checkmyip.com"]):
            with self.assertRaises(ValueError):
                fix_clash_dns_tun.build_dns_tun_block(
                    "127.0.0.1:1054", [], True, [], extra_fake_ip_filters=unsafe
                )

        with tempfile.TemporaryDirectory() as td:
            profile = Path(td) / "p.yml"
            profile.write_text(profile_with_custom, encoding="utf-8")
            written: list[str] = []

            def fake_write(_clash_dir, prof, _exe, new_text):
                written.append(new_text)
                prof.write_text(new_text, encoding="utf-8")

            with mock.patch.object(startup_dns_guard, "_write_validated_profile", side_effect=fake_write):
                self.assertTrue(startup_dns_guard.ensure_dns_config(Path(td), profile, Path("clash.exe")))
                self.assertFalse(startup_dns_guard.ensure_dns_config(Path(td), profile, Path("clash.exe")))
            self.assertEqual(len(written), 1)
            self.assertIn("- '+.mihoyo.com'", written[0])
            self.assertIn("- '+.yuanshen.com'", written[0])
            self.assertIn("'+.mihoyo.com': '223.5.5.5'", written[0])
            self.assertNotIn("- '+.google.com'", written[0])
            self.assertNotIn("- '+.claude.ai'", written[0])

    def test_audit_detects_missing_cn_policy_and_sensitive_hits(self) -> None:
        audit = net_check.audit_clash_profile_text(self.PROFILE)
        self.assertGreater(audit["missing_cn_direct_policy_count"], 0)
        self.assertIn("+.bilibili.com", audit["missing_cn_direct_samples"])
        self.assertEqual(audit["sensitive_policy_hits"], [])
        self.assertNotIn("secret-node-a.example.invalid", str(audit))

        keys = fix_clash_dns_tun.build_cn_direct_policy_keys(self.PROFILE)
        block = fix_clash_dns_tun.build_dns_tun_block("127.0.0.1:1054", ["secret-node-a.example.invalid"], True, keys)
        fixed = fix_clash_dns_tun.patch_profile_content(self.PROFILE, block)
        audit2 = net_check.audit_clash_profile_text(fixed)
        self.assertEqual(audit2["missing_cn_direct_policy_count"], 0)
        self.assertEqual(audit2["missing_policy_count"], 0)
        self.assertEqual(audit2["cn_direct_policy_count"], len(keys))
        self.assertNotIn("secret-node-a.example.invalid", str(audit2))

        leaky = fixed.replace("    '+.cn': '223.5.5.5'\n", "    '+.cn': '223.5.5.5'\n    '+.claude.ai': '223.5.5.5'\n")
        audit3 = net_check.audit_clash_profile_text(leaky)
        self.assertEqual(audit3["sensitive_policy_hits"], ["+.claude.ai"])

    def test_audit_skips_cn_missing_when_not_using_relay(self) -> None:
        audit = net_check.audit_clash_profile_text(TestFixClashDnsTun.SAMPLE_PROFILE)
        self.assertEqual(audit["missing_cn_direct_policy_count"], 0)
        self.assertEqual(audit["cn_direct_policy_count"], 0)


class TestStartupDnsGuard(unittest.TestCase):
    def test_optimize_rules_moves_geoip_and_adds_no_resolve(self) -> None:
        body = (
            "  - 'GEOIP,CN,DIRECT'\n"
            "  - 'DOMAIN-SUFFIX,github.com,🚀 节点选择'\n"
            "  - 'IP-CIDR,91.108.4.0/22,🚀 节点选择'\n"
            "  - 'IP-CIDR,127.0.0.0/8,DIRECT'\n"
            "  - 'MATCH,🚀 节点选择'\n"
        )
        managed = "  # net-guard-google-begin\n  - 'IP-CIDR,1.1.1.1/32,🚀 节点选择,no-resolve'\n  # net-guard-google-end\n"
        out1 = startup_dns_guard._optimize_rules_section(body, managed)
        out2 = startup_dns_guard._optimize_rules_section(out1, managed)
        self.assertEqual(out1, out2)
        lines = out1.splitlines()
        idx_dom = next(i for i, l in enumerate(lines) if "github.com" in l)
        idx_geo = next(i for i, l in enumerate(lines) if "GEOIP,CN" in l)
        idx_loc = next(i for i, l in enumerate(lines) if "127.0.0.0/8" in l)
        self.assertLess(idx_dom, idx_geo)
        self.assertLess(idx_geo, idx_loc)
        self.assertIn("91.108.4.0/22,🚀 节点选择,no-resolve", out1)

    def test_detect_claude_policy_priority(self) -> None:
        p1 = "proxy-groups:\n  - name: '🚀 节点选择'\n  - name: '🤖 OpenAI'\n  - name: '🤖 Claude'\n"
        p2 = "proxy-groups:\n  - name: '🚀 节点选择'\n  - name: '🤖 OpenAI'\n"
        p3 = "proxy-groups:\n  - name: '🚀 节点选择'\n"
        self.assertEqual(startup_dns_guard.detect_claude_policy(p1), "🤖 Claude")
        self.assertEqual(startup_dns_guard.detect_claude_policy(p2), "🤖 OpenAI")
        self.assertEqual(startup_dns_guard.detect_claude_policy(p3), "🚀 节点选择")
        self.assertEqual(startup_dns_guard.detect_claude_policy(p2, override="自定义组"), "自定义组")


class TestScanNodes(unittest.TestCase):
    def test_should_skip_candidate_filters_restricted_and_placeholders(self) -> None:
        self.assertTrue(scan_nodes.should_skip_candidate("香港 01"))
        self.assertTrue(scan_nodes.should_skip_candidate("广州移动 01 | ws"))
        self.assertTrue(scan_nodes.should_skip_candidate("最新官网: example.invalid"))
        self.assertFalse(scan_nodes.should_skip_candidate("香港 01", include_restricted=True))
        self.assertFalse(scan_nodes.should_skip_candidate("新加坡 01"))
        self.assertFalse(scan_nodes.should_skip_candidate("日本 01"))

    def test_rank_node_result_prefers_clean_supported_owner(self) -> None:
        r_bad_owner = {"ok": True, "country": "JP", "claude_loc": "JP", "owner_region_restricted": True, "score": 80, "claude_ms": 200}
        r_good_owner = {"ok": True, "country": "SG", "claude_loc": "SG", "owner_region_restricted": False, "score": 75, "claude_ms": 300}
        r_fail = {"ok": False}
        ranked = sorted([r_fail, r_bad_owner, r_good_owner], key=scan_nodes.rank_node_result)
        self.assertIs(ranked[0], r_good_owner)
        self.assertIs(ranked[-1], r_fail)


class TestToggleTimezone(unittest.TestCase):
    def test_resolve_target_timezone_presets_and_iana(self) -> None:
        self.assertEqual(toggle_timezone.resolve_target_timezone("JP")[0], "Tokyo Standard Time")
        self.assertEqual(toggle_timezone.resolve_target_timezone("Asia/Singapore")[0], "Singapore Standard Time")
        self.assertEqual(toggle_timezone.resolve_target_timezone("CN")[0], "China Standard Time")
        with self.assertRaises(ValueError):
            toggle_timezone.resolve_target_timezone("Fake/Zone", {"Tokyo Standard Time", "China Standard Time"})

    def test_backup_preserves_original_across_multiple_switches(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            bak_path = Path(td) / "tz.json"
            first = toggle_timezone.save_original_backup(bak_path, "China Standard Time", "Tokyo Standard Time")
            self.assertEqual(first["original_tz_id"], "China Standard Time")
            second = toggle_timezone.save_original_backup(bak_path, "Tokyo Standard Time", "Singapore Standard Time")
            self.assertEqual(second["original_tz_id"], "China Standard Time")
            self.assertEqual(second["last_target_tz_id"], "Singapore Standard Time")
            third = toggle_timezone.save_original_backup(bak_path, "Singapore Standard Time", "Tokyo Standard Time", overwrite=True)
            self.assertEqual(third["original_tz_id"], "Singapore Standard Time")

    def test_mobile_guide_distinguishes_ios_and_android(self) -> None:
        ios_txt = toggle_timezone.format_mobile_guide("ios")
        android_txt = toggle_timezone.format_mobile_guide("android")
        self.assertIn("iOS", ios_txt)
        self.assertNotIn("adb shell", ios_txt)
        self.assertIn("Android", android_txt)
        self.assertIn("adb shell", android_txt)
        self.assertIn("恢复默认", ios_txt)
        self.assertIn("恢复默认", android_txt)


class TestToggleBrowserLang(unittest.TestCase):
    def test_resolve_and_primary_tag(self) -> None:
        self.assertEqual(toggle_browser_lang.resolve_target_languages("JP"), "ja-JP,ja,en-US,en")
        self.assertEqual(toggle_browser_lang.primary_lang_tag("ja-JP,ja,en-US,en"), "ja")
        self.assertEqual(toggle_browser_lang.primary_lang_tag("en-US,zh-CN"), "en")

    def test_write_preferences_only_updates_intl_and_backup_keeps_original(self) -> None:
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            pref = Path(td) / "Preferences"
            pref.write_text(json.dumps({"intl": {"accept_languages": "en-US,zh-CN"}, "bookmark_bar": {"show": True}}), encoding="utf-8")
            bak = Path(td) / "lang_bak.json"
            prof = [{"browser": "edge", "profile": "Default", "path": pref, "accept_languages": "en-US,zh-CN", "selected_languages": "en-US,zh-CN"}]
            toggle_browser_lang.save_profile_backup(bak, prof)
            toggle_browser_lang.write_preferences_languages(pref, "ja-JP,ja,en-US,en")
            updated = json.loads(pref.read_text(encoding="utf-8"))
            self.assertEqual(updated["intl"]["accept_languages"], "ja-JP,ja,en-US,en")
            self.assertEqual(updated["bookmark_bar"], {"show": True})
            # 再次保存不得覆盖最早的原始备份
            prof2 = [{"browser": "edge", "profile": "Default", "path": pref, "accept_languages": "ja-JP,ja,en-US,en", "selected_languages": "ja-JP,ja,en-US,en"}]
            saved = toggle_browser_lang.save_profile_backup(bak, prof2)
            self.assertEqual(saved["profiles"][str(pref)]["accept_languages"], "en-US,zh-CN")


class TestIpPurity(unittest.TestCase):
    def test_validate_public_ip_supports_v4_and_v6(self) -> None:
        self.assertEqual(ip_purity._validate_public_ip("8.8.8.8"), ("8.8.8.8", 4))
        self.assertEqual(ip_purity._validate_public_ip("2001:4860:4860::8888"), ("2001:4860:4860::8888", 6))
        self.assertEqual(ip_purity._validate_public_ip("192.168.1.1"), (None, None))
        self.assertEqual(ip_purity._validate_public_ip("not-an-ip"), (None, None))

    def test_judge_native_vs_broadcast_detects_rented_block(self) -> None:
        status, reason = ip_purity._judge_native_vs_broadcast(
            "JP",
            {"ok": True, "rir": "RIPE", "country": "JP", "name": "LRTC_INETNUM_RENT", "is_rented_block": True},
            "isp",
            "hosting",
        )
        self.assertEqual(status, "跨区广播/租用 IP")
        self.assertIn("RENT", reason)

    def test_extract_rdap_registrant_hint_no_pii(self) -> None:
        sample = {
            "entities": [
                {
                    "handle": "lir-hk-demo-1-MNT",
                    "roles": ["registrant"],
                    "vcardArray": ["vcard", [["email", {}, "text", "abuse@secret.example"]]],
                }
            ]
        }
        hint, cc = ip_purity._extract_rdap_registrant_hint(sample)
        self.assertEqual(hint, "lir-hk-demo-1-MNT")
        self.assertEqual(cc, "HK")
        self.assertNotIn("secret.example", hint)

    def test_spfbl_dynamic_ip_distinguished_from_listed(self) -> None:
        fake_doh = {"ok": True, "ms": 10.0, "data": {"Status": 0, "Answer": [{"type": 1, "data": "127.0.0.4"}]}}
        with mock.patch.object(ip_purity, "_query_doh_json", return_value=fake_doh):
            _, res = ip_purity._check_single_dnsbl("1.2.3.4", "dnsbl.spfbl.net", None, 3.0)
        self.assertEqual(res["state"], "DYNAMIC")


class TestNetCheck(unittest.TestCase):
    def test_parse_dns_txt_strings_and_extract_resolver(self) -> None:
        # 构造最小 TXT 响应包（含压缩指针 0xC00C）
        q = b"\x7c\x31\x81\x80\x00\x01\x00\x02\x00\x00\x00\x00\x03o-o\x06myaddr\x01l\x06google\x03com\x00\x00\x10\x00\x01"
        t1 = b"172.71.208.12"
        t2 = b"edns0-client-subnet 203.0.113.0/24"
        ans1 = b"\xc0\x0c\x00\x10\x00\x01\x00\x00\x00\x3c" + (len(t1) + 1).to_bytes(2, "big") + bytes([len(t1)]) + t1
        ans2 = b"\xc0\x0c\x00\x10\x00\x01\x00\x00\x00\x3c" + (len(t2) + 1).to_bytes(2, "big") + bytes([len(t2)]) + t2
        txts = net_check._parse_dns_txt_strings(q + ans1 + ans2)
        ip, ecs = net_check._extract_upstream_resolver_info(txts)
        self.assertEqual(ip, "172.71.208.12")
        self.assertEqual(ecs, "203.0.113.0/24")

    def test_audit_clash_profile_text_redacts_domains(self) -> None:
        audit = net_check.audit_clash_profile_text(TestFixClashDnsTun.SAMPLE_PROFILE)
        self.assertTrue(audit["only_domestic_nameservers"])
        self.assertEqual(audit["domain_proxy_count"], 2)
        self.assertEqual(audit["missing_policy_count"], 2)
        self.assertEqual(audit["ip_rules_missing_no_resolve"], 2)
        self.assertEqual(audit["domains_after_geoip_cn"], 1)
        self.assertFalse(audit["has_claude_rule"])
        # 严格脱敏：审计结果中不得出现代理节点真实域名
        self.assertNotIn("secret-node-a.example.invalid", str(audit))
        self.assertNotIn("secret-node-b.example.invalid", str(audit))

    def test_timezone_consistency(self) -> None:
        res_bad = net_check.check_timezone_consistency(8.0, "JP")
        self.assertTrue(res_bad["checked"])
        self.assertFalse(res_bad["consistent"])
        res_ok = net_check.check_timezone_consistency(9.0, "JP")
        self.assertTrue(res_ok["consistent"])


class TestAndroidAdbSupport(unittest.TestCase):
    def test_parse_adb_devices_only_online(self) -> None:
        sample = (
            "List of devices attached\n"
            "203.0.113.10:55555\tdevice product:demo model:DEMO_PHONE device:demo_dev transport_id:2\n"
            "ABCD1234\tunauthorized\n"
            "EFGH5678\toffline\n"
        )
        devices = android_adb_check.parse_adb_devices(sample)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["model"], "DEMO_PHONE")
        self.assertEqual(devices[0]["serial"], "203.0.113.10:55555")

    def test_mask_serial_and_backup_key_redact_ip(self) -> None:
        masked = android_adb_check.mask_serial("203.0.113.10:55555")
        self.assertEqual(masked, "203.0.x.x:55555")
        self.assertNotIn("113.10", masked)
        key = android_adb_check.device_backup_key("203.0.113.10:55555", "HW-DEMO-SERIAL")
        self.assertEqual(len(key), 12)
        self.assertNotIn("HW-DEMO-SERIAL", key)
        self.assertNotIn("203.0.113.10", key)

    def test_parse_vpn_connectivity_and_routes(self) -> None:
        conn_sample = (
            "NetworkAgentInfo{network{448} ni{VPN CONNECTED extra: VPN:com.v2ray.ang} "
            "LinkProperties{InterfaceName: tun0 DnsAddresses: [ /1.1.1.1, /1.0.0.1 ] } "
            "Score(Policies : VALIDATED)}\n"
        )
        vpn = android_adb_check.parse_vpn_connectivity(conn_sample)
        self.assertTrue(vpn["vpn_active"])
        self.assertEqual(vpn["interface"], "tun0")
        self.assertEqual(vpn["dns_addresses"], ["1.1.1.1", "1.0.0.1"])
        self.assertTrue(vpn["validated"])

        v4_rt = "0.0.0.0/5 dev tun0 table 1044 proto static scope link\n"
        v6_rt = (
            "default via fe80::1 dev wlan0 table 1026 proto ra\n"
            "unreachable default dev lo table 1044 proto static\n"
        )
        rt = android_adb_check.analyze_android_routes(v4_rt, v6_rt)
        self.assertTrue(rt["tun_v4_active"])
        self.assertTrue(rt["tun_v6_unreachable_guard"])
        self.assertEqual(rt["physical_v6_default_ifaces"], ["wlan0"])

    def test_classify_packages_and_timezone_match(self) -> None:
        pm = (
            "package:com.android.modulemetadata\n"
            "package:com.v2ray.ang\n"
            "package:com.UCMobile\n"
            "package:com.hihonor.baidu.browser\n"
        )
        cls = android_adb_check.classify_installed_packages(pm)
        self.assertEqual(cls["proxy_apps"], ["com.v2ray.ang"])
        self.assertEqual(cls["intl_browsers"], [])
        self.assertEqual(cls["cn_browsers"], ["com.UCMobile", "com.hihonor.baidu.browser"])
        self.assertFalse(cls["has_termux"])

        self.assertFalse(android_adb_check.check_android_timezone_match("Asia/Shanghai", "JP")["consistent"])
        self.assertTrue(android_adb_check.check_android_timezone_match("Asia/Tokyo", "JP")["consistent"])
        self.assertTrue(android_adb_check.check_android_timezone_match("America/New_York", "US")["consistent"])

    def test_parse_curl_probe_and_cf_trace(self) -> None:
        code, elapsed, rip = android_adb_check.parse_curl_probe_output("405 0.973s 198.51.100.2")
        self.assertEqual((code, elapsed, rip), (405, 0.973, "198.51.100.2"))
        trace = android_adb_check.parse_cf_trace("ip=198.51.100.3\nloc=JP\ncolo=NRT\n")
        self.assertEqual(trace["loc"], "JP")
        self.assertEqual(trace["colo"], "NRT")

    def test_android_timezone_resolve_and_backup_preserves_original(self) -> None:
        import json
        import tempfile

        self.assertEqual(toggle_timezone.resolve_android_iana_timezone("JP"), "Asia/Tokyo")
        self.assertEqual(toggle_timezone.resolve_android_iana_timezone("asia/singapore"), "Asia/Singapore")
        self.assertEqual(toggle_timezone.resolve_android_iana_timezone("Europe/Madrid"), "Europe/Madrid")
        with self.assertRaises(ValueError):
            toggle_timezone.resolve_android_iana_timezone("BAD TZ;rm -rf /")

        with tempfile.TemporaryDirectory() as td:
            bak = Path(td) / "android_tz_bak.json"
            toggle_timezone.save_android_backup(bak, "abc123def456", "DEMO Phone", "1", "Asia/Shanghai", "Asia/Tokyo")
            toggle_timezone.save_android_backup(bak, "abc123def456", "DEMO Phone", "0", "Asia/Tokyo", "America/Los_Angeles")
            data = json.loads(bak.read_text(encoding="utf-8"))
            entry = data["devices"]["abc123def456"]
            self.assertEqual(entry["original_auto_tz"], "1")
            self.assertEqual(entry["original_tz_id"], "Asia/Shanghai")
            self.assertEqual(entry["last_target_tz_id"], "America/Los_Angeles")
            toggle_timezone.mark_android_backup_restored(bak, "abc123def456")
            data2 = json.loads(bak.read_text(encoding="utf-8"))
            self.assertIn("restored_at", data2["devices"]["abc123def456"])


if __name__ == "__main__":
    unittest.main()
