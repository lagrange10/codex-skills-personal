"""startup_dns_guard 常驻自愈、CFW 覆写风险检测与单实例锁离线单元测试（纯标准库 unittest）。"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import startup_dns_guard  # noqa: E402


class TestCfwTunOverrideRisk(unittest.TestCase):
    def test_detects_high_risk_when_tun_enabled_without_settings(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ldb = Path(td)
            # 模拟真实 Chromium LevelDB WAL 多次切换，且末尾紧跟恰好为 ASCII 字母的 CRC32 校验和字节（如 'f'/'R'）
            wal = (
                b"_file://\x00\x01isTunEnabled\x05\x01truef\x89\xae\x9f"
                b"junk\x00_file://\x00\x01isTunEnabled\x06\x01false\x01\x15"
                b"junk\x00_file://\x00\x01isTunEnabled\x05\x01trueR\xaa\x7fb"
            )
            (ldb / "000004.log").write_bytes(wal)

            res = startup_dns_guard.detect_cfw_tun_override_risk(ldb)
            self.assertTrue(res["checked"])
            self.assertTrue(res["leveldb_exists"])
            self.assertEqual(res["files_scanned"], 1)
            self.assertTrue(res["is_tun_enabled"])
            self.assertFalse(res["has_tun_settings"])
            self.assertTrue(res["risk"])
            self.assertEqual(res["level"], "high")

    def test_detects_high_risk_when_tun_settings_is_empty_object(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ldb = Path(td)
            (ldb / "000005.log").write_bytes(
                b"_file://\x00\x01isTunEnabled\x05\x01true"
                b"_file://\x00\x01tunSettings\x03\x01{}"
            )
            res = startup_dns_guard.detect_cfw_tun_override_risk(ldb)
            self.assertTrue(res["is_tun_enabled"])
            self.assertFalse(res["has_tun_settings"])
            self.assertTrue(res["risk"])
            self.assertEqual(res["level"], "high")

    def test_safe_when_tun_settings_saved_ascii_and_utf16(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ldb = Path(td)
            (ldb / "000003.ldb").write_bytes(
                b'_file://\x00\x01isTunEnabled\x05\x01true'
                b'_file://\x00\x01tunSettings\x34\x01{"enable":true,"stack":"gvisor","dns-hijack":["any:53"]}'
            )
            res = startup_dns_guard.detect_cfw_tun_override_risk(ldb)
            self.assertTrue(res["checked"])
            self.assertTrue(res["is_tun_enabled"])
            self.assertTrue(res["has_tun_settings"])
            self.assertFalse(res["risk"])
            self.assertEqual(res["level"], "ok")

        # 验证 UTF-16LE 编码值也能被准确识别
        with tempfile.TemporaryDirectory() as td:
            ldb = Path(td)
            val_u16 = '{"stack":"gvisor","dns-hijack":["198.18.0.2:53"]}'.encode("utf-16le")
            (ldb / "000006.log").write_bytes(
                b"_file://\x00\x01isTunEnabled\x05\x01true"
                b"_file://\x00\x01tunSettings\x60\x00" + val_u16
            )
            res_u16 = startup_dns_guard.detect_cfw_tun_override_risk(ldb)
            self.assertTrue(res_u16["has_tun_settings"])
            self.assertFalse(res_u16["risk"])
            self.assertEqual(res_u16["level"], "ok")

        # 验证 2 字节 varint 长度前缀（长度 > 127 字节的真实长 tunSettings JSON）
        with tempfile.TemporaryDirectory() as td:
            ldb = Path(td)
            long_json = (
                b'{"enable":true,"stack":"gvisor","auto-route":true,"auto-detect-interface":true,'
                b'"dns-hijack":["198.18.0.2:53","any:53"],"mtu":9000}'
            )
            (ldb / "000007.log").write_bytes(
                b"_file://\x00\x01isTunEnabled\x05\x01true"
                b"_file://\x00\x01tunSettings\x90\x01\x01" + long_json
            )
            res_long = startup_dns_guard.detect_cfw_tun_override_risk(ldb)
            self.assertTrue(res_long["has_tun_settings"])
            self.assertFalse(res_long["risk"])
            self.assertEqual(res_long["level"], "ok")

    def test_safe_when_tun_disabled_in_newer_log_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ldb = Path(td)
            (ldb / "000003.ldb").write_bytes(b"_file://\x00\x01isTunEnabled\x05\x01true")
            (ldb / "000004.log").write_bytes(b"_file://\x00\x01isTunEnabled\x06\x01false")

            res = startup_dns_guard.detect_cfw_tun_override_risk(ldb)
            self.assertTrue(res["checked"])
            self.assertEqual(res["files_scanned"], 2)
            self.assertFalse(res["is_tun_enabled"])
            self.assertFalse(res["risk"])
            self.assertEqual(res["level"], "ok")

    def test_missing_directory_returns_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "nonexistent_leveldb"
            res = startup_dns_guard.detect_cfw_tun_override_risk(missing)
            self.assertFalse(res["checked"])
            self.assertFalse(res["leveldb_exists"])
            self.assertFalse(res["risk"])
            self.assertEqual(res["level"], "unknown")

    def test_unreadable_file_degrades_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ldb = Path(td)
            (ldb / "000004.log").write_bytes(b"locked")
            with mock.patch.object(Path, "read_bytes", side_effect=PermissionError("locked")):
                res = startup_dns_guard.detect_cfw_tun_override_risk(ldb)
            self.assertFalse(res["checked"])
            self.assertEqual(res["files_scanned"], 0)
            self.assertEqual(res["unreadable_files"], 1)
            self.assertFalse(res["risk"])
            self.assertEqual(res["level"], "unknown")


class TestRuntimeDnsDrift(unittest.TestCase):
    def test_detect_runtime_drift_matrix(self) -> None:
        drifted = startup_dns_guard.detect_runtime_dns_drift(
            clash_running=True,
            tun_up=True,
            tun_probe=(False, 2000.0, "timed out"),
        )
        self.assertTrue(drifted["drifted"])
        self.assertIn("漂移", drifted["summary"])

        healthy = startup_dns_guard.detect_runtime_dns_drift(
            clash_running=True,
            tun_up=True,
            tun_probe=(True, 1.2, "bytes=46, ip=198.18.0.10"),
        )
        self.assertFalse(healthy["drifted"])

        stopped = startup_dns_guard.detect_runtime_dns_drift(
            clash_running=False,
            tun_up=False,
            tun_probe=(False, 2000.0, "timed out"),
        )
        self.assertFalse(stopped["drifted"])


class TestDnsGuardWatcherStateMachine(unittest.TestCase):
    def test_quiet_idle_when_clash_is_stopped(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            log_file = Path(td) / "watch.log"
            watcher = startup_dns_guard.DnsGuardWatcher(
                clash_dir=Path(td),
                interval=5.0,
                cooldown=20.0,
                retry_delay=0.0,
                sleep_fn=lambda _: None,
                log_file=log_file,
            )
            with (
                mock.patch.object(startup_dns_guard, "probe_clash_controller", return_value=(False, "")),
                mock.patch.object(startup_dns_guard, "ensure_proxy_dns_relay") as mock_relay,
                mock.patch.object(startup_dns_guard, "repair_clash_runtime_dns") as mock_repair,
            ):
                r1 = watcher.step()
                r2 = watcher.step()
                r3 = watcher.step()

            self.assertEqual(r1["action"], "idle")
            self.assertEqual(r2["action"], "idle")
            self.assertEqual(r3["action"], "idle")
            mock_relay.assert_not_called()
            mock_repair.assert_not_called()
            # 仅首次状态切换为 idle 记一条日志，后续不刷日志
            lines = log_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            self.assertIn("idle", lines[0])

    def test_controller_port_change_and_double_failure_triggers_repair_and_cooldown(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            log_file = Path(td) / "watch.log"
            now = [100.0]
            watcher = startup_dns_guard.DnsGuardWatcher(
                clash_dir=Path(td),
                interval=5.0,
                cooldown=20.0,
                retry_delay=0.0,
                clock=lambda: now[0],
                sleep_fn=lambda _: None,
                log_file=log_file,
            )

            # 1) 初始在线且健康 -> 不重载
            with (
                mock.patch.object(startup_dns_guard, "probe_clash_controller", return_value=(True, "127.0.0.1:50001")),
                mock.patch.object(startup_dns_guard, "probe_dns_relay", return_value=(True, 1.5, "rcode=0")),
                mock.patch.object(startup_dns_guard, "probe_tun_dns", return_value=(True, 0.8, "ip=198.18.0.20")),
                mock.patch.object(startup_dns_guard, "repair_clash_runtime_dns") as mock_repair,
            ):
                r1 = watcher.step()
            self.assertEqual(r1["action"], "healthy")
            mock_repair.assert_not_called()

            # 2) Clash Core 重启（控制端口变化），中继需拉起，且 TUN DNS 连续 2 次超时 -> 自动修复
            now[0] = 105.0
            with (
                mock.patch.object(startup_dns_guard, "probe_clash_controller", return_value=(True, "127.0.0.1:50099")),
                mock.patch.object(startup_dns_guard, "probe_dns_relay", return_value=(False, 3000.0, "timed out")),
                mock.patch.object(startup_dns_guard, "ensure_proxy_dns_relay", return_value=True) as mock_start_relay,
                mock.patch.object(
                    startup_dns_guard,
                    "probe_tun_dns",
                    side_effect=[(False, 2000.0, "timed out"), (False, 2000.0, "timed out")],
                ),
                mock.patch.object(
                    startup_dns_guard,
                    "repair_clash_runtime_dns",
                    return_value=(True, "TUN DNS 已恢复 (1.1 ms), flushdns=ok"),
                ) as mock_repair,
            ):
                r2 = watcher.step()
            self.assertEqual(r2["action"], "repaired")
            mock_start_relay.assert_called_once()
            mock_repair.assert_called_once()
            self.assertEqual(watcher.last_controller, "127.0.0.1:50099")

            # 3) 10 秒后（未过 20 秒 cooldown）即使再次双超时 -> 进入冷却防抖不重载
            now[0] = 115.0
            with (
                mock.patch.object(startup_dns_guard, "probe_clash_controller", return_value=(True, "127.0.0.1:50099")),
                mock.patch.object(startup_dns_guard, "probe_dns_relay", return_value=(True, 1.0, "rcode=0")),
                mock.patch.object(
                    startup_dns_guard,
                    "probe_tun_dns",
                    side_effect=[(False, 2000.0, "timed out"), (False, 2000.0, "timed out")],
                ),
                mock.patch.object(startup_dns_guard, "repair_clash_runtime_dns") as mock_repair_cd,
            ):
                r3 = watcher.step()
            self.assertEqual(r3["action"], "cooldown")
            mock_repair_cd.assert_not_called()

            # 4) 超过 20 秒冷却后再次双超时 -> 允许再次修复
            now[0] = 130.0
            with (
                mock.patch.object(startup_dns_guard, "probe_clash_controller", return_value=(True, "127.0.0.1:50099")),
                mock.patch.object(startup_dns_guard, "probe_dns_relay", return_value=(True, 1.0, "rcode=0")),
                mock.patch.object(
                    startup_dns_guard,
                    "probe_tun_dns",
                    side_effect=[(False, 2000.0, "timed out"), (False, 2000.0, "timed out")],
                ),
                mock.patch.object(
                    startup_dns_guard,
                    "repair_clash_runtime_dns",
                    return_value=(True, "TUN DNS 已恢复 (0.9 ms), flushdns=ok"),
                ) as mock_repair_after,
            ):
                r4 = watcher.step()
            self.assertEqual(r4["action"], "repaired")
            mock_repair_after.assert_called_once()

    def test_single_transient_timeout_does_not_trigger_reload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            watcher = startup_dns_guard.DnsGuardWatcher(
                clash_dir=Path(td),
                retry_delay=0.0,
                sleep_fn=lambda _: None,
                log_file=Path(td) / "watch.log",
            )
            with (
                mock.patch.object(startup_dns_guard, "probe_clash_controller", return_value=(True, "127.0.0.1:50001")),
                mock.patch.object(startup_dns_guard, "probe_dns_relay", return_value=(True, 1.2, "rcode=0")),
                mock.patch.object(
                    startup_dns_guard,
                    "probe_tun_dns",
                    side_effect=[(False, 2000.0, "timed out"), (True, 1.1, "ip=198.18.0.11")],
                ),
                mock.patch.object(startup_dns_guard, "repair_clash_runtime_dns") as mock_repair,
            ):
                res = watcher.step()
            self.assertEqual(res["action"], "healthy")
            self.assertFalse(res["both_ok"])
            mock_repair.assert_not_called()

    def test_healthy_restart_logs_info_without_reload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            log_file = Path(td) / "watch.log"
            watcher = startup_dns_guard.DnsGuardWatcher(
                clash_dir=Path(td),
                retry_delay=0.0,
                sleep_fn=lambda _: None,
                log_file=log_file,
            )
            watcher.state = "idle"
            with (
                mock.patch.object(startup_dns_guard, "probe_clash_controller", return_value=(True, "127.0.0.1:51234")),
                mock.patch.object(startup_dns_guard, "probe_dns_relay", return_value=(True, 1.0, "rcode=0")),
                mock.patch.object(
                    startup_dns_guard,
                    "probe_tun_dns",
                    side_effect=[(True, 0.7, "ip=198.18.0.2"), (True, 0.6, "ip=198.18.0.2")],
                ),
                mock.patch.object(startup_dns_guard, "repair_clash_runtime_dns") as mock_repair,
            ):
                res = watcher.step()
            self.assertEqual(res["action"], "healthy")
            self.assertTrue(res["both_ok"])
            mock_repair.assert_not_called()
            log_txt = log_file.read_text(encoding="utf-8")
            self.assertIn("无需热重载", log_txt)

    def test_repair_clash_runtime_dns_reloads_and_flushes_dns_preserving_profile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            clash_dir = Path(td)
            profile = clash_dir / "active.yml"
            profile.write_text("mixed-port: 7890\n", encoding="utf-8")

            with (
                mock.patch.object(startup_dns_guard, "find_active_profile", return_value=profile),
                mock.patch.object(startup_dns_guard, "ensure_proxy_dns_relay", return_value=True),
                mock.patch.object(startup_dns_guard, "find_clash_executable", return_value=Path("clash-win64.exe")),
                mock.patch.object(startup_dns_guard, "ensure_dns_config", return_value=False) as mock_dns_cfg,
                mock.patch.object(startup_dns_guard, "reload_clash_smoothly") as mock_reload,
                mock.patch.object(startup_dns_guard, "probe_tun_dns", return_value=(True, 1.4, "ip=198.18.0.3")),
                mock.patch.object(startup_dns_guard, "flush_windows_dns_cache", return_value=(True, "rc=0")) as mock_flush,
                mock.patch.object(startup_dns_guard.subprocess, "run") as mock_subproc,
            ):
                ok, detail = startup_dns_guard.repair_clash_runtime_dns(clash_dir)

            self.assertTrue(ok)
            self.assertIn("flushdns=ok", detail)
            mock_dns_cfg.assert_called_once_with(clash_dir, profile, Path("clash-win64.exe"), relay_addr=startup_dns_guard.RELAY_ADDR)
            mock_reload.assert_called_once_with(clash_dir, profile)
            mock_flush.assert_called_once()
            mock_subproc.assert_not_called()

    def test_repair_clash_runtime_dns_falls_back_to_fix_script_with_relay_and_flushes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            clash_dir = Path(td)
            profile = clash_dir / "active.yml"
            profile.write_text("mixed-port: 7890\n", encoding="utf-8")

            fake_res = mock.Mock(returncode=0)
            with (
                mock.patch.object(startup_dns_guard, "find_active_profile", return_value=profile),
                mock.patch.object(startup_dns_guard, "ensure_proxy_dns_relay", return_value=True),
                mock.patch.object(startup_dns_guard, "find_clash_executable", return_value=None),
                mock.patch.object(startup_dns_guard, "reload_clash_smoothly"),
                mock.patch.object(
                    startup_dns_guard,
                    "probe_tun_dns",
                    side_effect=[(False, 3000.0, "timed out"), (True, 1.8, "ip=198.18.0.4")],
                ),
                mock.patch.object(startup_dns_guard.subprocess, "run", return_value=fake_res) as mock_subproc,
                mock.patch.object(startup_dns_guard, "flush_windows_dns_cache", return_value=(True, "rc=0")) as mock_flush,
            ):
                ok, _ = startup_dns_guard.repair_clash_runtime_dns(clash_dir)

            self.assertTrue(ok)
            mock_subproc.assert_called_once()
            cmd = mock_subproc.call_args[0][0]
            self.assertIn("--relay", cmd)
            self.assertIn(startup_dns_guard.RELAY_ADDR, cmd)
            mock_flush.assert_called_once()


class TestWatchInstanceLock(unittest.TestCase):
    def test_lock_acquire_status_prevent_duplicate_and_release(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pid_file = Path(td) / "dns_guard_watch.pid"
            lock1 = startup_dns_guard.WatchInstanceLock(pid_file=pid_file)
            self.assertTrue(lock1.acquire())
            try:
                st = startup_dns_guard.get_watch_daemon_status(pid_file=pid_file)
                self.assertTrue(st["running"])
                self.assertEqual(st["pid"], os.getpid())
                self.assertFalse(st["stale"])

                # 同路径第二个实例不得获取锁（防止多开）
                lock2 = startup_dns_guard.WatchInstanceLock(pid_file=pid_file)
                self.assertFalse(lock2.acquire())
            finally:
                lock1.release()

            self.assertFalse(pid_file.exists())
            st_after = startup_dns_guard.get_watch_daemon_status(pid_file=pid_file)
            self.assertFalse(st_after["running"])
            self.assertIsNone(st_after["pid"])

    def test_lock_rejects_when_another_live_pid_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pid_file = Path(td) / "dns_guard_watch.pid"
            other_pid = os.getpid() + 10000
            pid_file.write_text(json.dumps({"pid": other_pid}), encoding="utf-8")

            with mock.patch.object(startup_dns_guard, "is_pid_running", return_value=True):
                st = startup_dns_guard.get_watch_daemon_status(pid_file=pid_file)
                self.assertTrue(st["running"])
                self.assertEqual(st["pid"], other_pid)

                lock = startup_dns_guard.WatchInstanceLock(pid_file=pid_file)
                self.assertFalse(lock.acquire())
                self.assertEqual(lock.existing_pid, other_pid)

    def test_stale_pid_is_detected_and_cleaned_on_acquire(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pid_file = Path(td) / "dns_guard_watch.pid"
            stale_pid = 999991
            pid_file.write_text(json.dumps({"pid": stale_pid}), encoding="utf-8")

            with mock.patch.object(startup_dns_guard, "is_pid_running", side_effect=lambda p: p == os.getpid()):
                st_before = startup_dns_guard.get_watch_daemon_status(pid_file=pid_file)
                self.assertFalse(st_before["running"])
                self.assertTrue(st_before["stale"])
                self.assertEqual(st_before["pid"], stale_pid)

                with startup_dns_guard.WatchInstanceLock(pid_file=pid_file) as lock:
                    self.assertTrue(lock.acquire())
                    st_live = startup_dns_guard.get_watch_daemon_status(pid_file=pid_file)
                    self.assertTrue(st_live["running"])
                    self.assertEqual(st_live["pid"], os.getpid())

            self.assertFalse(pid_file.exists())

    def test_watch_loop_respects_max_cycles_and_cleans_pid(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pid_file = Path(td) / "dns_guard_watch.pid"
            log_file = Path(td) / "watch.log"
            slept: list[float] = []
            with mock.patch.object(startup_dns_guard, "probe_clash_controller", return_value=(False, "")):
                rc = startup_dns_guard.watch(
                    interval=3.0,
                    cooldown=10.0,
                    max_cycles=3,
                    clash_dir=Path(td),
                    pid_file=pid_file,
                    log_file=log_file,
                    sleep_fn=slept.append,
                    retry_delay=0.0,
                )
            self.assertEqual(rc, 0)
            self.assertEqual(slept, [3.0, 3.0])
            self.assertFalse(pid_file.exists())


class TestStartupShortcutsAndCli(unittest.TestCase):
    def test_startup_shortcut_uses_watch_and_keeps_name(self) -> None:
        shortcuts = dict((name, (target, args_str)) for name, target, args_str, _ in startup_dns_guard._startup_shortcuts())
        self.assertIn("Net Guard Clash DNS.lnk", shortcuts)
        self.assertIn("Net Guard DNS Relay.lnk", shortcuts)
        _, guard_args = shortcuts["Net Guard Clash DNS.lnk"]
        self.assertIn("--watch", guard_args)
        self.assertNotIn("--run", guard_args)

    def test_main_cli_routes_watch_and_run(self) -> None:
        with mock.patch.object(startup_dns_guard, "watch", return_value=0) as mock_watch:
            rc = startup_dns_guard.main(["--watch", "--interval", "7", "--cooldown", "25", "--max-cycles", "2"])
        self.assertEqual(rc, 0)
        mock_watch.assert_called_once_with(interval=7.0, cooldown=25.0, max_cycles=2, claude_policy=None)

        with mock.patch.object(startup_dns_guard, "guard", return_value=0) as mock_guard:
            rc_run = startup_dns_guard.main(["--run", "--claude-policy", "🤖 Claude"])
        self.assertEqual(rc_run, 0)
        mock_guard.assert_called_once_with(claude_policy="🤖 Claude")

    def test_show_status_displays_cfw_risk_watch_daemon_and_drift(self) -> None:
        buf = io.StringIO()
        with (
            mock.patch.object(startup_dns_guard.subprocess, "run", return_value=mock.Mock(returncode=0)),
            mock.patch.object(
                startup_dns_guard,
                "get_watch_daemon_status",
                return_value={"running": True, "pid": 4321, "stale": False, "pid_file": "x"},
            ),
            mock.patch.object(
                startup_dns_guard,
                "detect_cfw_tun_override_risk",
                return_value={
                    "checked": True,
                    "leveldb_exists": True,
                    "files_scanned": 1,
                    "unreadable_files": 0,
                    "is_tun_enabled": True,
                    "has_tun_settings": False,
                    "risk": True,
                    "level": "high",
                    "summary": "高危测试摘要",
                },
            ),
            mock.patch.object(startup_dns_guard, "probe_dns_relay", return_value=(True, 1.5, "rcode=0")),
            mock.patch.object(startup_dns_guard, "probe_tun_dns", return_value=(True, 0.9, "ip=198.18.0.2")),
            mock.patch.object(
                startup_dns_guard,
                "detect_runtime_dns_drift",
                return_value={
                    "clash_running": True,
                    "tun_adapter_up": True,
                    "tun_dns_ok": True,
                    "tun_dns_ms": 0.9,
                    "tun_dns_info": "ip=198.18.0.2",
                    "drifted": False,
                    "summary": "运行态正常",
                },
            ),
            mock.patch.object(sys, "stdout", buf),
        ):
            rc = startup_dns_guard.show_status()

        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("PID=4321", out)
        self.assertIn("CFW覆写风险", out)
        self.assertIn("level=high", out)
        self.assertIn("127.0.0.1:1054", out)
        self.assertIn("198.18.0.2:53", out)
        self.assertIn("运行态漂移", out)


if __name__ == "__main__":
    unittest.main()
