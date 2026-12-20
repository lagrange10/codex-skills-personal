"""apply_direct_app.py 与 direct_apps.json 的全离线单元测试与跨模块集成测试。"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import apply_direct_app as ada  # noqa: E402
import fix_clash_dns_tun as fix  # noqa: E402
import startup_dns_guard as guard  # noqa: E402


SAMPLE_RELAY_PROFILE = """port: 7890
socks-port: 7891
allow-lan: false
mode: Rule
external-controller: '127.0.0.1:9090'
secret: 'SUPER_SECRET_TOKEN_999'
ipv6: false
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
    - '+.my-custom-cn.example.com'
  nameserver:
    - '127.0.0.1:1054'
  nameserver-policy:
    '+.cn': '223.5.5.5'
    'hidden-node.secret-airport.example': '223.5.5.5'
    '+.qq.com': '223.5.5.5'
tun:
  enable: true
  stack: gvisor
  dns-hijack:
    - '198.18.0.2:53'
    - 'any:53'
  auto-route: true
  auto-detect-interface: true
proxies:
  - {name: 'Node-A', type: ss, server: hidden-node.secret-airport.example, port: 443, cipher: aes-256-gcm, password: 'MY_PROXY_PASS_777'}
proxy-groups:
  - name: '🚀 节点选择'
    type: select
    proxies:
      - 'Node-A'
  - name: '🎯 全球直连'
    type: select
    proxies:
      - 'DIRECT'
rules:
  # net-guard-google-begin
  - 'IP-CIDR,1.1.1.1/32,🚀 节点选择,no-resolve'
  - 'DOMAIN,cloudflare-dns.com,🚀 节点选择'
  - 'DOMAIN-SUFFIX,claude.ai,🚀 节点选择'
  - 'DOMAIN-KEYWORD,google,🚀 节点选择'
  # net-guard-google-end
  - 'DOMAIN-SUFFIX,example-overseas.org,🚀 节点选择'
  - 'GEOIP,CN,🎯 全球直连'
  - 'MATCH,🚀 节点选择'
"""


SAMPLE_PLAIN_PROFILE = """port: 7890
mode: Rule
dns:
  enable: true
  listen: '127.0.0.1:1053'
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
  fake-ip-filter:
    - '*.lan'
  nameserver:
    - 'https://dns.alidns.com/dns-query'
    - '223.5.5.5'
proxies:
  - {name: 'Node-A', type: ss, server: 1.2.3.4, port: 443, cipher: aes-256-gcm, password: 'pass'}
proxy-groups:
  - name: '🚀 节点选择'
    type: select
    proxies:
      - 'Node-A'
rules:
  - 'RULE-SET,global,🚀 节点选择'
  - 'GEOIP,CN,DIRECT'
  - 'MATCH,🚀 节点选择'
"""


class TestDirectAppEngine(unittest.TestCase):
    def test_builtin_registry_and_external_extension(self) -> None:
        reg = ada.load_registry()
        self.assertIn("lol-cn", reg)
        self.assertIn("wechat-cn", reg)

        lol = reg["lol-cn"]
        self.assertIn("League of Legends.exe", lol.processes)
        self.assertIn("wegame.exe", lol.processes)
        self.assertNotIn("RiotClientServices.exe", lol.processes)
        self.assertNotIn("riotgames.com", lol.domains)
        self.assertIn("lol.qq.com", lol.domains)
        self.assertIn("+.lol.qq.com", lol.fake_ip_filter)
        self.assertIn("+.gcloudsdk.com", lol.fake_ip_filter)

        # 测试外部 --registry JSON 扩展新模板
        custom_data = {
            "$schema_version": "1.0",
            "apps": [
                {
                    "id": "demo-game-cn",
                    "name": "示例国服游戏",
                    "description": "外部模板扩展测试",
                    "processes": ["DemoGame.exe"],
                    "domains": ["demogame.example.net"],
                    "fake_ip_filter": ["+.demogame.example.net"],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            custom_path = Path(td) / "custom_apps.json"
            custom_path.write_text(json.dumps(custom_data, ensure_ascii=False), encoding="utf-8")
            ext_reg = ada.load_registry(extra_registries=[custom_path])
            self.assertIn("lol-cn", ext_reg)
            self.assertIn("demo-game-cn", ext_reg)
            self.assertEqual(ext_reg["demo-game-cn"].processes, ("DemoGame.exe",))

    def test_apply_lol_cn_three_layer_closure_and_order(self) -> None:
        reg = ada.load_registry()
        lol = reg["lol-cn"]

        updated, summary = ada.apply_templates_to_profile(SAMPLE_RELAY_PROFILE, [lol])
        self.assertTrue(summary["changed"])
        self.assertEqual(summary["relay_addr"], "127.0.0.1:1054")

        # 第 1 层：托管规则块紧跟在 # net-guard-google-end 之后，不破坏防送中规则
        lines = updated.splitlines()
        google_begin_idx = next(i for i, l in enumerate(lines) if l.strip() == "# net-guard-google-begin")
        google_end_idx = next(i for i, l in enumerate(lines) if l.strip() == "# net-guard-google-end")
        lol_start_idx = next(i for i, l in enumerate(lines) if l.strip() == "# net-guard-direct-app:lol-cn-start")
        lol_end_idx = next(i for i, l in enumerate(lines) if l.strip() == "# net-guard-direct-app:lol-cn-end")
        overseas_idx = next(i for i, l in enumerate(lines) if "example-overseas.org" in l)
        self.assertLess(google_begin_idx, google_end_idx)
        self.assertEqual(lol_start_idx, google_end_idx + 1)
        self.assertLess(lol_end_idx, overseas_idx)

        # 严格隔离国际服
        self.assertNotIn("RiotClientServices.exe", updated)
        self.assertNotIn("riotgames.com", updated)

        # 第 2 层：fake-ip-filter 全部写入且原有自定义项保留
        all_filters = {f.lower() for f in ada.extract_all_fake_ip_filters(updated)}
        for expected in lol.fake_ip_filter:
            self.assertIn(expected.lower(), all_filters)
        self.assertIn("+.my-custom-cn.example.com", all_filters)

        # 第 3 层：nameserver-policy 完整覆盖（含自动推导的 +.wegame.com / +.gcloudsdk.com 与父级 +.qq.com / +.cn）
        policy = ada.extract_nameserver_policy(updated)
        self.assertEqual(policy.get("+.wegame.com"), "223.5.5.5")
        self.assertEqual(policy.get("+.gcloudsdk.com"), "223.5.5.5")
        self.assertEqual(policy.get("+.qq.com"), "223.5.5.5")
        self.assertEqual(policy.get("+.cn"), "223.5.5.5")
        self.assertEqual(policy.get("hidden-node.secret-airport.example"), "223.5.5.5")

        # 完整度评估必须为 True
        status = ada.inspect_app_status(updated, lol)
        self.assertTrue(status["complete"])
        self.assertTrue(status["after_google_end"])
        self.assertEqual(status["rules"]["processes_missing"], [])
        self.assertEqual(status["rules"]["domains_missing"], [])
        self.assertEqual(status["fake_ip_filter"]["missing"], [])
        self.assertEqual(status["nameserver_policy"]["missing"], [])

    def test_apply_idempotency_and_multi_template_remove(self) -> None:
        reg = ada.load_registry()
        lol = reg["lol-cn"]
        wechat = reg["wechat-cn"]

        once, s1 = ada.apply_templates_to_profile(SAMPLE_RELAY_PROFILE, [lol])
        self.assertTrue(s1["changed"])
        twice, s2 = ada.apply_templates_to_profile(once, [lol])
        self.assertFalse(s2["changed"])
        self.assertEqual(once, twice)

        # 追加第二个模板 wechat-cn，再单独移除 lol-cn
        both, _ = ada.apply_templates_to_profile(once, [wechat])
        self.assertEqual(ada.extract_managed_app_ids(both), ["lol-cn", "wechat-cn"])

        after_rm, rm_summary = ada.remove_templates_from_profile(both, ["lol-cn"], registry=reg)
        self.assertTrue(rm_summary["changed"])
        self.assertEqual(ada.extract_managed_app_ids(after_rm), ["wechat-cn"])
        self.assertNotIn("# net-guard-direct-app:lol-cn-start", after_rm)
        self.assertNotIn("League of Legends.exe", after_rm)

        # lol-cn 专属 fake-ip-filter 与 nameserver-policy 已被清理，wechat-cn 与原有自定义项保留
        filters_after = {f.lower() for f in ada.extract_all_fake_ip_filters(after_rm)}
        self.assertNotIn("+.lol.qq.com", filters_after)
        self.assertNotIn("+.gcloudsdk.com", filters_after)
        self.assertIn("+.my-custom-cn.example.com", filters_after)
        self.assertIn("+.weixin.qq.com", filters_after)

        policy_after = ada.extract_nameserver_policy(after_rm)
        self.assertNotIn("+.wegame.com", policy_after)
        self.assertNotIn("+.gcloudsdk.com", policy_after)
        self.assertTrue(ada.inspect_app_status(after_rm, wechat)["complete"])

        # 重复移除 lol-cn 幂等无变更
        after_rm2, rm_summary2 = ada.remove_templates_from_profile(after_rm, ["lol-cn"], registry=reg)
        self.assertFalse(rm_summary2["changed"])
        self.assertEqual(after_rm, after_rm2)

    def test_plain_profile_without_google_marker_or_relay(self) -> None:
        reg = ada.load_registry()
        lol = reg["lol-cn"]

        updated, summary = ada.apply_templates_to_profile(SAMPLE_PLAIN_PROFILE, [lol])
        self.assertIsNone(summary["relay_addr"])
        # 保留原普通 nameserver 不被覆盖
        self.assertIn("https://dns.alidns.com/dns-query", updated)

        # 托管块位于 RULE-SET/GEOIP/MATCH 之前
        lines = updated.splitlines()
        lol_start = next(i for i, l in enumerate(lines) if l.strip() == "# net-guard-direct-app:lol-cn-start")
        rule_set = next(i for i, l in enumerate(lines) if "RULE-SET,global" in l)
        self.assertLess(lol_start, rule_set)

        # 三层闭环全部达标
        st = ada.inspect_app_status(updated, lol)
        self.assertTrue(st["complete"])
        self.assertIsNone(st["after_google_end"])

        # 干净移除
        cleaned, _ = ada.remove_templates_from_profile(updated, ["lol-cn"], registry=reg)
        self.assertEqual(ada.extract_managed_app_ids(cleaned), [])
        self.assertNotIn("+.lol.qq.com", cleaned)
        self.assertIn("https://dns.alidns.com/dns-query", cleaned)

    def test_fail_closed_rejects_sensitive_intl_and_wildcards(self) -> None:
        bad_cases = [
            ("敏感域名 google.com", dict(processes=("App.exe",), domains=("google.com",), fake_ip_filter=())),
            ("敏感域名 openai.com", dict(processes=("App.exe",), domains=("api.openai.com",), fake_ip_filter=())),
            ("敏感域名 claude.ai", dict(processes=("App.exe",), domains=("claude.ai",), fake_ip_filter=())),
            ("敏感域名 anthropic.com", dict(processes=("App.exe",), domains=("anthropic.com",), fake_ip_filter=())),
            ("敏感域名 github.com", dict(processes=("App.exe",), domains=("github.com",), fake_ip_filter=())),
            ("敏感域名 cloudflare.com", dict(processes=("App.exe",), domains=("cloudflare.com",), fake_ip_filter=())),
            ("国际服域名 riotgames.com", dict(processes=("App.exe",), domains=("riotgames.com",), fake_ip_filter=())),
            ("国际服域名 playvalorant.com", dict(processes=("App.exe",), domains=("playvalorant.com",), fake_ip_filter=())),
            ("国际服共用进程 RiotClientServices.exe", dict(processes=("RiotClientServices.exe",), domains=("lol.qq.com",), fake_ip_filter=())),
            ("国际服反作弊进程 vgc.exe", dict(processes=("vgc.exe",), domains=("lol.qq.com",), fake_ip_filter=())),
            ("宽泛通配 fake-ip-filter *", dict(processes=("App.exe",), domains=("lol.qq.com",), fake_ip_filter=("*",))),
            ("敏感 fake-ip-filter +.google.com", dict(processes=("App.exe",), domains=("lol.qq.com",), fake_ip_filter=("+.google.com",))),
            ("敏感 fake-ip-filter +.riotgames.com", dict(processes=("App.exe",), domains=("lol.qq.com",), fake_ip_filter=("+.riotgames.com",))),
        ]
        for label, kwargs in bad_cases:
            with self.subTest(case=label):
                tpl = ada.DirectAppTemplate(id="bad-test", name="Bad", description="test", **kwargs)
                with self.assertRaises(ValueError):
                    ada.validate_app_template(tpl)
                with self.assertRaises(ValueError):
                    ada.apply_templates_to_profile(SAMPLE_RELAY_PROFILE, [tpl])

        # 外部 JSON 含敏感域名时，load_registry 也必须 Fail-Closed 报错
        bad_json = {
            "apps": [
                {
                    "id": "bad-ext",
                    "name": "Bad Ext",
                    "processes": ["Demo.exe"],
                    "domains": ["riotgames.com"],
                    "fake_ip_filter": ["+.riotgames.com"],
                }
            ]
        }
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.json"
            p.write_text(json.dumps(bad_json), encoding="utf-8")
            with self.assertRaises(ValueError):
                ada.load_registry(extra_registries=[p])

    def test_integration_preserved_by_fix_clash_dns_tun_and_startup_guard(self) -> None:
        """关键集成测试：应用 lol-cn 后再跑 fix_clash_dns_tun 与 startup_dns_guard，三层必须 100% 完整保留。"""
        reg = ada.load_registry()
        lol = reg["lol-cn"]

        # 1. 先应用 lol-cn
        after_app, _ = ada.apply_templates_to_profile(SAMPLE_RELAY_PROFILE, [lol], relay_override="127.0.0.1:1054")
        self.assertTrue(ada.inspect_app_status(after_app, lol)["complete"])

        # 2. 真实调用 fix_clash_dns_tun 的完整转换管线重生成 ipv6/dns/tun 区块
        proxy_domains = fix.extract_domain_proxy_servers(after_app)
        custom_filters = fix.extract_custom_fake_ip_filters(after_app)
        cn_keys = fix.build_cn_direct_policy_keys(after_app)
        rebuilt_block = fix.build_dns_tun_block(
            relay_addr="127.0.0.1:1054",
            direct_policy_domains=proxy_domains,
            include_cn_policy=True,
            cn_direct_domains=cn_keys,
            extra_fake_ip_filters=custom_filters,
        )
        after_fix = fix.patch_profile_content(after_app, rebuilt_block)

        # 验证字节级幂等且三层 100% 保留
        self.assertEqual(after_app, after_fix)
        st_after_fix = ada.inspect_app_status(after_fix, lol)
        self.assertTrue(st_after_fix["complete"])
        for flt in lol.fake_ip_filter:
            self.assertIn(flt, custom_filters)
        self.assertIn("+.wegame.com", cn_keys)
        self.assertIn("+.gcloudsdk.com", cn_keys)

        # 3. 再模拟 startup_dns_guard._optimize_rules_section 刷新 Google 防送中块
        marker = "rules:\n"
        prefix, rules_body = after_fix.split(marker, 1)
        managed_google = (
            guard.START
            + "".join(guard.DOH_RULES)
            + "  - 'DOMAIN-SUFFIX,claude.ai,🚀 节点选择'\n"
            + "  - 'DOMAIN-KEYWORD,google,🚀 节点选择'\n"
            + guard.END
        )
        new_rules_body = guard._optimize_rules_section(rules_body, managed_google)
        after_guard = prefix + marker + new_rules_body

        st_after_guard = ada.inspect_app_status(after_guard, lol)
        self.assertTrue(st_after_guard["complete"])
        self.assertTrue(st_after_guard["after_google_end"])

    def test_cli_dry_run_sanitization_apply_and_restore(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            clash_dir = Path(td)
            profiles_dir = clash_dir / "profiles"
            profiles_dir.mkdir()
            profile = profiles_dir / "1700000000000.yml"
            profile.write_text(SAMPLE_RELAY_PROFILE, encoding="utf-8")
            (profiles_dir / "list.yml").write_text(
                "files:\n  - time: 1700000000000.yml\nindex: 0\n",
                encoding="utf-8",
            )

            def run_cli(cli_args: list[str]) -> tuple[int, str]:
                buf = io.StringIO()
                with mock.patch.object(ada, "find_clash_executable", return_value=None):
                    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                        rc = ada.main(cli_args)
                return rc, buf.getvalue()

            # 1. --list
            rc, out = run_cli(["--list"])
            self.assertEqual(rc, 0)
            self.assertIn("lol-cn", out)
            self.assertIn("wechat-cn", out)

            # 2. --status（脱敏检查）
            rc, out = run_cli(["--status", "--clash-dir", str(clash_dir)])
            self.assertEqual(rc, 0)
            for secret_str in ("SUPER_SECRET_TOKEN_999", "hidden-node.secret-airport.example", "MY_PROXY_PASS_777"):
                self.assertNotIn(secret_str, out)

            # 3. --apply lol-cn --dry-run（脱敏且不写盘）
            rc, out = run_cli(["--apply", "lol-cn", "--dry-run", "--clash-dir", str(clash_dir)])
            self.assertEqual(rc, 0)
            self.assertIn("League of Legends.exe", out)
            for secret_str in ("SUPER_SECRET_TOKEN_999", "hidden-node.secret-airport.example", "MY_PROXY_PASS_777"):
                self.assertNotIn(secret_str, out)
            self.assertEqual(profile.read_text(encoding="utf-8"), SAMPLE_RELAY_PROFILE)

            # 4. --apply lol-cn --no-reload（真实写临时文件 + 自动备份）
            rc, out = run_cli(["--apply", "lol-cn", "--no-reload", "--clash-dir", str(clash_dir)])
            self.assertEqual(rc, 0)
            baks = list(profiles_dir.glob("*.before-direct-app-*.bak"))
            self.assertEqual(len(baks), 1)
            applied_text = profile.read_text(encoding="utf-8")
            self.assertIn("# net-guard-direct-app:lol-cn-start", applied_text)

            # 5. --status --json 检查完整闭环
            rc, out = run_cli(["--status", "--json", "--clash-dir", str(clash_dir)])
            self.assertEqual(rc, 0)
            st_json = json.loads(out)
            self.assertEqual(st_json["enabled_ids"], ["lol-cn"])
            self.assertTrue(st_json["templates"][0]["complete"])

            # 6. --restore 一键回滚
            rc, out = run_cli(["--restore", str(baks[0]), "--no-reload", "--clash-dir", str(clash_dir)])
            self.assertEqual(rc, 0)
            self.assertEqual(profile.read_text(encoding="utf-8"), SAMPLE_RELAY_PROFILE)

    def test_clash_syntax_validation_failure_aborts_without_modifying_profile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            clash_dir = Path(td)
            profiles_dir = clash_dir / "profiles"
            profiles_dir.mkdir()
            profile = profiles_dir / "active.yml"
            profile.write_text(SAMPLE_RELAY_PROFILE, encoding="utf-8")
            fake_exe = clash_dir / "clash-win64.exe"
            fake_exe.write_bytes(b"")

            failed_proc = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="syntax error")
            with mock.patch.object(ada.subprocess, "run", return_value=failed_proc):
                with self.assertRaises(RuntimeError):
                    ada._validate_and_write_profile(clash_dir, profile, "invalid: [", clash_exe=fake_exe)

            # 原文件未被改动，无临时候选文件与多余备份残留
            self.assertEqual(profile.read_text(encoding="utf-8"), SAMPLE_RELAY_PROFILE)
            self.assertEqual(list(profiles_dir.glob("*.direct-app-candidate")), [])
            self.assertEqual(list(profiles_dir.glob("*.before-direct-app-*.bak")), [])


if __name__ == "__main__":
    unittest.main()
