"""Checks for the terminal configuration failure seen after a Codex update."""

import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location("start_persona", Path(__file__).with_name("start_persona.py"))
startup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(startup)


class HerdrCodexChecks(unittest.TestCase):
    def test_proxy_start_retries_then_succeeds(self):
        with patch.object(startup, 'ensure_agy_proxy', side_effect=[RuntimeError('timeout'), None]) as ensure, \
             patch.object(startup.time, 'sleep') as sleep:
            startup.start_agy_with_retry('http://127.0.0.1:1234', 'shared')
        self.assertEqual(ensure.call_count, 2)
        sleep.assert_called_once_with(10)

    def test_proxy_start_stops_after_three_failures(self):
        with patch.object(startup, 'ensure_agy_proxy', side_effect=RuntimeError('timeout')) as ensure, \
             patch.object(startup.time, 'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError, 'timeout'):
                startup.start_agy_with_retry('http://127.0.0.1:1234', 'shared')
        self.assertEqual(ensure.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_guard_verification_fails_when_native_runtime_does_not_reject(self):
        with patch.object(startup, 'configured_path', return_value=Path(__file__)), \
             patch.object(startup, 'agy_runtime_state', return_value={'package': Path(__file__)}), \
             patch.object(startup, 'run', return_value=SimpleNamespace(returncode=3)):
            with self.assertRaisesRegex(RuntimeError, 'could not be verified'):
                startup.verify_builtin_agy_guard()

    def test_guard_verification_accepts_native_runtime_refusal(self):
        with patch.object(startup, 'configured_path', return_value=Path(__file__)), \
             patch.object(startup, 'agy_runtime_state', return_value={'package': Path(__file__)}), \
             patch.object(startup, 'run', return_value=SimpleNamespace(returncode=0)):
            startup.verify_builtin_agy_guard()

    def test_missing_shell_warns_without_running_it(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"APPDATA": tmp}):
            config = Path(tmp) / "herdr" / "config.toml"
            config.parent.mkdir()
            config.write_text('[terminal]\ndefault_shell = "missing-pwsh.exe"\n', encoding="utf-8")
            with patch.object(startup, "run") as run, self.assertLogs(level="WARNING") as logs:
                startup.check_herdr_codex()
            run.assert_not_called()
            self.assertIn("终端不存在", logs.output[0])

    def test_existing_shell_checks_codex_without_starting_it(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"APPDATA": tmp}):
            shell = Path(tmp) / "pwsh.exe"
            shell.touch()
            config = Path(tmp) / "herdr" / "config.toml"
            config.parent.mkdir()
            config.write_text('[terminal]\ndefault_shell = ' + repr(shell.as_posix()) + '\n', encoding="utf-8")
            with patch.object(startup, "run") as run, self.assertLogs(level="INFO") as logs:
                run.return_value.returncode = 0
                run.return_value.stdout = json.dumps({'cli': str(Path(tmp) / 'standalone' / 'codex.exe'), 'packages': []})
                startup.check_herdr_codex()
            self.assertEqual(run.call_args.args[0], str(shell))
            self.assertIn("Get-Command codex", run.call_args.args[-1])
            self.assertIn("仍需在 Persona 中实际对话", logs.output[0])

    def test_desktop_bundled_cli_warns_about_incomplete_package(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"APPDATA": tmp}):
            shell = Path(tmp) / "pwsh.exe"
            shell.touch()
            config = Path(tmp) / "herdr" / "config.toml"
            config.parent.mkdir()
            config.write_text('[terminal]\ndefault_shell = ' + repr(shell.as_posix()) + '\n', encoding="utf-8")
            with patch.object(startup, "run") as run, self.assertLogs(level="WARNING") as logs:
                run.return_value.returncode = 0
                package = Path(tmp) / 'package'
                run.return_value.stdout = json.dumps({'cli': str(package / 'app' / 'resources' / 'codex.exe'),
                                                      'packages': [str(package)]})
                startup.check_herdr_codex()
            self.assertIn("缺少完整本地后台程序", logs.output[0])

    def test_custom_ports_and_invalid_values(self):
        with patch.object(startup, 'CONFIG', {'gateway_port': '28517', 'hub_tls_port': '28518'}):
            self.assertEqual(startup.gateway_address(), 'http://127.0.0.1:28517/')
            self.assertEqual(startup.configured_port('hub_tls_port', 18662), 28518)
        with patch.object(startup, 'CONFIG', {'gateway_port': '99999'}):
            with self.assertRaises(ValueError):
                startup.gateway_address()

    def test_configured_compose_services(self):
        with patch.object(startup, 'CONFIG', {'required_services': 'edge, hub-green'}), \
             patch.object(startup, 'wsl') as wsl:
            wsl.return_value.returncode = 0
            wsl.return_value.stdout = 'edge\nhub-green\n'
            self.assertTrue(startup.hub_services_ready())
            wsl.return_value.stdout = 'edge\n'
            self.assertFalse(startup.hub_services_ready())

    def test_compose_services_are_discovered_without_host_specific_names(self):
        def result(stdout, code=0):
            return SimpleNamespace(stdout=stdout, returncode=code)
        with patch.object(startup, 'CONFIG', {}), patch.object(startup, 'wsl') as wsl:
            wsl.side_effect = [result('front\nworker\ndatabase\n'), result('front\nworker\ndatabase\n')]
            self.assertTrue(startup.hub_services_ready())
            wsl.side_effect = [result('front\nworker\ndatabase\n'), result('front\nworker\n')]
            self.assertFalse(startup.hub_services_ready())
            wsl.side_effect = [result('')]
            self.assertFalse(startup.hub_services_ready())
            wsl.side_effect = [result('', 1)]
            self.assertFalse(startup.hub_services_ready())

    def test_binary_directory_follows_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_file = Path(tmp) / 'config' / 'persona.local.json'
            with patch.object(startup, 'CONFIG_PATH', config_file), \
                 patch.object(startup, 'CONFIG', {'windows_bin_dir': '../custom-bin'}):
                target = (Path(tmp) / 'custom-bin').resolve()
                self.assertEqual(startup.windows_program('persona-link.exe'), target / 'persona-link.exe')
                self.assertEqual(startup.windows_program('personad.exe'), target / 'personad.exe')
            with patch.object(startup, 'CONFIG', {}):
                self.assertEqual(startup.windows_program('persona-link.exe'),
                                 (Path.home() / '.persona' / 'bin' / 'persona-link.exe').resolve())


if __name__ == "__main__":
    unittest.main()
