"""Prepare one configured Win32 target before the private companion starts."""
import ctypes
import hashlib
import os
import re
import subprocess
import winreg
from contextlib import suppress
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from time import monotonic, sleep

import pywintypes
import win32api
import win32con
import win32event
import win32gui
import win32process
import win32service
import win32ts


kernel = ctypes.WinDLL("kernel32", use_last_error=True)
image_name = kernel.QueryFullProcessImageNameW
image_name.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
process_times = kernel.GetProcessTimes
process_times.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
user32 = ctypes.WinDLL("user32", use_last_error=True)
show_async = user32.ShowWindowAsync
show_async.argtypes = (wintypes.HWND, ctypes.c_int)
thread_dpi_context = user32.SetThreadDpiAwarenessContext
thread_dpi_context.argtypes = (ctypes.c_void_p,)
thread_dpi_context.restype = ctypes.c_void_p
window_dpi = user32.GetDpiForWindow
window_dpi.argtypes = (wintypes.HWND,)
window_dpi.restype = wintypes.UINT
message_timeout = user32.SendMessageTimeoutW
message_timeout.argtypes = (wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t,
                            wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t))
message_timeout.restype = ctypes.c_ssize_t
PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
MINMAX_QUERY_FLAGS = 0x23  # SMTO_BLOCK | SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT
dwm_attribute = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
dwm_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
DWMWA_CLOAKED = 14
INSTALL_RECORD = r"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\[^\\]+"
VERSION = r"\d+(?:\.\d+){1,3}"
SHA256 = r"[0-9a-fA-F]{64}"
VERIFY_SIGNATURE = r"""
$ErrorActionPreference = 'Stop'
Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Security\Microsoft.PowerShell.Security.psd1"
$signature = Get-AuthenticodeSignature -LiteralPath $env:FREEFALL_VERIFIED_IMAGE
if ($signature.Status -ne 'Valid' -or $null -eq $signature.SignerCertificate) { exit 1 }
$sha = [System.Security.Cryptography.SHA256]::Create()
[BitConverter]::ToString($sha.ComputeHash($signature.SignerCertificate.RawData)).Replace('-', '')
"""


class ReadinessError(RuntimeError):
    pass


class NoWindow(ReadinessError):
    pass


class MinMaxInfo(ctypes.Structure):
    _fields_ = [(name, wintypes.POINT) for name in ("reserved", "max_size", "max_pos", "min_track", "max_track")]


def registered_version(root, record):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, record) as key:
            location, _ = winreg.QueryValueEx(key, "InstallLocation")
            version, _ = winreg.QueryValueEx(key, "DisplayVersion")
        if PureWindowsPath(location) != root or re.fullmatch(VERSION, version) is None:
            raise ReadinessError("install_unverified: registered installation root or version does not match")
        return version
    except (OSError, TypeError) as exc:
        raise ReadinessError("install_unverified: cannot read the pinned current-user installation record") from exc


def image_stamp(executable):
    path = Path(executable)
    try:
        if PureWindowsPath(path.resolve(strict=True)) != executable:
            raise ReadinessError("install_unverified: registered image resolves outside its exact path")
        info = path.stat()
    except OSError as exc:
        raise ReadinessError("install_unverified: cannot stat the registered application image") from exc
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def verify_signer(executable, signer):
    powershell = Path(win32api.GetSystemDirectory()) / "WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", VERIFY_SIGNATURE],
            env=dict(os.environ, FREEFALL_VERIFIED_IMAGE=str(executable)), capture_output=True,
            stdin=subprocess.DEVNULL, encoding="ascii", errors="replace", timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ReadinessError("install_unverified: Windows signature verification could not finish") from exc
    if result.returncode or result.stdout.strip().casefold() != signer.casefold():
        raise ReadinessError("install_unverified: registered image lacks a valid signature from the pinned signer")


@dataclass(frozen=True)
class WindowIdentity:
    hwnd: int
    thread: int
    pid: int
    started: int
    role: str


class Desktop:
    def __init__(self):
        self.session = win32ts.ProcessIdToSessionId(os.getpid())

    def check(self):
        try:
            if not self.session or win32ts.WTSQuerySessionInformation(
                None, self.session, win32ts.WTSConnectState
            ) != win32ts.WTSActive:
                raise ReadinessError("session_unavailable: Windows session is not active")
            desktop = win32service.OpenInputDesktop(0, False, win32con.DESKTOP_READOBJECTS)
            try:
                station = win32service.GetProcessWindowStation()
                thread_desktop = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
                name = win32service.GetUserObjectInformation
                if (name(station, win32con.UOI_NAME), name(desktop, win32con.UOI_NAME),
                    name(thread_desktop, win32con.UOI_NAME)) != ("WinSta0", "Default", "Default"):
                    raise ReadinessError("session_unavailable: the interactive Default desktop is not available")
            finally:
                desktop.CloseDesktop()
        except pywintypes.error as exc:
            raise ReadinessError(f"session_unavailable: desktop/session query failed ({exc.winerror})") from exc

    def process(self, pid):
        try:
            handle = win32api.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | win32con.SYNCHRONIZE, False, pid)
            try:
                if win32event.WaitForSingleObject(handle, 0) != win32event.WAIT_TIMEOUT:
                    return None
                path = ctypes.create_unicode_buffer(32768)
                length = wintypes.DWORD(len(path))
                created, exited, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
                if not image_name(int(handle), 0, path, ctypes.byref(length)) or not process_times(
                    int(handle), created, exited, kernel_time, user_time
                ):
                    return None
                started = created.dwHighDateTime << 32 | created.dwLowDateTime
                if started and win32event.WaitForSingleObject(handle, 0) == win32event.WAIT_TIMEOUT:
                    return PureWindowsPath(path.value), started
            finally:
                handle.Close()
        except pywintypes.error:
            return None

    def app_running(self, executable, launcher):
        self.check()
        try:
            processes = win32ts.WTSEnumerateProcesses(None, 1, 0)
        except pywintypes.error as exc:
            raise ReadinessError(f"process_inventory_unavailable: cannot enumerate Windows processes ({exc.winerror})") from exc
        found = False
        for session, pid, name, _ in processes:
            if name.casefold() != executable.name.casefold():
                continue
            if session != self.session:
                raise ReadinessError("session_unavailable: an application process is in another Windows session")
            owner = self.process(pid)
            if not owner:
                raise ReadinessError("owner_unverified: cannot verify a running application process")
            if owner[0] != executable and owner[0] != launcher:
                raise ReadinessError("executable_mismatch: application process belongs to a different installation")
            found = True
        return found

    def find(self, executable, titles):
        self.check()
        handles = []
        win32gui.EnumWindows(lambda hwnd, _: handles.append(hwnd), None)
        matches, bindable = [], set()
        processes = {}
        for hwnd in handles:
            title = win32gui.GetWindowText(hwnd)
            role = titles.get(title)
            visible = win32gui.IsWindowVisible(hwnd)
            if not role and not visible:
                continue
            try:
                thread, pid = win32process.GetWindowThreadProcessId(hwnd)
            except pywintypes.error:
                if role:
                    raise
                continue
            if pid not in processes:
                processes[pid] = self.process(pid)
            process = processes[pid]
            if process is None:
                if role:
                    raise ReadinessError("owner_unverified: cannot verify the process of an exact-caption window")
                continue
            path, started = process
            if path.stem.casefold() != executable.stem.casefold():
                continue
            if visible and not win32gui.IsIconic(hwnd) and not self.cloaked(hwnd):
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                if right > left and bottom > top:
                    bindable.add((pid, started))
            if role:
                if path != executable:
                    raise ReadinessError("executable_mismatch: exact caption owned by a different installation")
                if win32ts.ProcessIdToSessionId(pid) != self.session:
                    raise ReadinessError("session_unavailable: target is in another Windows session")
                matches.append(WindowIdentity(hwnd, thread, pid, started, role))
        return matches, bindable

    def cloaked(self, hwnd):
        value = wintypes.DWORD()
        result = dwm_attribute(hwnd, DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value))
        if result:
            raise ReadinessError("window_state_unavailable: could not verify DWM window visibility")
        return bool(value.value)

    def state(self, window, executable, titles):
        hwnd = window.hwnd
        thread, pid = win32process.GetWindowThreadProcessId(hwnd)
        if ((thread, pid) != (window.thread, window.pid) or
                titles.get(win32gui.GetWindowText(hwnd)) != window.role or
                self.process(pid) != (executable, window.started)):
            raise ReadinessError("target_changed: window or owning process identity changed")
        if not win32gui.IsWindowVisible(hwnd) or self.cloaked(hwnd):
            return "hidden"
        if win32gui.IsIconic(hwnd):
            return "minimized"
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        if right > left and bottom > top and win32api.MonitorFromRect((left, top, right, bottom), 0):
            return "visible"
        return "off_screen"


    def entry_exposed(self, hwnd):
        left, top, right, bottom = win32gui.GetClientRect(hwnd)
        if right <= left or bottom <= top:
            return False
        y = top + (bottom - top) // 2
        for column in (1, 4, 7):
            x = left + (right - left) * column // 8
            point = win32gui.ClientToScreen(hwnd, (x, y))
            hit = win32gui.WindowFromPoint(point)
            if not hit or win32gui.GetAncestor(hit, win32con.GA_ROOT) != hwnd:
                return False
        return True


class WindowReadiness:
    def __init__(self, config, desktop=None):
        settings = config["window_readiness"]
        app = config["app"]
        if not isinstance(app, str) or PureWindowsPath(app).name != app or not app.lower().endswith(".exe"):
            raise ReadinessError("invalid_configuration: application must be an executable basename")
        pinned_path = settings.get("executable")
        entry = settings.get("entry_window")
        if entry is not None and (not isinstance(entry, str) or not entry.strip() or entry == config["window"]):
            raise ReadinessError("invalid_configuration: entry caption does not match")
        self.titles = {config["window"]: "preferred"}
        if entry is not None:
            self.titles[entry] = "entry"
        self.desktop = desktop if desktop is not None else Desktop()
        install = settings.get("registered_install", {})
        if not isinstance(install, dict):
            raise ReadinessError("invalid_configuration: registered_install must be an object")
        self.registered_root = None
        if install.get("enabled") is True:
            root, record, signer = (install.get(key) for key in ("root", "install_record", "signer_sha256"))
            if (not isinstance(root, str) or not PureWindowsPath(root).is_absolute() or
                    not isinstance(record, str) or not re.fullmatch(INSTALL_RECORD, record, re.IGNORECASE) or
                    not isinstance(signer, str) or not re.fullmatch(SHA256, signer)):
                raise ReadinessError("invalid_configuration: registered install needs an exact root, record and signer pin")
            self.desktop.check()
            self.registered_root = PureWindowsPath(root)
            self.install_record = record
            self.version = registered_version(self.registered_root, record)
            self.executable = self.registered_root / ("app-" + self.version) / app
            self.verified_stamp = image_stamp(self.executable)
            verify_signer(self.executable, signer)
            self.verify_registered_image()
        else:
            if not isinstance(pinned_path, str) or not PureWindowsPath(pinned_path).is_absolute():
                raise ReadinessError("invalid_configuration: window readiness needs a full executable path")
            self.executable = PureWindowsPath(pinned_path)
        if self.executable.name.casefold() != app.casefold():
            raise ReadinessError("invalid_configuration: executable name does not match")
        self.start = settings.get("start_if_exited", {})
        if not isinstance(self.start, dict):
            raise ReadinessError("invalid_configuration: start_if_exited must be an object")
        self.move_entry_to_primary = settings.get("move_entry_to_primary") is True
        compact = settings.get("compact_preferred", {})
        if not isinstance(compact, dict):
            raise ReadinessError("invalid_configuration: compact_preferred must be an object")
        self.compact_size = None
        if compact.get("enabled") is True:
            size = compact.get("width_dip"), compact.get("height_dip")
            if any(type(value) is not int or value <= 0 for value in size):
                raise ReadinessError("invalid_configuration: compact size needs positive width_dip and height_dip")
            self.compact_size = size
        self.launcher = None
        self.app_started = False
        if self.start.get("enabled") is True:
            launcher = self.start.get("launcher")
            if self.registered_root is None:
                self.install_record = self.start.get("install_record")
            if (not isinstance(launcher, str) or not isinstance(self.install_record, str) or
                    not re.fullmatch(INSTALL_RECORD, self.install_record, re.IGNORECASE)):
                raise ReadinessError("invalid_configuration: startup needs the installed launcher and current-user install record")
            self.launcher = PureWindowsPath(launcher)
            hashes = ("launcher_sha256", "executable_sha256") if self.registered_root is None else ("launcher_sha256",)
            if (not entry or not self.launcher.is_absolute() or self.launcher == self.executable or
                    self.launcher.name != self.executable.name or self.launcher.parent != self.executable.parent.parent or
                    any(not re.fullmatch(SHA256, str(self.start.get(key, ""))) for key in hashes)):
                raise ReadinessError("invalid_configuration: startup needs a pinned launcher, verified executable and entry caption")

    def verify_registered_image(self):
        if (registered_version(self.registered_root, self.install_record) != self.version or
                image_stamp(self.executable) != self.verified_stamp):
            raise ReadinessError("install_unverified: registered version or verified image changed during readiness")

    def select(self):
        if self.registered_root is not None:
            self.verify_registered_image()
        try:
            matches, bindable = self.desktop.find(self.executable, self.titles)
        except pywintypes.error as exc:
            raise ReadinessError(f"window_inventory_changed: cannot verify window identity ({exc.winerror})") from exc
        preferred = [window for window in matches if window.role == "preferred"]
        candidates = preferred or matches
        if not candidates:
            raise NoWindow("target_missing: no exact preferred or configured entry window")
        if len(candidates) != 1:
            raise ReadinessError("ambiguous_target: multiple windows have the selected exact caption")
        window = candidates[0]
        if bindable - {(window.pid, window.started)}:
            raise ReadinessError("ambiguous_process: another instance can match Freefall's private application binding")
        return window

    def verify(self, expected, visible=True):
        if self.select() != expected:
            raise ReadinessError("target_changed: window or owning process identity changed")
        try:
            state = self.desktop.state(expected, self.executable, self.titles)
        except pywintypes.error as exc:
            raise ReadinessError(f"window_state_unavailable: cannot verify target state ({exc.winerror})") from exc
        if visible and state != "visible":
            raise ReadinessError(f"target_not_visible: target is {state}")
        return state

    def recover_missing(self):
        if self.desktop.app_running(self.executable, self.launcher):
            raise ReadinessError("entry_window_missing: application is running, but no exact preferred or entry window exists")
        if self.launcher is None:
            raise ReadinessError("app_not_running: application is absent and automatic startup is disabled")

        mutex = win32event.CreateMutex(None, False, "Local\\FreefallBriefStartup-" + self.executable.name.casefold())
        try:
            status = win32event.WaitForSingleObject(mutex, 0)
            if status == win32event.WAIT_TIMEOUT:
                raise ReadinessError("startup_in_progress: another Freefall session is preparing application startup")
            if status not in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED):
                raise ReadinessError("startup_uncertain: cannot acquire the session startup mutex")
            try:
                if status == win32event.WAIT_ABANDONED:
                    raise ReadinessError("startup_uncertain: previous startup was interrupted")
                return self.start_application()
            finally:
                win32event.ReleaseMutex(mutex)
        finally:
            mutex.Close()

    def start_application(self):
        install_root = Path(self.launcher.parent)
        version = registered_version(self.launcher.parent, self.install_record)
        if self.executable.parent.name != "app-" + version:
            raise ReadinessError("install_unverified: registered application version changed")
        installed_version = tuple(map(int, version.split(".")))
        try:
            for directory in install_root.glob("app-*"):
                candidate = directory.name.removeprefix("app-")
                if directory.is_dir() and (re.fullmatch(VERSION, candidate) is None or
                                           tuple(map(int, candidate.split("."))) > installed_version):
                    raise ReadinessError("install_unverified: installed launcher could select an unverified version")
        except OSError as exc:
            raise ReadinessError("install_unverified: cannot inspect the pinned installation directory") from exc

        pinned = [(self.launcher, "launcher_sha256")]
        if self.registered_root is None:
            pinned.append((self.executable, "executable_sha256"))
        for path, key in pinned:
            try:
                if PureWindowsPath(Path(path).resolve(strict=True)) != path:
                    raise ReadinessError("install_unverified: configured path resolves to a different file")
                with Path(path).open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
            except OSError as exc:
                raise ReadinessError("install_unverified: cannot read the pinned installation files") from exc
            if digest != self.start[key].lower():
                raise ReadinessError("install_unverified: installed file hash changed")

        try:
            return self.select()
        except NoWindow:
            pass
        if self.desktop.app_running(self.executable, self.launcher):
            raise ReadinessError("entry_window_missing: application appeared during startup verification without an exact window")
        try:
            subprocess.Popen([str(self.launcher)], cwd=str(self.executable.parent), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            raise ReadinessError(f"startup_failed: Windows did not start the pinned launcher ({exc})") from exc
        self.app_started = True
        deadline = monotonic() + 12
        while True:
            try:
                return self.select()
            except NoWindow:
                if monotonic() >= deadline:
                    raise ReadinessError("startup_timeout: the launcher did not produce a verified window") from None
                sleep(0.2)

    def prepare_entry(self, window):
        hwnd = window.hwnd
        if win32gui.GetForegroundWindow() == hwnd and self.desktop.entry_exposed(hwnd):
            return
        try:
            win32gui.SetForegroundWindow(hwnd)
        except pywintypes.error:
            pass
        else:
            deadline = monotonic() + 1
            while monotonic() < deadline:
                if win32gui.GetForegroundWindow() == hwnd and self.desktop.entry_exposed(hwnd):
                    return
                sleep(0.1)

        self.verify(window)
        # Presentation only. The Freefall input guard still checks the actual
        # entry control in the fresh private frame after the companion attaches.
        flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE | win32con.SWP_NOOWNERZORDER
        try:
            win32gui.SetWindowPos(hwnd, win32con.HWND_TOP, 0, 0, 0, 0, flags)
            deadline = monotonic() + 1
            while True:
                self.verify(window)
                if self.desktop.entry_exposed(hwnd):
                    return
                if monotonic() >= deadline:
                    break
                sleep(0.1)
            if self.move_entry_to_primary:
                primary = win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY)
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                width, height = right - left, bottom - top
                x0, y0, x1, y1 = win32api.GetMonitorInfo(primary)["Work"]
                if (int(win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)) != int(primary)
                        and width <= x1 - x0 and height <= y1 - y0):
                    self.verify(window)
                    x, y = x0 + (x1 - x0 - width) // 2, y0 + (y1 - y0 - height) // 2
                    win32gui.SetWindowPos(hwnd, win32con.HWND_TOP, x, y, 0, 0, flags & ~win32con.SWP_NOMOVE)
                    deadline = monotonic() + 1
                    while True:
                        self.verify(window)
                        if self.desktop.entry_exposed(hwnd):
                            return
                        if monotonic() >= deadline:
                            break
                        sleep(0.1)
            raise ReadinessError("entry_obscured: Windows did not expose the verified entry window after preparation")
        except pywintypes.error as exc:
            raise ReadinessError("entry_reorder_denied: Windows rejected or could not verify entry reordering") from exc

    def compact_preferred(self, window):
        if self.compact_size is None or window.role != "preferred":
            return
        self.verify(window)
        previous_dpi = thread_dpi_context(PER_MONITOR_AWARE_V2)
        if previous_dpi:
            try:
                # Geometry is optional. Identity and session errors must propagate.
                with suppress(pywintypes.error):
                    self.resize_preferred(window)
            finally:
                thread_dpi_context(previous_dpi)
        self.verify(window)

    def resize_preferred(self, window):
        hwnd = window.hwnd
        if win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE) & win32con.WS_MAXIMIZE:
            return
        dpi = window_dpi(hwnd)
        if not dpi:
            return
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        width, height = right - left, bottom - top
        target_width, target_height = ((value * dpi + 48) // 96 for value in self.compact_size)
        if width <= target_width and height <= target_height:
            return

        tracks, result = MinMaxInfo(), ctypes.c_size_t()
        if not message_timeout(hwnd, win32con.WM_GETMINMAXINFO, 0, ctypes.addressof(tracks),
                               MINMAX_QUERY_FLAGS, 1000, ctypes.byref(result)):
            return
        if min(tracks.min_track.x, tracks.min_track.y) <= 0:
            return
        target_width = min(width, max(target_width, tracks.min_track.x))
        target_height = min(height, max(target_height, tracks.min_track.y))
        if (target_width, target_height) == (width, height):
            return
        self.verify(window)
        flags = win32con.SWP_NOMOVE | win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER | win32con.SWP_NOOWNERZORDER
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOP, 0, 0, target_width, target_height, flags)

    def prepare(self):
        try:
            window = self.select()
        except NoWindow:
            window = self.recover_missing()
        state = self.verify(window, visible=False)
        if state == "visible" and window.role == "preferred":
            self.compact_preferred(window)
            return window, "already_visible"
        if state == "minimized":
            if not show_async(window.hwnd, win32con.SW_RESTORE):
                raise ReadinessError("restore_rejected: Windows did not accept target restore")
            deadline = monotonic() + 2
            while self.verify(window, visible=False) == "minimized":
                if monotonic() >= deadline:
                    raise ReadinessError("restore_timeout: target stayed minimized")
                sleep(0.1)
        self.verify(window)
        if window.role == "preferred":
            self.compact_preferred(window)
            return window, "restored"

        self.prepare_entry(window)
        self.verify(window)
        return window, "entry_ready"
