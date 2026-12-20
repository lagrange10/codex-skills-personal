"""route_bypass.py 物理路由旁路引擎的全离线单元测试。"""

from __future__ import annotations

import base64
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

import route_bypass as rb  # noqa: E402


SAMPLE_ADAPTERS = [
    {
        "Name": "Clash",
        "InterfaceDescription": "Clash Tunnel",
        "InterfaceIndex": 40,
        "Status": "Up",
        "LinkSpeed": "100 Gbps",
        "MediaType": "IP",
        "PhysicalMediaType": "Unspecified",
        "ConnectorPresent": False,
        "PnPDeviceID": "SWD\\Wintun\\{11111111-2222-3333-4444-555555555555}",
    },
    {
        "Name": "VMware Network Adapter VMnet8",
        "InterfaceDescription": "VMware Virtual Ethernet Adapter for VMnet8",
        "InterfaceIndex": 19,
        "Status": "Up",
        "LinkSpeed": "100 Mbps",
        "MediaType": "802.3",
        "PhysicalMediaType": "802.3",
        "ConnectorPresent": False,
        "PnPDeviceID": "ROOT\\VMWARE\\0001",
    },
    {
        "Name": "vEthernet (WSL (Hyper-V firewall))",
        "InterfaceDescription": "Hyper-V Virtual Ethernet Adapter",
        "InterfaceIndex": 25,
        "Status": "Up",
        "LinkSpeed": "10 Gbps",
        "MediaType": "802.3",
        "PhysicalMediaType": "Unspecified",
        "ConnectorPresent": False,
        "PnPDeviceID": None,
    },
    {
        "Name": "蓝牙网络连接",
        "InterfaceDescription": "Bluetooth Device (Personal Area Network)",
        "InterfaceIndex": 4,
        "Status": "Up",
        "LinkSpeed": "3 Mbps",
        "MediaType": "802.3",
        "PhysicalMediaType": "BlueTooth",
        "ConnectorPresent": False,
        "PnPDeviceID": "BTH\\MS_BTHPAN\\0",
    },
    {
        "Name": "WLAN",
        "InterfaceDescription": "RZ616 Wi-Fi 6E 160MHz",
        "InterfaceIndex": 5,
        "Status": "Up",
        "LinkSpeed": "866.7 Mbps",
        "MediaType": "Native 802.11",
        "PhysicalMediaType": "Native 802.11",
        "ConnectorPresent": True,
        "PnPDeviceID": "PCI\\VEN_14C3&DEV_0616",
    },
    {
        "Name": "以太网",
        "InterfaceDescription": "Realtek Gaming 2.5GbE Family Controller",
        "InterfaceIndex": 7,
        "Status": "Up",
        "LinkSpeed": "1 Gbps",
        "MediaType": "802.3",
        "PhysicalMediaType": "802.3",
        "ConnectorPresent": True,
        "PnPDeviceID": "PCI\\VEN_10EC&DEV_8125",
    },
]

SAMPLE_DEFAULT_ROUTES = [
    {
        "DestinationPrefix": "0.0.0.0/0",
        "InterfaceIndex": 40,
        "InterfaceAlias": "Clash",
        "NextHop": "198.18.0.2",
        "RouteMetric": 0,
        "InterfaceMetric": 1,
    },
    {
        "DestinationPrefix": "0.0.0.0/0",
        "InterfaceIndex": 19,
        "InterfaceAlias": "VMware Network Adapter VMnet8",
        "NextHop": "192.168.180.1",
        "RouteMetric": 0,
        "InterfaceMetric": 5,
    },
    {
        "DestinationPrefix": "0.0.0.0/0",
        "InterfaceIndex": 25,
        "InterfaceAlias": "vEthernet (WSL (Hyper-V firewall))",
        "NextHop": "172.25.0.1",
        "RouteMetric": 0,
        "InterfaceMetric": 5,
    },
    {
        "DestinationPrefix": "0.0.0.0/0",
        "InterfaceIndex": 5,
        "InterfaceAlias": "WLAN",
        "NextHop": "192.168.71.1",
        "RouteMetric": 0,
        "InterfaceMetric": 45,
    },
    {
        "DestinationPrefix": "0.0.0.0/0",
        "InterfaceIndex": 7,
        "InterfaceAlias": "以太网",
        "NextHop": "192.168.71.1",
        "RouteMetric": 0,
        "InterfaceMetric": 25,
    },
]


class TestFailClosedCidrGate(unittest.TestCase):
    def test_accepts_valid_cn_game_cidrs_and_normalizes_host_bits(self) -> None:
        valid_cases = [
            ("14.18.0.0/16", "14.18.0.0/16"),
            ("14.18.192.165/16", "14.18.0.0/16"),
            ("14.116.237.143/32", "14.116.237.143/32"),
            ("183.47.100.81/24", "183.47.100.0/24"),
            ("119.147.0.0/16", "119.147.0.0/16"),
            ("58.251.0.0/16", "58.251.0.0/16"),
            ("183.192.0.0/12", "183.192.0.0/12"),
        ]
        for raw, expected in valid_cases:
            with self.subTest(raw=raw):
                net = rb.validate_bypass_cidr(raw)
                self.assertEqual(str(net), expected)

    def test_rejects_too_broad_cidrs(self) -> None:
        for bad in ("0.0.0.0/0", "14.0.0.0/8", "14.0.0.0/10", "14.0.0.0/11", "183.0.0.0/9"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    rb.validate_bypass_cidr(bad)

    def test_rejects_non_public_and_fake_ip_cidrs(self) -> None:
        non_public = (
            "10.0.0.0/16",
            "172.16.0.0/16",
            "172.31.10.0/24",
            "192.168.1.0/24",
            "127.0.0.0/16",
            "169.254.0.0/16",
            "100.64.0.0/16",
            "100.100.0.0/16",
            "198.18.0.0/16",
            "198.19.10.0/24",
            "224.0.0.0/16",
            "240.0.0.0/16",
            "0.0.0.0/16",
            "192.0.2.0/24",
        )
        for bad in non_public:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    rb.validate_bypass_cidr(bad)

    def test_rejects_overseas_protected_overlaps(self) -> None:
        overseas = (
            "8.8.8.8/32",
            "8.8.0.0/16",
            "142.250.0.0/16",
            "172.217.160.0/24",
            "1.1.1.1/32",
            "1.0.0.1/32",
            "1.0.0.0/16",
            "104.16.0.0/16",
            "162.159.0.0/16",
            "160.79.104.0/24",
            "160.79.0.0/16",
            "140.82.112.0/20",
            "20.27.177.113/32",
            "20.27.0.0/16",
            "104.160.131.0/24",
            "192.207.0.0/16",
            "162.249.72.0/24",
        )
        for bad in overseas:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    rb.validate_bypass_cidr(bad)

    def test_rejects_malformed_and_ipv6(self) -> None:
        for bad in ("", "14.18.192.165", "not-a-cidr", "240e::/32", "2001:db8::/32", "999.1.1.0/24"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    rb.validate_bypass_cidr(bad)


class TestRegistryLoading(unittest.TestCase):
    def test_builtin_registry_loads_lol_cn_and_passes_gate(self) -> None:
        reg = rb.load_bypass_registry()
        self.assertIn("lol-cn", reg)
        self.assertNotIn("wechat-cn", reg)
        lol = reg["lol-cn"]
        self.assertGreaterEqual(len(lol.bypass_cidrs), 10)
        self.assertLessEqual(len(lol.bypass_cidrs), 20)
        self.assertIn("14.18.0.0/16", lol.bypass_cidrs)
        self.assertIn("14.116.0.0/16", lol.bypass_cidrs)
        self.assertIn("183.47.0.0/16", lol.bypass_cidrs)
        self.assertIn("gpp-hn1-3.lol.qq.com", lol.probe_domains)
        # 逐条验证全部通过安全闸门
        for cidr in lol.bypass_cidrs:
            rb.validate_bypass_cidr(cidr)

    def test_external_registry_fail_closed_on_overseas_cidr(self) -> None:
        bad_reg = {
            "apps": [
                {
                    "id": "bad-app",
                    "name": "Bad App",
                    "bypass_cidrs": ["14.18.0.0/16", "142.250.0.0/16"],
                }
            ]
        }
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad_reg.json"
            p.write_text(json.dumps(bad_reg, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ValueError):
                rb.load_bypass_registry(extra_registries=[p])


class TestPhysicalGatewaySelection(unittest.TestCase):
    def test_excludes_virtual_adapters_and_selects_lowest_metric_physical(self) -> None:
        gw = rb.select_physical_gateway(SAMPLE_ADAPTERS, SAMPLE_DEFAULT_ROUTES)
        self.assertIsNotNone(gw)
        assert gw is not None
        self.assertEqual(gw.adapter_name, "以太网")
        self.assertEqual(gw.interface_index, 7)
        self.assertEqual(gw.next_hop, "192.168.71.1")

    def test_prefers_wired_when_total_metric_ties(self) -> None:
        tied_routes = [
            {
                "DestinationPrefix": "0.0.0.0/0",
                "InterfaceIndex": 5,
                "InterfaceAlias": "WLAN",
                "NextHop": "192.168.1.1",
                "RouteMetric": 0,
                "InterfaceMetric": 25,
            },
            {
                "DestinationPrefix": "0.0.0.0/0",
                "InterfaceIndex": 7,
                "InterfaceAlias": "以太网",
                "NextHop": "192.168.1.1",
                "RouteMetric": 0,
                "InterfaceMetric": 25,
            },
        ]
        gw = rb.select_physical_gateway(SAMPLE_ADAPTERS, tied_routes)
        self.assertIsNotNone(gw)
        assert gw is not None
        self.assertEqual(gw.adapter_name, "以太网")

    def test_adapter_override_selects_explicit_adapter(self) -> None:
        gw = rb.select_physical_gateway(SAMPLE_ADAPTERS, SAMPLE_DEFAULT_ROUTES, adapter_override="WLAN")
        self.assertIsNotNone(gw)
        assert gw is not None
        self.assertEqual(gw.adapter_name, "WLAN")
        self.assertEqual(gw.interface_index, 5)

        missing = rb.select_physical_gateway(SAMPLE_ADAPTERS, SAMPLE_DEFAULT_ROUTES, adapter_override="不存在网卡")
        self.assertIsNone(missing)

    def test_ignores_only_virtual_or_fakeip_routes(self) -> None:
        only_virtual = [r for r in SAMPLE_DEFAULT_ROUTES if r["InterfaceIndex"] in (40, 19, 25)]
        self.assertIsNone(rb.select_physical_gateway(SAMPLE_ADAPTERS, only_virtual))


class TestPlanScriptAndCliLifecycle(unittest.TestCase):
    def test_apply_ps_script_uses_only_active_store_never_persistent(self) -> None:
        gw = rb.PhysicalGateway(adapter_name="以太网", interface_index=7, next_hop="192.168.71.1")
        plan = rb.build_apply_route_plan(
            app_ids=["lol-cn"],
            extra_cidrs=[],
            target_cidrs=["14.18.0.0/16", "14.116.0.0/16"],
            sources={"14.18.0.0/16": "template:lol-cn", "14.116.0.0/16": "template:lol-cn"},
            gateway=gw,
            previous_state={"managed_cidrs": ["183.60.0.0/16", "14.18.0.0/16"]},
        )
        self.assertEqual(plan["remove_stale_cidrs"], ["183.60.0.0/16"])
        ps = rb.build_apply_routes_ps_script(plan)
        self.assertIn("-PolicyStore ActiveStore", ps)
        self.assertIn("-RouteMetric 5", ps)
        self.assertIn("14.18.0.0/16", ps)
        self.assertIn("183.60.0.0/16", ps)
        self.assertNotIn("PersistentStore", ps)
        self.assertNotIn("route -p", ps.lower())

    def test_cli_apply_sync_clear_and_state_persistence(self) -> None:
        gw1 = rb.PhysicalGateway(adapter_name="以太网", interface_index=7, next_hop="192.168.71.1")
        gw2 = rb.PhysicalGateway(adapter_name="WLAN", interface_index=5, next_hop="192.168.10.1")

        def run_cli(cli_args: list[str], *, gw=gw1, admin=True) -> tuple[int, str]:
            buf = io.StringIO()
            fake_exec_apply = lambda plan: {
                "ok": True,
                "succeeded": len(plan["upsert_cidrs"]),
                "failed": 0,
                "results": [
                    {"action": "upsert", "cidr": c, "ok": True, "message": "ok"}
                    for c in plan["upsert_cidrs"]
                ],
            }
            fake_verify = lambda cidrs, physical_gateway=None: [
                {
                    "cidr": c,
                    "sample_ip": rb.representative_ip_for_cidr(c),
                    "matched_prefix": c,
                    "interface_index": physical_gateway.interface_index if physical_gateway else 7,
                    "interface_alias": physical_gateway.adapter_name if physical_gateway else "以太网",
                    "next_hop": physical_gateway.next_hop if physical_gateway else "192.168.71.1",
                    "route_metric": 5,
                    "hits_physical": True,
                }
                for c in cidrs
            ]
            fake_clear = lambda plan: {
                "ok": True,
                "succeeded": len(plan["remove_cidrs"]),
                "failed": 0,
                "results": [
                    {"action": "remove", "cidr": c, "ok": True, "removed": 1, "message": "removed"}
                    for c in plan["remove_cidrs"]
                ],
            }
            with (
                mock.patch.object(rb, "resolve_physical_gateway", return_value=gw),
                mock.patch.object(rb, "is_admin", return_value=admin),
                mock.patch.object(rb, "execute_apply_route_plan", side_effect=fake_exec_apply),
                mock.patch.object(rb, "verify_routes_with_find_netroute", side_effect=fake_verify),
                mock.patch.object(rb, "execute_clear_route_plan", side_effect=fake_clear),
                mock.patch.object(rb, "query_scheduled_task", return_value={"installed": False}),
            ):
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                    rc = rb.main(cli_args)
            return rc, buf.getvalue()

        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "route_bypass_state.json"
            json_out = Path(td) / "out.json"

            # 1. 空状态执行 --sync：安静退出返回 0，不写状态文件
            rc, out = run_cli(["--sync", "--state-file", str(state_file), "--no-probe-domains"])
            self.assertEqual(rc, 0)
            self.assertFalse(state_file.exists())

            # 2. --apply lol-cn --dry-run：预览不落盘
            rc, out = run_cli(
                ["--apply", "lol-cn", "--dry-run", "--no-probe-domains", "--state-file", str(state_file), "--json-out", str(json_out)]
            )
            self.assertEqual(rc, 0)
            self.assertIn("ActiveStore", out)
            self.assertFalse(state_file.exists())
            dry_payload = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(dry_payload["mode"], "apply-dry-run")
            self.assertIn("14.18.0.0/16", dry_payload["plan"]["upsert_cidrs"])

            # 3. --apply 非法海外 extra-cidr：Fail-Closed 返回 2
            rc, out = run_cli(
                ["--apply", "lol-cn", "--extra-cidr", "8.8.8.0/24", "--no-probe-domains", "--state-file", str(state_file)]
            )
            self.assertEqual(rc, 2)
            self.assertFalse(state_file.exists())

            # 4. 非管理员 + --no-uac：返回 1 且不落盘
            rc, out = run_cli(
                ["--apply", "lol-cn", "--no-uac", "--no-probe-domains", "--state-file", str(state_file)],
                admin=False,
            )
            self.assertEqual(rc, 1)
            self.assertFalse(state_file.exists())

            # 5. 正式 --apply lol-cn + 合规 extra-cidr：写入状态并验证
            rc, out = run_cli(
                ["--apply", "lol-cn", "--extra-cidr", "119.29.0.0/16", "--no-probe-domains", "--state-file", str(state_file)]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(state_file.exists())
            st = rb.load_state(state_file)
            self.assertEqual(st["enabled_apps"], ["lol-cn"])
            self.assertEqual(st["extra_cidrs"], ["119.29.0.0/16"])
            self.assertEqual(st["adapter_name"], "以太网")
            self.assertEqual(st["next_hop"], "192.168.71.1")
            self.assertIn("14.18.0.0/16", st["managed_cidrs"])
            self.assertIn("119.29.0.0/16", st["managed_cidrs"])

            # 6. 模拟切 Wi-Fi / 换网关后执行 --sync：状态更新为新网关
            rc, out = run_cli(
                ["--sync", "--no-probe-domains", "--state-file", str(state_file)],
                gw=gw2,
            )
            self.assertEqual(rc, 0)
            st2 = rb.load_state(state_file)
            self.assertEqual(st2["adapter_name"], "WLAN")
            self.assertEqual(st2["interface_index"], 5)
            self.assertEqual(st2["next_hop"], "192.168.10.1")
            self.assertEqual(st2["enabled_apps"], ["lol-cn"])

            # 7. --clear：清理并清空状态
            rc, out = run_cli(["--clear", "--state-file", str(state_file)])
            self.assertEqual(rc, 0)
            st3 = rb.load_state(state_file)
            self.assertEqual(st3["enabled_apps"], [])
            self.assertEqual(st3["extra_cidrs"], [])
            self.assertEqual(st3["managed_cidrs"], [])


class TestProbeLolLogs(unittest.TestCase):
    def test_extracts_peer_addresses_skips_fake_ip_and_computes_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            logs_dir = Path(td) / "GameLogs"
            game1 = logs_dir / "2026-12-20T20-00-00"
            game2 = logs_dir / "2026-12-20T21-00-00"
            game1.mkdir(parents=True)
            game2.mkdir(parents=True)

            (game1 / "2026-12-20T20-00-00_netstats.csv").write_text(
                "game.time,network.peer_address,network.ping\n"
                "10.0,14.18.192.165,30\n"
                "20.0,14.18.192.165,31\n"
                "30.0,198.18.0.206,35\n",
                encoding="utf-8",
            )
            (game2 / "2026-12-20T21-00-00_netstats.csv").write_text(
                "game.time,network.peer_address,network.ping\n"
                "10.0,14.116.237.236:39711,29\n"
                "20.0,113.105.12.34,32\n",
                encoding="utf-8",
            )
            (game2 / "2026-12-20T21-00-00_r3dlog.txt").write_text(
                "Connecting to gpp-hn1-3.lol.qq.com:39711\n",
                encoding="utf-8",
            )

            report = rb.probe_lol_logs(
                logs_dir,
                bypass_cidrs=("14.18.0.0/16", "14.116.0.0/16"),
                enable_dns_probe=False,
            )
            self.assertEqual(report["netstats_files"], 2)
            self.assertEqual(report["public_ip_count"], 3)
            self.assertEqual(report["covered_ip_count"], 2)
            self.assertEqual(report["uncovered_ip_count"], 1)
            self.assertAlmostEqual(report["ip_coverage_pct"], 66.67, places=2)
            self.assertAlmostEqual(report["sample_coverage_pct"], 75.0, places=2)

            # 198.18.0.206 被识别为 Fake-IP 并跳过
            self.assertEqual(len(report["skipped_non_public_ips"]), 1)
            self.assertEqual(report["skipped_non_public_ips"][0]["ip"], "198.18.0.206")

            # 未覆盖 IP 推荐合规 /16
            self.assertEqual(report["uncovered_ips"][0]["ip"], "113.105.12.34")
            self.assertEqual(report["uncovered_ips"][0]["recommended_cidr"], "113.105.0.0/16")
            self.assertTrue(report["uncovered_ips"][0]["safe"])
            self.assertEqual(report["recommended_cidrs"][0]["cidr"], "113.105.0.0/16")
            self.assertIn("gpp-hn1-3.lol.qq.com", report["observed_domains"])


class TestTaskAndPowerShellEncoding(unittest.TestCase):
    def test_scheduled_task_commands(self) -> None:
        fake_py = r"C:\Python311\pythonw.exe"
        fake_script = Path(r"E:\tools\route_bypass.py")
        cmd_install = rb.build_task_command("install", script_path=fake_script, pythonw_path=fake_py)
        self.assertEqual(cmd_install[:4], ["schtasks", "/Create", "/TN", rb.TASK_NAME])
        self.assertIn("/SC", cmd_install)
        self.assertIn("ONLOGON", cmd_install)
        self.assertIn("/DELAY", cmd_install)
        self.assertIn("0000:30", cmd_install)
        self.assertIn("/RL", cmd_install)
        self.assertIn("HIGHEST", cmd_install)
        tr = cmd_install[cmd_install.index("/TR") + 1]
        self.assertIn("pythonw.exe", tr)
        self.assertIn("route_bypass.py", tr)
        self.assertIn("--sync", tr)
        self.assertIn("--no-uac", tr)

        cmd_uninstall = rb.build_task_command("uninstall")
        self.assertEqual(cmd_uninstall, ["schtasks", "/Delete", "/TN", rb.TASK_NAME, "/F"])

    def test_powershell_utf16le_encoded_command_preserves_chinese_adapter_name(self) -> None:
        script = "Get-NetAdapter -Name '以太网' | ConvertTo-Json"
        b64 = rb.encode_powershell_command(script)
        decoded = base64.b64decode(b64).decode("utf-16-le")
        self.assertIn("System.Text.UTF8Encoding($false)", decoded)
        self.assertIn("[Console]::OutputEncoding = $utf8", decoded)
        self.assertIn("Get-NetAdapter -Name '以太网'", decoded)

        fake_proc = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout='{"Name":"以太网"}'.encode("utf-8"),
            stderr=b"",
        )
        with mock.patch.object(rb.subprocess, "run", return_value=fake_proc) as m_run:
            rc, out, err = rb.run_ps(script)
        self.assertEqual(rc, 0)
        self.assertIn("以太网", out)
        self.assertEqual(err, "")
        called_cmd = m_run.call_args[0][0]
        self.assertEqual(called_cmd[:5], ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand"])
        self.assertEqual(called_cmd[5], b64)
        if rb.os.name == "nt":
            self.assertEqual(m_run.call_args[1].get("creationflags"), rb._no_window_flags())


if __name__ == "__main__":
    unittest.main()
