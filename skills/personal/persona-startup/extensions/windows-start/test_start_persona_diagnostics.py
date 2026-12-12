"""Checks for the terminal configuration failure seen after a Codex update."""

import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location("start_persona", Path(__file__).with_name("start_persona.py"))
startup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(startup)


class HerdrCodexChecks(unittest.TestCase):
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
                run.return_value.stdout = r'F:\App\codex\codex.exe'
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
                run.return_value.stdout = r'C:\Program Files\WindowsApps\OpenAI.Codex_1\app\resources\codex.exe'
                startup.check_herdr_codex()
            self.assertIn("缺少完整本地后台程序", logs.output[0])


if __name__ == "__main__":
    unittest.main()
