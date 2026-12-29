"""物理路由旁路与 net_check / startup_dns_guard 联动防回归离线集成测试（纯标准库 unittest）。"""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import net_check  # noqa: E402
import startup_dns_guard  # noqa: E402


def _make_test_ctx() -> tuple[net_check.CheckContext, list[str]]:
    """构造带内存日志收集的只读 CheckContext。"""
    records: list[str] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(self.format(record))

    logger = logging.getLogger("netcheck.test.route_bypass")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    logger.propagate = False
    handler = _ListHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logger.addHandler(handler)

    cfg = net_check.CheckConfig()
    ctx = net_check.CheckContext(
        config=cfg,
        logger=logger,
        http=net_check.HttpProbeClient(default_timeout=2.0),
        tun_up=True,
        tun_interfaces=[{"Name": "Clash", "InterfaceDescription": "Clash Tunnel", "Status": "Up", "ifIndex": 99}],
        all_adapters=[
            {"Name": "Clash", "InterfaceDescription": "Clash Tunnel", "Status": "Up", "ifIndex": 99},
            {"Name": "以太网", "InterfaceDescription": "Realtek Gaming 2.5GbE Family Controller", "Status": "Up", "ifIndex": 12},
        ],
    )
    return ctx, records


def _clean_udp_inputs() -> dict[str, object]:
    return {
        "cfw_tun": {"checked": True, "is_tun_enabled": False, "has_tun_settings": False, "overwrite_risk": False},
        "degraded_nics": [],
        "udp_global": {"uro": "disabled", "uso": "disabled"},
        "smhnr": {"current_value": 1},
        "port_exhaustion": {"days": 7, "count_4231": 0, "count_4266": 0, "total": 0},
        "drivers_analysis": {"detected_drivers": []},
    }


class TestNetCheckRouteBypassIntegration(unittest.TestCase):
    def test_cidr_representative_ip_rules(self) -> None:
        self.assertEqual(net_check.cidr_representative_ip("101.227.131.0/24"), "101.227.131.1")
        self.assertEqual(net_check.cidr_representative_ip("183.192.200.0/22"), "183.192.200.1")
        self.assertEqual(net_check.cidr_representative_ip("203.0.113.42/32"), "203.0.113.42")
        self.assertIsNone(net_check.cidr_representative_ip("2001:db8::/32"))
        self.assertIsNone(net_check.cidr_representative_ip("not-a-cidr"))

    def test_scene1_unconfigured_when_state_missing_empty_or_corrupt(self) -> None:
        ctx, _ = _make_test_ctx()
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "route_bypass_state.json"
            with mock.patch.object(net_check, "run_ps_json") as mock_ps:
                rb = net_check.probe_route_bypass_status(ctx, state_path=missing)
            mock_ps.assert_not_called()
            self.assertFalse(rb["configured"])
            self.assertIsNone(rb["effective"])
            self.assertEqual(net_check.format_route_bypass_summary(rb), "物理路由旁路=未配置")

            details, warnings, recs = net_check.evaluate_udp_stability_guard(
                **_clean_udp_inputs(),
                route_bypass=rb,
            )
            self.assertEqual(warnings, [])
            self.assertEqual(recs, [])
            self.assertFalse(details["route_bypass"]["configured"])

            # 损坏 JSON 也应优雅降级为 configured=False 而不抛错
            missing.write_text("{broken-json", encoding="utf-8")
            st_bad = net_check.load_route_bypass_state(missing)
            self.assertTrue(st_bad["exists"])
            self.assertFalse(st_bad["configured"])

            # enabled_apps 为空时也视为未配置
            missing.write_text(json.dumps({"enabled_apps": [], "managed_cidrs": ["101.227.131.0/24"]}), encoding="utf-8")
            st_empty = net_check.load_route_bypass_state(missing)
            self.assertFalse(st_empty["configured"])

    def test_scene2_configured_and_all_probes_hit_physical_nic_pass(self) -> None:
        ctx, _ = _make_test_ctx()
        cidrs = [
            "101.227.131.0/24",
            "101.227.132.0/24",
            "183.192.200.0/24",
            "183.192.201.0/24",
            "119.147.180.0/24",
            "119.147.181.0/24",
            "119.147.182.0/24",
        ]
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "route_bypass_state.json"
            state_file.write_text(
                json.dumps(
                    {
                        "enabled_apps": ["lol-cn"],
                        "managed_cidrs": cidrs,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            expected_ips = [
                "101.227.131.1",
                "101.227.132.1",
                "183.192.200.1",
                "183.192.201.1",
                "119.147.180.1",
            ]
            fake_rows = [
                {
                    "probe_ip": ip,
                    "DestinationPrefix": cidrs[i],
                    "InterfaceAlias": "以太网",
                    "InterfaceIndex": 12,
                    "NextHop": "192.168.1.1",
                    "RouteMetric": 5,
                }
                for i, ip in enumerate(expected_ips)
            ]

            with mock.patch.object(net_check, "run_ps_json", return_value=(True, fake_rows, "")) as mock_ps:
                rb = net_check.probe_route_bypass_status(ctx, state_path=state_file)

            # 仅抽取最多前 5 条 CIDR 的网络地址+1
            mock_ps.assert_called_once()
            ps_script = mock_ps.call_args[0][1]
            for ip in expected_ips:
                self.assertIn(ip, ps_script)
            self.assertNotIn("119.147.181.1", ps_script)

            self.assertTrue(rb["configured"])
            self.assertEqual(rb["enabled_apps"], ["lol-cn"])
            self.assertEqual(rb["managed_cidr_count"], 7)
            self.assertEqual(rb["probed_count"], 5)
            self.assertEqual(rb["physical_hits"], 5)
            self.assertEqual(rb["tun_hits"], 0)
            self.assertTrue(rb["effective"])
            self.assertEqual(
                net_check.format_route_bypass_summary(rb),
                "物理路由旁路=生效(模板=lol-cn, 命中=5/5)",
            )

            details, warnings, recs = net_check.evaluate_udp_stability_guard(
                **_clean_udp_inputs(),
                route_bypass=rb,
            )
            self.assertEqual(warnings, [])
            self.assertEqual(recs, [])
            self.assertTrue(details["route_bypass"]["effective"])

    def test_scene3_configured_but_reverted_to_clash_tun_triggers_warn_and_sync_rec(self) -> None:
        ctx, _ = _make_test_ctx()
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "route_bypass_state.json"
            state_file.write_text(
                json.dumps(
                    {
                        "enabled_apps": ["lol-cn", "valorant-cn"],
                        "managed_cidrs": ["101.227.131.0/24", "183.192.200.0/24"],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            fake_rows = [
                {
                    "probe_ip": "101.227.131.1",
                    "DestinationPrefix": "0.0.0.0/0",
                    "InterfaceAlias": "Clash",
                    "InterfaceIndex": 99,
                    "NextHop": "0.0.0.0",
                    "RouteMetric": 0,
                },
                {
                    "probe_ip": "183.192.200.1",
                    "DestinationPrefix": "0.0.0.0/0",
                    "InterfaceAlias": "Meta-Wintun",
                    "InterfaceIndex": 88,  # 未在 tun_indexes 中，验证名称兜底同样识别为 TUN
                    "NextHop": "0.0.0.0",
                    "RouteMetric": 0,
                },
            ]
            with mock.patch.object(net_check, "run_ps_json", return_value=(True, fake_rows, "")):
                rb = net_check.probe_route_bypass_status(ctx, state_path=state_file)

            self.assertTrue(rb["configured"])
            self.assertEqual(rb["probed_count"], 2)
            self.assertEqual(rb["physical_hits"], 0)
            self.assertEqual(rb["tun_hits"], 2)
            self.assertFalse(rb["effective"])
            self.assertIn("失效/落入TUN", net_check.format_route_bypass_summary(rb))

            details, warnings, recs = net_check.evaluate_udp_stability_guard(
                **_clean_udp_inputs(),
                route_bypass=rb,
            )
            self.assertEqual(len(warnings), 1)
            self.assertIn("Clash TUN", warnings[0])
            self.assertEqual(len(recs), 1)
            self.assertEqual(recs[0].topic, "route_bypass_inactive")
            self.assertIn("route_bypass.py --sync", recs[0].message)
            self.assertFalse(details["route_bypass"]["effective"])

    def test_scene4_configured_with_empty_cidrs_warns_sync(self) -> None:
        rb = {
            "configured": True,
            "enabled_apps": ["lol-cn"],
            "managed_cidr_count": 0,
            "probed_count": 0,
            "physical_hits": 0,
            "tun_hits": 0,
            "unknown_hits": 0,
            "effective": False,
            "probes": [],
        }
        _, warnings, recs = net_check.evaluate_udp_stability_guard(**_clean_udp_inputs(), route_bypass=rb)
        self.assertEqual(len(warnings), 1)
        self.assertEqual(len(recs), 1)
        self.assertIn("route_bypass.py --sync", recs[0].message)

    def test_module7_end_to_end_logs_summary_and_status_for_pass_and_warn(self) -> None:
        for mode in ("pass", "warn"):
            ctx, logs = _make_test_ctx()
            rb_mock = (
                {
                    "configured": True,
                    "enabled_apps": ["lol-cn"],
                    "managed_cidr_count": 3,
                    "probed_count": 3,
                    "physical_hits": 3,
                    "tun_hits": 0,
                    "unknown_hits": 0,
                    "effective": True,
                    "probes": [],
                }
                if mode == "pass"
                else {
                    "configured": True,
                    "enabled_apps": ["lol-cn"],
                    "managed_cidr_count": 3,
                    "probed_count": 3,
                    "physical_hits": 0,
                    "tun_hits": 3,
                    "unknown_hits": 0,
                    "effective": False,
                    "probes": [{"probe_ip": "101.227.131.1", "interface_alias": "Clash", "via_tun": True}],
                }
            )
            with (
                mock.patch.object(net_check.fix_clash_dns_tun, "find_active_profile", return_value=None),
                mock.patch.object(net_check, "run_ps_json", return_value=(False, {}, "")),
                mock.patch.object(net_check.toggle_browser_lang, "discover_browser_profiles", return_value=[]),
                mock.patch.object(net_check, "inspect_cfw_tun_overwrite_risk", return_value=_clean_udp_inputs()["cfw_tun"]),
                mock.patch.object(net_check, "detect_degraded_wired_nics", return_value=[]),
                mock.patch.object(net_check.tune_udp_gaming, "probe_udp_stack", return_value={"uro": "disabled", "uso": "disabled"}),
                mock.patch.object(net_check.tune_udp_gaming, "probe_smhnr", return_value={"current_value": 1}),
                mock.patch.object(net_check.tune_udp_gaming, "probe_drivers_group", return_value={"detected_drivers": []}),
                mock.patch.object(net_check, "probe_route_bypass_status", return_value=rb_mock),
            ):
                res = net_check.check_risk_and_split_guard(ctx)

            joined = "\n".join(logs)
            self.assertEqual(res.category, "风控护栏与规则审计")
            self.assertIn("route_bypass", res.details["udp_stability_guard"])
            if mode == "pass":
                self.assertEqual(res.status, "PASS")
                self.assertIn("物理路由旁路=生效(模板=lol-cn, 命中=3/3)", joined)
                self.assertEqual(res.recommendations, [])
            else:
                self.assertEqual(res.status, "WARN")
                self.assertIn("失效/落入TUN", joined)
                self.assertTrue(any("route_bypass.py --sync" in r.message for r in res.recommendations))

    def test_run_ps_json_uses_utf16le_encoded_command_and_decodes_chinese_nic(self) -> None:
        ctx, _ = _make_test_ctx()
        payload = json.dumps({"InterfaceAlias": "以太网", "InterfaceIndex": 12}, ensure_ascii=False).encode("utf-8")
        fake_proc = mock.Mock(returncode=0, stdout=payload, stderr=b"")

        with mock.patch.object(net_check.subprocess, "run", return_value=fake_proc) as mock_run:
            ok, data, err = net_check.run_ps_json(ctx.logger, "Get-NetAdapter | ConvertTo-Json", expect_list=False)

        self.assertTrue(ok)
        self.assertEqual(err, "")
        self.assertEqual(data["InterfaceAlias"], "以太网")

        cmd = mock_run.call_args[0][0]
        kwargs = mock_run.call_args[1]
        self.assertIn("-EncodedCommand", cmd)
        self.assertNotIn("-Command", cmd)
        enc_idx = cmd.index("-EncodedCommand") + 1
        decoded_script = base64.b64decode(cmd[enc_idx]).decode("utf-16-le")
        self.assertIn("[Console]::OutputEncoding", decoded_script)
        self.assertIn("Get-NetAdapter | ConvertTo-Json", decoded_script)
        self.assertTrue(kwargs.get("capture_output"))
        if os.name == "nt":
            self.assertEqual(kwargs.get("creationflags"), getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))


class TestStartupDnsGuardStatusPolish(unittest.TestCase):
    def _run_show_status_captured(
        self,
        *,
        task_rc: int,
        task_stderr: bytes = b"",
        state_file: Path,
    ) -> tuple[int, str, str, mock.MagicMock]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        fake_proc = mock.Mock(returncode=task_rc, stdout=b"", stderr=task_stderr)
        with (
            mock.patch.object(startup_dns_guard.subprocess, "run", return_value=fake_proc) as mock_run,
            mock.patch.object(startup_dns_guard, "route_bypass_state_file", return_value=state_file),
            mock.patch.object(
                startup_dns_guard,
                "get_watch_daemon_status",
                return_value={"running": True, "pid": 5678, "stale": False, "pid_file": "x"},
            ),
            mock.patch.object(
                startup_dns_guard,
                "detect_cfw_tun_override_risk",
                return_value={
                    "checked": True,
                    "leveldb_exists": True,
                    "files_scanned": 1,
                    "unreadable_files": 0,
                    "is_tun_enabled": False,
                    "has_tun_settings": False,
                    "risk": False,
                    "level": "ok",
                    "summary": "正常",
                },
            ),
            mock.patch.object(startup_dns_guard, "probe_dns_relay", return_value=(True, 1.2, "rcode=0")),
            mock.patch.object(startup_dns_guard, "probe_tun_dns", return_value=(True, 0.8, "ip=198.18.0.2")),
            mock.patch.object(
                startup_dns_guard,
                "detect_runtime_dns_drift",
                return_value={
                    "clash_running": True,
                    "tun_adapter_up": True,
                    "tun_dns_ok": True,
                    "tun_dns_ms": 0.8,
                    "tun_dns_info": "ip=198.18.0.2",
                    "drifted": False,
                    "summary": "运行态正常",
                },
            ),
            mock.patch.object(sys, "stdout", out_buf),
            mock.patch.object(sys, "stderr", err_buf),
        ):
            rc = startup_dns_guard.show_status()
        return rc, out_buf.getvalue(), err_buf.getvalue(), mock_run

    def test_show_status_silences_missing_schtasks_stderr_and_shows_unconfigured_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing_state = Path(td) / "route_bypass_state.json"
            rc, out, err, mock_run = self._run_show_status_captured(
                task_rc=1,
                task_stderr=b"ERROR: The system cannot find the file specified.\r\n",
                state_file=missing_state,
            )
        self.assertEqual(rc, 0)
        self.assertEqual(err, "")
        self.assertNotIn("The system cannot find the file specified", out)
        self.assertIn("[计划任务] NetGuardKit-Clash-DNS: 未安装", out)
        self.assertIn("[路由旁路] 未配置", out)
        self.assertTrue(mock_run.call_args[1].get("capture_output"))

    def test_show_status_shows_installed_task_and_configured_route_bypass_summary(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "route_bypass_state.json"
            state_file.write_text(
                json.dumps(
                    {
                        "enabled_apps": ["lol-cn", "valorant-cn"],
                        "managed_cidrs": [
                            "101.227.131.0/24",
                            "101.227.132.0/24",
                            "183.192.200.0/24",
                            "183.192.201.0/24",
                            "119.147.180.0/24",
                            "119.147.181.0/24",
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            rc, out, err, _ = self._run_show_status_captured(task_rc=0, state_file=state_file)
        self.assertEqual(rc, 0)
        self.assertEqual(err, "")
        self.assertIn("[计划任务] NetGuardKit-Clash-DNS: 已安装", out)
        self.assertIn("[路由旁路] 已启用模板: lol-cn, valorant-cn (受管 CIDR: 6 条)", out)

    def test_show_status_handles_corrupt_route_bypass_state_quietly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "route_bypass_state.json"
            state_file.write_text("not-json!!!", encoding="utf-8")
            rc, out, err, _ = self._run_show_status_captured(task_rc=1, state_file=state_file)
        self.assertEqual(rc, 0)
        self.assertEqual(err, "")
        self.assertIn("[路由旁路] 未配置", out)


class TestNetCheckBypassFullFlag(unittest.TestCase):
    def test_parse_args_bypass_full_defaults_false_and_enables_flag(self) -> None:
        self.assertFalse(net_check.parse_args([]).bypass_full)
        self.assertTrue(net_check.parse_args(["--bypass-full"]).bypass_full)

    def test_probe_route_bypass_status_max_probes_none_checks_all_cidrs(self) -> None:
        ctx, _ = _make_test_ctx()
        cidrs = [f"101.227.{i}.0/24" for i in range(1, 8)]
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "route_bypass_state.json"
            state_file.write_text(
                json.dumps({"enabled_apps": ["lol-cn"], "managed_cidrs": cidrs}),
                encoding="utf-8",
            )
            fake_rows = [
                {
                    "probe_ip": f"101.227.{i}.1",
                    "DestinationPrefix": f"101.227.{i}.0/24",
                    "InterfaceAlias": "以太网",
                    "InterfaceIndex": 12,
                    "NextHop": "192.168.71.1",
                    "RouteMetric": 1,
                }
                for i in range(1, 8)
            ]
            with mock.patch.object(net_check, "run_ps_json", return_value=(True, fake_rows, "")):
                default_rep = net_check.probe_route_bypass_status(ctx, state_path=state_file)
                full_rep = net_check.probe_route_bypass_status(ctx, state_path=state_file, max_probes=None)
        self.assertEqual(default_rep["probed_count"], 5)
        self.assertEqual(full_rep["probed_count"], 7)
        self.assertEqual(full_rep["physical_hits"], 7)
        self.assertTrue(full_rep["effective"])

    def test_scheduled_task_and_lol_probe_evaluation(self) -> None:
        never_run = net_check.parse_scheduled_task_info(
            {
                "installed": True,
                "name": "NetGuardKit-Route-Bypass",
                "state": "Ready",
                "run_level": "Highest",
                "last_run_time": "1999-11-30 00:00:00",
                "last_task_result": 267011,
            }
        )
        self.assertTrue(never_run["never_run"])
        self.assertIsNone(never_run["last_run_time"])

        base_rb = {
            "configured": True,
            "enabled_apps": ["lol-cn"],
            "managed_cidr_count": 14,
            "probed_count": 14,
            "physical_hits": 14,
            "tun_hits": 0,
            "unknown_hits": 0,
            "effective": True,
            "probes": [],
        }

        # 未曾运行 (267011) + LOL 日志 100% 覆盖 -> 不报 WARN
        rb_ok = {
            **base_rb,
            "scheduled_task": never_run,
            "lol_logs_probe": {"available": True, "uncovered_ip_count": 0, "recommended_cidrs": []},
        }
        _, warnings_ok, _ = net_check.evaluate_udp_stability_guard(**_clean_udp_inputs(), route_bypass=rb_ok)
        self.assertEqual(warnings_ok, [])

        # 任务失败码 + LOL 日志发现未覆盖 IP -> 分别报 WARN
        rb_warn = {
            **base_rb,
            "scheduled_task": net_check.parse_scheduled_task_info(
                {
                    "installed": True,
                    "name": "NetGuardKit-Route-Bypass",
                    "state": "Ready",
                    "run_level": "Highest",
                    "last_run_time": "2026-12-20 22:00:00",
                    "last_task_result": 1,
                }
            ),
            "lol_logs_probe": {
                "available": True,
                "uncovered_ip_count": 2,
                "recommended_cidrs": ["183.60.0.0/16"],
            },
        }
        _, warnings_warn, recs_warn = net_check.evaluate_udp_stability_guard(**_clean_udp_inputs(), route_bypass=rb_warn)
        self.assertEqual(len(warnings_warn), 2)
        topics = {r.topic for r in recs_warn}
        self.assertIn("route_bypass_task_failed", topics)
        self.assertIn("route_bypass_uncovered_ips", topics)

        # 任务未安装 -> 报 WARN
        rb_missing = {**base_rb, "scheduled_task": net_check.parse_scheduled_task_info({"installed": False})}
        _, _, recs_missing = net_check.evaluate_udp_stability_guard(**_clean_udp_inputs(), route_bypass=rb_missing)
        self.assertIn("route_bypass_task_missing", {r.topic for r in recs_missing})


if __name__ == "__main__":
    unittest.main()
