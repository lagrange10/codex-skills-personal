"""Regression tests for read-only selection and bounded Win32 readiness."""
import unittest
from contextlib import ExitStack
from dataclasses import replace
from unittest.mock import Mock, patch

import pywintypes

import window_readiness as ready


CONFIG = {"app": "example.exe", "window": "Planner", "window_readiness": {
    "enabled": True, "executable": r"C:\Example\Fixture\Example\example.exe", "entry_window": "Main",
}}
PREFERRED = ready.WindowIdentity(100, 11, 10, 50, "preferred")
ENTRY = replace(PREFERRED, hwnd=200, role="entry")


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.desktop = Mock(spec=ready.Desktop)
        self.desktop.find.return_value = ([PREFERRED, ENTRY], {(10, 50)})
        self.desktop.state.return_value = "visible"
        self.desktop.app_running.return_value = False
        self.desktop.entry_exposed.return_value = True
        self.readiness = ready.WindowReadiness(CONFIG, self.desktop)
        self.restore = Mock(return_value=True)
        self.gui = Mock()
        self.gui.GetForegroundWindow.return_value = 999
        for name, value in {"show_async": self.restore, "win32gui": self.gui, "sleep": Mock()}.items():
            patcher = patch.object(ready, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_visible_preferred_leaves_focus_alone(self):
        self.assertEqual(self.readiness.prepare(), (PREFERRED, "already_visible"))
        self.restore.assert_not_called()
        self.gui.GetForegroundWindow.assert_not_called()
        self.gui.SetForegroundWindow.assert_not_called()

    def test_restore_exact_preferred_once(self):
        self.desktop.state.side_effect = ["minimized", "minimized", "visible", "visible"]
        self.assertEqual(self.readiness.prepare(), (PREFERRED, "restored"))
        self.restore.assert_called_once_with(PREFERRED.hwnd, ready.win32con.SW_RESTORE)
        self.gui.GetForegroundWindow.assert_not_called()
        self.gui.SetForegroundWindow.assert_not_called()

    def test_missing_preferred_prepares_only_exact_entry(self):
        self.desktop.find.return_value = ([ENTRY], {(10, 50)})
        self.gui.GetForegroundWindow.side_effect = [999, ENTRY.hwnd]
        self.assertEqual(self.readiness.prepare(), (ENTRY, "entry_ready"))
        self.restore.assert_not_called()
        self.gui.SetForegroundWindow.assert_called_once_with(ENTRY.hwnd)

    def test_missing_duplicate_and_other_bindable_process_fail_closed(self):
        cases = [([], set(), "app_not_running"),
                 ([PREFERRED, replace(PREFERRED, hwnd=300)], {(10, 50)}, "ambiguous_target"),
                 ([ENTRY, replace(ENTRY, hwnd=300)], {(10, 50)}, "ambiguous_target"),
                 ([PREFERRED, ENTRY], {(10, 50), (11, 60)}, "ambiguous_process")]
        for matches, bindable, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(ready.ReadinessError, reason):
                self.desktop.find.return_value = (matches, bindable)
                self.readiness.prepare()
        self.restore.assert_not_called()
        self.gui.SetForegroundWindow.assert_not_called()

    def test_pid_reuse_prevents_window_change(self):
        self.desktop.find.side_effect = [([PREFERRED], {(10, 50)}),
                                         ([replace(PREFERRED, started=51)], {(10, 51)})]
        with self.assertRaisesRegex(ready.ReadinessError, "target_changed"):
            self.readiness.prepare()
        self.restore.assert_not_called()
        self.gui.SetForegroundWindow.assert_not_called()

    def test_hidden_or_off_screen_window_does_not_use_entry(self):
        for state in ("hidden", "off_screen"):
            self.desktop.state.return_value = state
            with self.subTest(state=state), self.assertRaisesRegex(ready.ReadinessError, "target_not_visible"):
                self.readiness.prepare()
        self.restore.assert_not_called()
        self.gui.SetForegroundWindow.assert_not_called()

    def test_restore_denial_and_timeout_stop(self):
        self.desktop.state.return_value = "minimized"
        self.restore.return_value = False
        with self.assertRaisesRegex(ready.ReadinessError, "restore_rejected"):
            self.readiness.prepare()
        self.restore.reset_mock(return_value=True)
        with patch.object(ready, "monotonic", side_effect=[0, 2]), \
                self.assertRaisesRegex(ready.ReadinessError, "restore_timeout"):
            self.readiness.prepare()
        self.restore.assert_called_once_with(PREFERRED.hwnd, ready.win32con.SW_RESTORE)
        self.gui.SetForegroundWindow.assert_not_called()

    def test_foreground_denial_reorders_only_the_verified_entry(self):
        self.desktop.find.return_value = ([ENTRY], {(10, 50)})
        self.gui.SetForegroundWindow.side_effect = pywintypes.error(0, "SetForegroundWindow", "denied")
        self.desktop.entry_exposed.return_value = True
        self.assertEqual(self.readiness.prepare(), (ENTRY, "entry_ready"))
        flags = (ready.win32con.SWP_NOMOVE | ready.win32con.SWP_NOSIZE |
                 ready.win32con.SWP_NOACTIVATE | ready.win32con.SWP_NOOWNERZORDER)
        self.gui.SetWindowPos.assert_called_once_with(ENTRY.hwnd, ready.win32con.HWND_TOP, 0, 0, 0, 0, flags)
        self.desktop.entry_exposed.assert_called_once_with(ENTRY.hwnd)
        self.gui.SetForegroundWindow.assert_called_once_with(ENTRY.hwnd)
        self.restore.assert_not_called()

    def test_entry_still_obscured_after_one_reorder_stops(self):
        self.desktop.find.return_value = ([ENTRY], {(10, 50)})
        self.gui.SetForegroundWindow.side_effect = pywintypes.error(0, "SetForegroundWindow", "denied")
        self.desktop.entry_exposed.return_value = False
        with patch.object(ready, "monotonic", side_effect=[0, 1]), \
                self.assertRaisesRegex(ready.ReadinessError, "entry_obscured"):
            self.readiness.prepare()
        self.gui.SetWindowPos.assert_called_once()
        self.restore.assert_not_called()

    def test_entry_reorder_denial_stops(self):
        self.desktop.find.return_value = ([ENTRY], {(10, 50)})
        self.gui.SetForegroundWindow.side_effect = pywintypes.error(0, "SetForegroundWindow", "denied")
        self.gui.SetWindowPos.side_effect = pywintypes.error(5, "SetWindowPos", "denied")
        with self.assertRaisesRegex(ready.ReadinessError, "entry_reorder_denied"):
            self.readiness.prepare()
        self.desktop.entry_exposed.assert_not_called()
        self.restore.assert_not_called()

    def test_opted_in_primary_move_keeps_size_and_focus(self):
        self.readiness.move_entry_to_primary = True
        self.desktop.find.return_value = ([ENTRY], {(10, 50)})
        self.gui.SetForegroundWindow.side_effect = pywintypes.error(0, "SetForegroundWindow", "denied")
        self.gui.GetWindowRect.return_value = (2425, 160, 3625, 960)
        self.desktop.entry_exposed.side_effect = [False, True]
        with patch.object(ready, "win32api") as monitors, patch.object(ready, "monotonic", side_effect=[0, 1, 1]):
            monitors.MonitorFromPoint.return_value = 1
            monitors.MonitorFromWindow.return_value = 2
            monitors.GetMonitorInfo.return_value = {"Work": (0, 0, 1920, 1040)}
            self.assertEqual(self.readiness.prepare(), (ENTRY, "entry_ready"))
        flags = ready.win32con.SWP_NOSIZE | ready.win32con.SWP_NOACTIVATE | ready.win32con.SWP_NOOWNERZORDER
        self.assertEqual(self.gui.SetWindowPos.call_count, 2)
        self.gui.SetWindowPos.assert_called_with(ENTRY.hwnd, ready.win32con.HWND_TOP, 360, 120, 0, 0, flags)

    def test_disconnected_session_stops_before_enumeration(self):
        desktop = ready.Desktop()
        with patch.object(ready.win32ts, "WTSQuerySessionInformation", return_value=4), \
                self.assertRaisesRegex(ready.ReadinessError, "session_unavailable"):
            desktop.find(self.readiness.executable, self.readiness.titles)
        self.gui.EnumWindows.assert_not_called()
        self.restore.assert_not_called()

    def test_running_without_windows_is_distinct_and_does_not_launch(self):
        self.desktop.find.return_value = ([], set())
        self.desktop.app_running.return_value = True
        with patch.object(ready.subprocess, "Popen") as spawn, \
                self.assertRaisesRegex(ready.ReadinessError, "entry_window_missing"):
            self.readiness.prepare()
        spawn.assert_not_called()

    def test_configured_startup_is_serialized(self):
        startup = {"enabled": True, "launcher": r"C:\Example\Fixture\example.exe",
                   "install_record": r"Software\Microsoft\Windows\CurrentVersion\Uninstall\example",
                   "launcher_sha256": "a" * 64, "executable_sha256": "b" * 64}
        cfg = dict(CONFIG, window_readiness=dict(CONFIG["window_readiness"], start_if_exited=startup))
        readiness = ready.WindowReadiness(cfg, self.desktop)
        mutex = Mock()
        with patch.object(ready.win32event, "CreateMutex", return_value=mutex), \
                patch.object(ready.win32event, "ReleaseMutex") as release, \
                patch.object(readiness, "start_application", return_value=ENTRY) as start:
            with patch.object(ready.win32event, "WaitForSingleObject", return_value=ready.win32event.WAIT_TIMEOUT), \
                    self.assertRaisesRegex(ready.ReadinessError, "startup_in_progress"):
                readiness.recover_missing()
            start.assert_not_called()
            with patch.object(ready.win32event, "WaitForSingleObject", return_value=ready.win32event.WAIT_OBJECT_0):
                self.assertEqual(readiness.recover_missing(), ENTRY)
            start.assert_called_once_with()
            release.assert_called_once_with(mutex)

    def test_other_session_blocks_process_recovery(self):
        desktop = ready.Desktop()
        rows = [(desktop.session + 1, 12, "example.exe", None)]
        with patch.object(desktop, "check"), patch.object(ready.win32ts, "WTSEnumerateProcesses", return_value=rows), \
                patch.object(desktop, "process") as process, \
                self.assertRaisesRegex(ready.ReadinessError, "session_unavailable"):
            desktop.app_running(self.readiness.executable, None)
        process.assert_not_called()

    def test_registered_version_resolves_to_one_exact_signed_image(self):
        registration = {"enabled": True, "root": r"C:\Example\Fixture",
                        "install_record": r"Software\Microsoft\Windows\CurrentVersion\Uninstall\example",
                        "signer_sha256": "b" * 64}
        cfg = dict(CONFIG, window_readiness=dict(CONFIG["window_readiness"], registered_install=registration))
        with patch.object(ready, "registered_version", return_value="3.2.1") as version, \
                patch.object(ready, "image_stamp", return_value=(1, 2, 3, 4, 5)), \
                patch.object(ready, "verify_signer") as signature:
            readiness = ready.WindowReadiness(cfg, self.desktop)
            image = ready.PureWindowsPath(r"C:\Example\Fixture\app-3.2.1\example.exe")
            signature.assert_called_once_with(image, registration["signer_sha256"])
            self.assertEqual(readiness.select(), PREFERRED)
            self.desktop.find.assert_called_once_with(image, readiness.titles)
            version.return_value = "3.2.2"
            with self.assertRaisesRegex(ready.ReadinessError, "install_unverified"):
                readiness.select()
            self.desktop.find.assert_called_once()

    def test_compact_preferred_uses_dpi_and_tracking_minimum(self):
        self.readiness.compact_size = (416, 608)
        self.gui.GetWindowLong.return_value = 0
        self.gui.GetWindowRect.return_value = (0, 0, 1000, 1000)

        def minimum(hwnd, message, _wparam, pointer, _flags, _timeout, _result):
            self.assertEqual((hwnd, message), (PREFERRED.hwnd, ready.win32con.WM_GETMINMAXINFO))
            ready.MinMaxInfo.from_address(pointer).min_track = ready.wintypes.POINT(700, 900)
            return 1

        with patch.object(ready, "thread_dpi_context", return_value=7) as dpi_context, \
                patch.object(ready, "window_dpi", return_value=144), \
                patch.object(ready, "message_timeout", side_effect=minimum):
            self.assertEqual(self.readiness.prepare(), (PREFERRED, "already_visible"))
        flags = (ready.win32con.SWP_NOMOVE | ready.win32con.SWP_NOACTIVATE |
                 ready.win32con.SWP_NOZORDER | ready.win32con.SWP_NOOWNERZORDER)
        self.gui.SetWindowPos.assert_called_once_with(PREFERRED.hwnd, ready.win32con.HWND_TOP, 0, 0, 700, 912, flags)
        self.assertEqual(dpi_context.call_args_list[-1].args, (7,))

    def test_compact_does_not_resize_smaller_or_maximized_window(self):
        self.readiness.compact_size = (416, 608)
        self.gui.GetWindowRect.return_value = (0, 0, 416, 608)
        with patch.object(ready, "thread_dpi_context", return_value=7), \
                patch.object(ready, "window_dpi", return_value=96), \
                patch.object(ready, "message_timeout") as query:
            for style in (0, ready.win32con.WS_MAXIMIZE):
                self.gui.GetWindowLong.return_value = style
                self.assertEqual(self.readiness.prepare(), (PREFERRED, "already_visible"))
        query.assert_not_called()
        self.gui.SetWindowPos.assert_not_called()

    def test_compact_leaves_the_entry_window_alone(self):
        self.readiness.compact_size = (416, 608)
        self.desktop.find.return_value = ([ENTRY], {(10, 50)})
        self.gui.GetForegroundWindow.return_value = ENTRY.hwnd
        with patch.object(ready, "thread_dpi_context") as context:
            self.assertEqual(self.readiness.prepare(), (ENTRY, "entry_ready"))
        context.assert_not_called()
        self.gui.SetWindowPos.assert_not_called()

    def test_optional_compact_failures_keep_verified_window_readable(self):
        self.readiness.compact_size = (416, 608)
        self.gui.GetWindowLong.return_value = 0

        def minimum(_hwnd, _message, _wparam, pointer, _flags, _timeout, _result):
            ready.MinMaxInfo.from_address(pointer).min_track = ready.wintypes.POINT(416, 608)
            return 1

        modes = {"thread_dpi_context": {"return_value": 0},
                 "window_dpi": {"return_value": 0},
                 "message_timeout": {"return_value": 0},
                 "invalid_minimum": {"return_value": 1},
                 "GetWindowRect": {"side_effect": pywintypes.error(5, "GetWindowRect", "denied")},
                 "SetWindowPos": {"side_effect": pywintypes.error(5, "SetWindowPos", "denied")}}
        for operation, refusal in modes.items():
            defaults = {"thread_dpi_context": {"return_value": 7}, "window_dpi": {"return_value": 96},
                        "message_timeout": {"side_effect": minimum}}
            if operation == "invalid_minimum":
                defaults["message_timeout"] = refusal
            elif operation in defaults:
                defaults[operation] = refusal
            with self.subTest(operation=operation), ExitStack() as patches:
                for name, options in defaults.items():
                    patches.enter_context(patch.object(ready, name, **options))
                rectangle = Mock(return_value=(0, 0, 900, 700))
                resize = Mock()
                if operation == "GetWindowRect":
                    rectangle.side_effect = refusal["side_effect"]
                if operation == "SetWindowPos":
                    resize.side_effect = refusal["side_effect"]
                patches.enter_context(patch.object(self.gui, "GetWindowRect", rectangle))
                patches.enter_context(patch.object(self.gui, "SetWindowPos", resize))
                self.assertEqual(self.readiness.prepare(), (PREFERRED, "already_visible"))
                self.assertEqual(resize.call_count, int(operation == "SetWindowPos"))

    def test_optional_compact_refusal_still_checks_identity_and_session(self):
        self.readiness.compact_size = (416, 608)
        present = ([PREFERRED], {(10, 50)})
        cases = [("target_changed", ([replace(PREFERRED, started=51)], {(10, 51)})),
                 ("session_unavailable", ready.ReadinessError("session_unavailable: controlled test"))]
        for reason, changed in cases:
            self.desktop.find.side_effect = [present, changed]
            with self.subTest(reason=reason), patch.object(ready, "thread_dpi_context", return_value=0), \
                    self.assertRaisesRegex(ready.ReadinessError, reason):
                self.readiness.compact_preferred(PREFERRED)
        self.gui.SetWindowPos.assert_not_called()


if __name__ == "__main__":
    unittest.main()
