"""UDP 游戏环境与防污染加固模块离线单元测试（纯 Python 标准库，不联网、不改本机系统）。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import net_check  # noqa: E402
import tune_udp_gaming  # noqa: E402


class TestUdpGlobalParsing(unittest.TestCase):
    def test_parse_english_netsh_udp_global(self) -> None:
        sample = (
            "Querying active state...\n\n"
            "UDP Global Parameters\n"
            "----------------------------------------------\n"
            "Receive Offload State               : enabled \n"
            "Send Offload State                  : disabled\n"
        )
        parsed = tune_udp_gaming.parse_netsh_udp_global(sample)
        self.assertEqual(parsed, {"uro": "enabled", "uso": "disabled"})

    def test_parse_chinese_netsh_udp_global(self) -> None:
        sample = (
            "正在查询活动状态...\n\n"
            "UDP 全局参数\n"
            "----------------------------------------------\n"
            "接收卸载状态                        : 已启用\n"
            "发送卸载状态                        : 已禁用\n"
        )
        parsed = tune_udp_gaming.parse_netsh_udp_global(sample)
        self.assertEqual(parsed, {"uro": "enabled", "uso": "disabled"})

    def test_parse_chinese_fullwidth_colon_and_on_off(self) -> None:
        sample = "UDP 接收卸载状态：开启\nUDP 发送卸载状态：关闭\n"
        parsed = tune_udp_gaming.parse_netsh_udp_global(sample)
        self.assertEqual(parsed, {"uro": "enabled", "uso": "disabled"})

    def test_parse_empty_or_unrecognized(self) -> None:
        self.assertEqual(tune_udp_gaming.parse_netsh_udp_global(""), {"uro": None, "uso": None})


class TestNicSelectionAndDiff(unittest.TestCase):
    SAMPLE_ADAPTERS = [
        {
            "Name": "VMware Network Adapter VMnet1",
            "InterfaceDescription": "VMware Virtual Ethernet Adapter for VMnet1",
            "Status": "Up",
            "LinkSpeed": "100 Mbps",
            "MediaType": "802.3",
            "PhysicalMediaType": "802.3",
            "ConnectorPresent": False,
            "PnPDeviceID": "ROOT\\VMWARE\\0000",
        },
        {
            "Name": "Clash",
            "InterfaceDescription": "Clash Tunnel",
            "Status": "Up",
            "LinkSpeed": "100 Gbps",
            "MediaType": "IP",
            "PhysicalMediaType": "Unspecified",
            "ConnectorPresent": False,
            "PnPDeviceID": "SWD\\Wintun\\{1234}",
        },
        {
            "Name": "WLAN",
            "InterfaceDescription": "RZ616 Wi-Fi 6E 160MHz",
            "Status": "Up",
            "LinkSpeed": "1.2 Gbps",
            "MediaType": "Native 802.11",
            "PhysicalMediaType": "Native 802.11",
            "ConnectorPresent": True,
            "PnPDeviceID": "PCI\\VEN_14C3&DEV_0616",
        },
        {
            "Name": "以太网",
            "InterfaceDescription": "Realtek Gaming 2.5GbE Family Controller",
            "Status": "Up",
            "LinkSpeed": "100 Mbps",
            "MediaType": "802.3",
            "PhysicalMediaType": "802.3",
            "ConnectorPresent": True,
            "PnPDeviceID": "PCI\\VEN_10EC&DEV_8125",
        },
    ]

    def test_select_prefers_active_wired_physical_nic(self) -> None:
        chosen = tune_udp_gaming.select_target_physical_adapter(self.SAMPLE_ADAPTERS)
        self.assertIsNotNone(chosen)
        assert chosen is not None
        self.assertEqual(chosen["Name"], "以太网")

    def test_select_with_override(self) -> None:
        chosen = tune_udp_gaming.select_target_physical_adapter(self.SAMPLE_ADAPTERS, adapter_override="wlan")
        self.assertIsNotNone(chosen)
        assert chosen is not None
        self.assertEqual(chosen["Name"], "WLAN")
        self.assertIsNone(tune_udp_gaming.select_target_physical_adapter(self.SAMPLE_ADAPTERS, adapter_override="不存在网卡"))

    def test_parse_link_speed_mbps(self) -> None:
        self.assertEqual(tune_udp_gaming.parse_link_speed_mbps("100 Mbps"), 100.0)
        self.assertEqual(tune_udp_gaming.parse_link_speed_mbps("2.5 Gbps"), 2500.0)
        self.assertEqual(tune_udp_gaming.parse_link_speed_mbps("1 Gbps"), 1000.0)
        self.assertEqual(tune_udp_gaming.parse_link_speed_mbps("0 bps"), 0.0)
        self.assertIsNone(tune_udp_gaming.parse_link_speed_mbps("invalid"))

    def test_compute_nic_property_changes_dynamic_cross_vendor(self) -> None:
        # 模拟 Intel 网卡：缺少 Realtek 独有的 EnableGreenEthernet/GigaLite/PowerSavingMode
        intel_props = [
            {"RegistryKeyword": "*UDPChecksumOffloadIPv4", "DisplayName": "UDP IPv4", "DisplayValue": "Rx & Tx", "RegistryValue": ["3"]},
            {"RegistryKeyword": "*UDPChecksumOffloadIPv6", "DisplayName": "UDP IPv6", "DisplayValue": "Disabled", "RegistryValue": "0"},
            {"RegistryKeyword": "*FlowControl", "DisplayName": "Flow Control", "DisplayValue": "Rx & Tx", "RegistryValue": ["3"]},
            {"RegistryKeyword": "*InterruptModeration", "DisplayName": "IM", "DisplayValue": "Enabled", "RegistryValue": ["1"]},
        ]
        changes, already_ok, unsupported = tune_udp_gaming.compute_nic_property_changes(intel_props)
        changed_kws = [c["keyword"] for c in changes]
        self.assertEqual(changed_kws, ["*UDPChecksumOffloadIPv4", "*FlowControl", "*InterruptModeration"])
        self.assertEqual([a["keyword"] for a in already_ok], ["*UDPChecksumOffloadIPv6"])
        self.assertIn("EnableGreenEthernet", unsupported)
        self.assertIn("GigaLite", unsupported)
        self.assertIn("PowerSavingMode", unsupported)
        self.assertIn("*SelectiveSuspend", unsupported)


class TestBackupMergeAndPlans(unittest.TestCase):
    def test_merge_backup_preserves_earliest_baseline_and_merges_incrementally(self) -> None:
        first_seed = {
            "udp_stack": {"uro": "enabled", "uso": "enabled"},
            "nic": {
                "adapters": {
                    "以太网": {
                        "pnp_device_id": "PCI\\VEN_10EC",
                        "properties": {"*UDPChecksumOffloadIPv4": "3", "GigaLite": "1"},
                        "power_management": {"wmi_instance_name": "PCI\\VEN_10EC_0", "wmi_enable": True},
                    }
                }
            },
            "smhnr": {"key_existed": True, "value_existed": False, "original_value": None, "original_type": None},
            "drivers": {
                "services": {"XunYouFilter": {"original_start": 1}},
                "stale_autostarts": [{"hive": "HKLM", "subkey": "Run", "name": "xunyou", "value": "F:\\xunyou.exe", "value_type": 1}],
            },
        }
        bak1 = tune_udp_gaming.merge_backup_snapshot(None, first_seed, now_iso="2026-01-01T10:00:00")

        # 第二次应用：试图覆盖已有组（值已变成 disabled/0/4），同时新增新属性、新服务 nfwfp 与 autostart 组
        second_seed = {
            "udp_stack": {"uro": "disabled", "uso": "disabled"},
            "nic": {
                "adapters": {
                    "以太网": {
                        "pnp_device_id": "PCI\\VEN_10EC",
                        "properties": {"*UDPChecksumOffloadIPv4": "0", "*FlowControl": "3"},
                        "power_management": {"wmi_instance_name": "PCI\\VEN_10EC_0", "wmi_enable": False},
                    }
                }
            },
            "smhnr": {"key_existed": True, "value_existed": True, "original_value": 1, "original_type": 4},
            "drivers": {
                "services": {"XunYouFilter": {"original_start": 4}, "nfwfp": {"original_start": 1}},
                "stale_autostarts": [{"hive": "HKLM", "subkey": "Run", "name": "xunyou", "value": "CHANGED", "value_type": 1}],
            },
            "autostart": {
                "removed_entries": [{"hive": "HKCU", "subkey": "Run", "name": "com.lbyczf.clashwin", "value": "E:\\clash.exe", "value_type": 1}]
            },
        }
        bak2 = tune_udp_gaming.merge_backup_snapshot(bak1, second_seed, now_iso="2026-01-02T12:00:00")

        self.assertEqual(bak2["created_at"], "2026-01-01T10:00:00")
        self.assertEqual(bak2["updated_at"], "2026-01-02T12:00:00")
        # 已有组与已有属性保留最早原始值
        self.assertEqual(bak2["groups"]["udp_stack"]["uro"], "enabled")
        self.assertEqual(bak2["groups"]["smhnr"]["value_existed"], False)
        nic_props = bak2["groups"]["nic"]["adapters"]["以太网"]["properties"]
        self.assertEqual(nic_props["*UDPChecksumOffloadIPv4"], "3")
        self.assertEqual(nic_props["GigaLite"], "1")
        # 新属性增量合入
        self.assertEqual(nic_props["*FlowControl"], "3")
        self.assertEqual(bak2["groups"]["nic"]["adapters"]["以太网"]["power_management"]["wmi_enable"], True)
        # 服务与自启保留最早值并增量合入 nfwfp / autostart
        svcs = bak2["groups"]["drivers"]["services"]
        self.assertEqual(svcs["XunYouFilter"]["original_start"], 1)
        self.assertEqual(svcs["nfwfp"]["original_start"], 1)
        self.assertEqual(len(bak2["groups"]["drivers"]["stale_autostarts"]), 1)
        self.assertEqual(bak2["groups"]["drivers"]["stale_autostarts"][0]["value"], "F:\\xunyou.exe")
        self.assertEqual(len(bak2["groups"]["autostart"]["removed_entries"]), 1)

    def test_build_apply_and_restore_plans_cover_all_groups(self) -> None:
        state = {
            "udp_stack": {"ok": True, "uro": "enabled", "uso": "enabled"},
            "nic": {
                "found": True,
                "adapter": {"name": "以太网", "description": "Realtek 2.5GbE", "status": "Up", "link_speed": "100 Mbps", "pnp_device_id": "PCI\\10EC"},
                "changes": [
                    {"keyword": "*UDPChecksumOffloadIPv4", "display_name": "UDP IPv4", "current_value": "3", "target_value": "0"}
                ],
                "power_management": {
                    "allow_computer_to_turn_off": None,
                    "wmi_instance_name": "PCI\\10EC_0",
                    "wmi_enable": True,
                    "needs_change": True,
                },
            },
            "smhnr": {"key_existed": True, "value_existed": False, "current_value": None, "original_type": None, "needs_change": True},
            "drivers": {
                "service_changes": [
                    {"service": "XunYouFilter", "current_start": 1, "target_start": 4, "running": True, "reason": "僵尸驱动"},
                    {"service": "nfwfp", "current_start": 1, "target_start": 3, "running": True, "reason": "按需启动"},
                ],
                "stale_autostarts": [
                    {"hive": "HKLM", "subkey": tune_udp_gaming.HKLM_WOW64_RUN_SUBKEY, "name": "xunyou", "value": '"F:\\xunyou.exe"', "value_type": 1}
                ],
            },
            "autostart": {
                "remove_entries": [
                    {"hive": "HKCU", "subkey": tune_udp_gaming.HKCU_RUN_SUBKEY, "name": "com.lbyczf.clashwin", "value": "E:\\Clash.exe", "value_type": 1}
                ]
            },
        }
        apply_plan = tune_udp_gaming.build_apply_plan(state, list(tune_udp_gaming.ALL_GROUPS))
        self.assertTrue(apply_plan["needs_admin"])
        self.assertEqual(apply_plan["total_actions"], 9)
        self.assertEqual(len(apply_plan["reboot_hints"]), 2)

        backup = tune_udp_gaming.merge_backup_snapshot(None, apply_plan["backup_seed"])
        restore_plan = tune_udp_gaming.build_restore_plan(backup, list(tune_udp_gaming.ALL_GROUPS))
        self.assertTrue(restore_plan["needs_admin"])
        self.assertEqual(restore_plan["total_actions"], 9)
        # 仅还原 autostart 不应要求管理员权限
        restore_auto_only = tune_udp_gaming.build_restore_plan(backup, ["autostart"])
        self.assertFalse(restore_auto_only["needs_admin"])
        self.assertEqual(restore_auto_only["total_actions"], 1)


class TestAutostartAndDriverDetection(unittest.TestCase):
    def test_find_duplicate_clash_autostarts_normalizes_quotes_and_case(self) -> None:
        entries = [
            {
                "hive": "HKCU",
                "subkey": tune_udp_gaming.HKCU_RUN_SUBKEY,
                "name": "com.lbyczf.clashwin",
                "value": r"e:\clash.for.windows-0.20.39-win\Clash for Windows.exe",
                "value_type": 1,
            },
            {
                "hive": "HKCU",
                "subkey": tune_udp_gaming.HKCU_RUN_SUBKEY,
                "name": "Clash for Windows",
                "value": r'"E:\Clash.for.Windows-0.20.39-win\Clash for Windows.exe"',
                "value_type": 1,
            },
            {
                "hive": "HKCU",
                "subkey": tune_udp_gaming.HKCU_RUN_SUBKEY,
                "name": "OneDrive",
                "value": r'"C:\OneDrive.exe" /background',
                "value_type": 1,
            },
        ]
        dups = tune_udp_gaming.find_duplicate_clash_autostarts(entries)
        self.assertEqual(len(dups), 1)
        self.assertEqual(dups[0]["keep"]["name"], "Clash for Windows")
        self.assertEqual([x["name"] for x in dups[0]["remove"]], ["com.lbyczf.clashwin"])

    def test_analyze_accelerator_drivers_identifies_zombie_and_manual_target(self) -> None:
        services_map = {
            "XunYouFilter": {"start": 1, "running": True, "image_path": r"system32\drivers\XunYouFilter.sys", "image_exists": True},
            "XYProtectService": {"start": 2, "running": False, "image_path": r"F:\App\xunyou\XYProtectService.exe", "image_exists": False},
            "nfwfp": {"start": 1, "running": True, "image_path": r"system32\drivers\nfwfp.sys", "image_exists": True},
        }
        autostarts = [
            {"hive": "HKLM", "subkey": tune_udp_gaming.HKLM_WOW64_RUN_SUBKEY, "name": "xunyou", "value": r'"F:\App\xunyou\xunyou.exe"', "value_type": 1, "exe_exists": False},
            {"hive": "HKLM", "subkey": tune_udp_gaming.HKLM_WOW64_RUN_SUBKEY, "name": "electron.app.leigod", "value": r"F:\App\LeiGod_Acc\leigod.exe -autoLaunch", "value_type": 1, "exe_exists": True},
        ]
        res = tune_udp_gaming.analyze_accelerator_drivers(
            services_map,
            autostarts,
            extra_manual_services=["nfwfp"],
        )
        by_drv = {d["service"]: d for d in res["detected_drivers"]}
        self.assertTrue(by_drv["XunYouFilter"]["is_zombie"])
        self.assertFalse(by_drv["nfwfp"]["is_zombie"])

        change_map = {c["service"]: c["target_start"] for c in res["service_changes"]}
        self.assertEqual(change_map, {"XunYouFilter": 4, "XYProtectService": 4, "nfwfp": 3})
        self.assertEqual([s["name"] for s in res["stale_autostarts"]], ["xunyou"])

    def test_cli_dry_run_and_restore_dry_run_offline(self) -> None:
        fake_state = {
            "udp_stack": {"ok": True, "uro": "enabled", "uso": "disabled"},
            "smhnr": {"key_existed": False, "value_existed": False, "current_value": None, "original_type": None, "needs_change": True},
        }
        with tempfile.TemporaryDirectory() as td:
            bak_path = Path(td) / "bak.json"
            json_out = Path(td) / "out.json"
            with mock.patch.object(tune_udp_gaming, "collect_full_state", return_value=fake_state):
                rc = tune_udp_gaming.main(["--dry-run", "--only", "udp_stack,smhnr", "--backup-file", str(bak_path), "--json-out", str(json_out)])
            self.assertEqual(rc, 0)
            self.assertFalse(bak_path.exists())
            exported = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(exported["mode"], "dry-run")
            self.assertEqual(exported["plan"]["total_actions"], 2)

            # 写入模拟备份后验证 --restore --dry-run
            bak_data = tune_udp_gaming.merge_backup_snapshot(None, exported["plan"]["backup_seed"])
            tune_udp_gaming.save_backup(bak_path, bak_data)
            rc2 = tune_udp_gaming.main(["--restore", "--dry-run", "--only", "udp_stack,smhnr", "--backup-file", str(bak_path)])
            self.assertEqual(rc2, 0)

            # 非法规则组应返回退出码 2
            rc3 = tune_udp_gaming.main(["--status", "--only", "invalid_group"])
            self.assertEqual(rc3, 2)


class TestNetCheckUdpStabilityExtensions(unittest.TestCase):
    def test_parse_cfw_leveldb_tun_state_takes_latest_and_checks_tun_settings(self) -> None:
        blob_risk = (
            b"\x01_file://\x00\x01isTunEnabled\x05\x01true"
            b"junk"
            b"\x01_file://\x00\x01isTunEnabled\x06\x01false"
            b"junk"
            b"\x01_file://\x00\x01isTunEnabled\x05\x01true"
        )
        res1 = net_check.parse_cfw_leveldb_tun_state([blob_risk])
        self.assertTrue(res1["is_tun_enabled"])
        self.assertFalse(res1["has_tun_settings"])
        self.assertTrue(res1["overwrite_risk"])

        blob_safe = blob_risk + b'\x01_file://\x00\x01tunSettings\x10\x01{"stack":"gvisor"}'
        res2 = net_check.parse_cfw_leveldb_tun_state([blob_safe])
        self.assertTrue(res2["is_tun_enabled"])
        self.assertTrue(res2["has_tun_settings"])
        self.assertFalse(res2["overwrite_risk"])

        blob_off = b"\x01_file://\x00\x01isTunEnabled\x06\x01false"
        res3 = net_check.parse_cfw_leveldb_tun_state([blob_off])
        self.assertFalse(res3["is_tun_enabled"])
        self.assertFalse(res3["overwrite_risk"])

    def test_inspect_cfw_tun_overwrite_risk_from_temp_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            roam = Path(td) / "clash_win"
            ldb_dir = roam / "Local Storage" / "leveldb"
            ldb_dir.mkdir(parents=True)
            (ldb_dir / "000004.log").write_bytes(b"_file://\x00\x01isTunEnabled\x05\x01true")
            res = net_check.inspect_cfw_tun_overwrite_risk(roaming_dir=roam, clash_dir=Path(td) / "clash")
            self.assertTrue(res["checked"])
            self.assertTrue(res["overwrite_risk"])

    def test_detect_degraded_wired_nics(self) -> None:
        adapters = [
            {"Name": "以太网", "InterfaceDescription": "Realtek Gaming 2.5GbE Family Controller", "Status": "Up", "LinkSpeed": "100 Mbps"},
            {"Name": "以太网2", "InterfaceDescription": "Intel(R) Ethernet Controller I225-V", "Status": "Up", "LinkSpeed": "1 Gbps"},
            {"Name": "VMware VMnet1", "InterfaceDescription": "VMware Virtual Ethernet Adapter", "Status": "Up", "LinkSpeed": "100 Mbps"},
            {"Name": "WLAN", "InterfaceDescription": "Intel Wi-Fi 6E AX211", "Status": "Up", "LinkSpeed": "72 Mbps"},
        ]
        degraded = net_check.detect_degraded_wired_nics(adapters)
        self.assertEqual(len(degraded), 1)
        self.assertEqual(degraded[0]["name"], "以太网")
        self.assertEqual(degraded[0]["speed_mbps"], 100.0)

    def test_summarize_tcpip_port_exhaustion(self) -> None:
        summary = net_check.summarize_tcpip_port_exhaustion([{"Id": 4231, "Count": 6}, {"Id": 4266, "Count": 5}])
        self.assertEqual(summary, {"days": 7, "count_4231": 6, "count_4266": 5, "total": 11})
        self.assertEqual(net_check.summarize_tcpip_port_exhaustion([]), {"days": 7, "count_4231": 0, "count_4266": 0, "total": 0})

    def test_evaluate_udp_stability_guard_alerts_and_clean_state(self) -> None:
        details, warnings, recs = net_check.evaluate_udp_stability_guard(
            cfw_tun={"checked": True, "is_tun_enabled": True, "has_tun_settings": False, "overwrite_risk": True},
            degraded_nics=[{"name": "以太网", "link_speed": "100 Mbps", "speed_mbps": 100.0}],
            udp_global={"uro": "enabled", "uso": "enabled"},
            smhnr={"current_value": None},
            port_exhaustion={"days": 7, "count_4231": 6, "count_4266": 5, "total": 11},
            drivers_analysis={
                "detected_drivers": [
                    {"service": "XunYouFilter", "start": 1, "is_zombie": True},
                    {"service": "nfwfp", "start": 1, "is_zombie": False},
                ]
            },
        )
        topics = {r.topic for r in recs}
        self.assertEqual(
            topics,
            {
                "cfw_tun_overwrite",
                "nic_link_degraded",
                "udp_offload_enabled",
                "smhnr_enabled",
                "tcpip_port_exhaustion",
                "wfp_zombie_driver",
                "wfp_resident_driver",
            },
        )
        self.assertEqual(len(warnings), 7)
        self.assertFalse(details["smhnr"]["disabled"])

        # 全健康状态应 0 告警 0 建议
        details_ok, warnings_ok, recs_ok = net_check.evaluate_udp_stability_guard(
            cfw_tun={"checked": True, "is_tun_enabled": False, "has_tun_settings": False, "overwrite_risk": False},
            degraded_nics=[],
            udp_global={"uro": "disabled", "uso": "disabled"},
            smhnr={"current_value": 1},
            port_exhaustion={"days": 7, "count_4231": 0, "count_4266": 0, "total": 0},
            drivers_analysis={
                "detected_drivers": [
                    {"service": "XunYouFilter", "start": 4, "is_zombie": True},
                    {"service": "nfwfp", "start": 3, "is_zombie": False},
                ]
            },
        )
        self.assertEqual(warnings_ok, [])
        self.assertEqual(recs_ok, [])
        self.assertTrue(details_ok["smhnr"]["disabled"])


if __name__ == "__main__":
    unittest.main()
