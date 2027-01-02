"""所有 CLI 全面防护（代理防直连保险丝）模块离线单元测试（纯标准库，不联网、不改注册表）。"""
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

import cli_proxy_guard as guard  # noqa: E402


class TestProxyUrlAndRedaction(unittest.TestCase):
    def test_redact_proxy_url_hides_credentials(self) -> None:
        self.assertEqual(guard.redact_proxy_url(None), "<未设置>")
        self.assertEqual(guard.redact_proxy_url(""), "<未设置>")
        self.assertEqual(guard.redact_proxy_url("http://127.0.0.1:7890"), "http://127.0.0.1:7890")
        self.assertEqual(
            guard.redact_proxy_url("http://alice:s3cr3t@127.0.0.1:7890"),
            "http://***@127.0.0.1:7890",
        )
        self.assertEqual(
            guard.redact_proxy_url("socks5://user:pass@[::1]:1080"),
            "socks5://***@[::1]:1080",
        )

    def test_normalize_proxy_url_blocks_non_local_by_default(self) -> None:
        self.assertEqual(guard.normalize_proxy_url(None, 7890), "http://127.0.0.1:7890")
        self.assertEqual(guard.normalize_proxy_url("127.0.0.1:7891", 7890), "http://127.0.0.1:7891")
        with self.assertRaises(ValueError):
            guard.normalize_proxy_url("http://10.0.0.5:7890", 7890)
        self.assertEqual(
            guard.normalize_proxy_url("http://10.0.0.5:7890", 7890, allow_non_local=True),
            "http://10.0.0.5:7890",
        )

    def test_normalize_proxy_url_validates_scheme_and_port(self) -> None:
        with self.assertRaises(ValueError):
            guard.normalize_proxy_url("ftp://127.0.0.1:7890", 7890)
        with self.assertRaises(ValueError):
            guard.normalize_proxy_url("http://127.0.0.1", 7890)
        with self.assertRaises(ValueError):
            guard.normalize_proxy_url(None, 99999)


class TestNoProxyAndPath(unittest.TestCase):
    def test_merge_no_proxy_deduplicates_preserving_order(self) -> None:
        merged = guard.merge_no_proxy("LOCALHOST, 192.168.1.*, ::1", "localhost,127.0.0.1,::1")
        self.assertEqual(merged, "LOCALHOST,192.168.1.*,::1,127.0.0.1")

    def test_remove_path_entries_case_and_slash_insensitive(self) -> None:
        raw = r"C:\Windows\System32;D:\Legacy\bin\;C:\Tools\cli"
        new_path, removed = guard.remove_path_entries(raw, [r"d:\legacy\bin"])
        self.assertEqual(new_path, r"C:\Windows\System32;C:\Tools\cli")
        self.assertEqual(removed, ["D:\\Legacy\\bin\\"])

    def test_find_executables_in_path_respects_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d1 = Path(tmp) / "first"
            d2 = Path(tmp) / "second"
            d1.mkdir()
            d2.mkdir()
            e1 = d1 / "agy.exe"
            e2 = d2 / "agy.exe"
            e1.write_bytes(b"")
            e2.write_bytes(b"")
            hits = guard.find_executables_in_path("agy.exe", f"{d1};{d2};{d1}")
            self.assertEqual([p.resolve() for p in hits], [e1.resolve(), e2.resolve()])


class TestFuseClassificationAndFirewall(unittest.TestCase):
    def test_classify_fuse_output(self) -> None:
        ok, _ = guard.classify_fuse_output(
            1,
            'proxyconnect tcp: dial tcp 127.0.0.1:17899: connectex: No connection could be made because the target machine actively refused it.',
        )
        self.assertTrue(ok)
        ok_timeout, _ = guard.classify_fuse_output(1, "context deadline exceeded (Client.Timeout)")
        self.assertFalse(ok_timeout)
        ok_zero, _ = guard.classify_fuse_output(0, "HTTP 204")
        self.assertFalse(ok_zero)

    def test_format_firewall_command(self) -> None:
        cmd = guard.format_firewall_command(Path(r"C:\Tools\O'Brien\agy.exe"))
        self.assertIn("-Direction Outbound -Action Block", cmd)
        self.assertIn("-RemoteAddress Internet", cmd)
        self.assertIn(r"C:\Tools\O''Brien\agy.exe", cmd)


class TestBackupApplyRestore(unittest.TestCase):
    def test_save_initial_backup_preserves_earliest_original(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bp = Path(tmp) / "backup.json"
            first = {"HTTP_PROXY": {"exists": False, "value": None, "kind": None}}
            _, created1 = guard.save_initial_backup(bp, first)
            self.assertTrue(created1)

            second = {
                "HTTP_PROXY": {"exists": True, "value": "http://127.0.0.1:7890", "kind": 1},
                "Path": {"exists": True, "value": r"C:\A;D:\B", "kind": 2},
            }
            payload, created2 = guard.save_initial_backup(bp, second)
            self.assertFalse(created2)
            # 已有键保留最早原始值，新增键补齐
            self.assertEqual(payload["original_vars"]["HTTP_PROXY"]["exists"], False)
            self.assertEqual(payload["original_vars"]["Path"]["value"], r"C:\A;D:\B")

    def test_apply_dry_run_does_not_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bp = Path(tmp) / "backup.json"
            fake_snap = {
                "HTTP_PROXY": {"exists": False, "value": None, "kind": None},
                "HTTPS_PROXY": {"exists": False, "value": None, "kind": None},
                "NO_PROXY": {"exists": True, "value": "localhost", "kind": 1},
            }
            with mock.patch.object(guard, "snapshot_current_vars", return_value=fake_snap), \
                 mock.patch.object(guard, "write_user_env_raw") as mock_write, \
                 mock.patch.object(guard, "broadcast_env_change") as mock_broadcast:
                rc = guard.main(["--apply", "--dry-run", "--backup-path", str(bp)])
            self.assertEqual(rc, 0)
            self.assertFalse(bp.exists())
            mock_write.assert_not_called()
            mock_broadcast.assert_not_called()

    def test_apply_and_restore_roundtrip_mocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bp = Path(tmp) / "backup.json"
            fake_snap = {
                "HTTP_PROXY": {"exists": False, "value": None, "kind": None},
                "HTTPS_PROXY": {"exists": True, "value": "http://127.0.0.1:8888", "kind": 1},
                "NO_PROXY": {"exists": True, "value": "localhost", "kind": 1},
                "Path": {"exists": True, "value": r"C:\Keep;D:\OldBin", "kind": 2},
            }
            with mock.patch.object(guard, "snapshot_current_vars", return_value=fake_snap), \
                 mock.patch.object(guard, "write_user_env_raw") as mock_write, \
                 mock.patch.object(guard, "broadcast_env_change", return_value=True):
                rc_apply = guard.main(
                    ["--apply", "--port", "7890", "--remove-path", r"D:\OldBin", "--backup-path", str(bp)]
                )
            self.assertEqual(rc_apply, 0)
            self.assertTrue(bp.exists())
            calls = {c.args[0]: (c.args[1], c.args[2]) for c in mock_write.call_args_list}
            self.assertEqual(calls["HTTP_PROXY"][0], "http://127.0.0.1:7890")
            self.assertEqual(calls["HTTPS_PROXY"][0], "http://127.0.0.1:7890")
            self.assertEqual(calls["NO_PROXY"][0], "localhost,127.0.0.1,::1")
            self.assertEqual(calls["Path"], (r"C:\Keep", 2))

            with mock.patch.object(guard, "write_user_env_raw") as mock_restore_write, \
                 mock.patch.object(guard, "broadcast_env_change", return_value=True):
                rc_restore = guard.main(["--restore", "--backup-path", str(bp)])
            self.assertEqual(rc_restore, 0)
            rcalls = {c.args[0]: c.args[1:] for c in mock_restore_write.call_args_list}
            self.assertEqual(rcalls["HTTP_PROXY"], (None,))
            self.assertEqual(rcalls["HTTPS_PROXY"], ("http://127.0.0.1:8888", 1))
            self.assertEqual(rcalls["NO_PROXY"], ("localhost", 1))
            self.assertEqual(rcalls["Path"], (r"C:\Keep;D:\OldBin", 2))
            saved = json.loads(bp.read_text(encoding="utf-8"))
            self.assertEqual(saved["schema_version"], 1)


if __name__ == "__main__":
    unittest.main()
