"""Start the local Persona stack once after Windows sign-in."""

import argparse
import ctypes
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener


ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "persona.local.json"
CONFIG = {}
STATE = ROOT / ".state"
LINK = Path.home() / ".persona" / "bin" / "persona-link.exe"
LINK_SERVICE = LINK.with_name("persona-link-service.exe")
GATEWAY_SCRIPT = ROOT / "Start-LocalAssistant.ps1"
TASK_NAME = "Persona Local Stack"
SERVICES = {"edge", "hub-blue", "manager", "postgres"}
OPENER = build_opener(ProxyHandler({}))


def configured_path(key: str, default: str | None = None) -> Path | None:
    value = CONFIG.get(key) or default
    if not value:
        return None
    path = Path(os.path.expandvars(value)).expanduser()
    return (CONFIG_PATH.parent / path).resolve()


def run(*command: str, timeout: int = 30, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout)
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[-700:]
        raise RuntimeError(f"{' '.join(command[:2])} failed: {detail}")
    return result


def wsl(command: str, timeout: int = 30, check: bool = True) -> subprocess.CompletedProcess[str]:
    return run("wsl.exe", "-d", CONFIG.get("wsl_distro", "PersonaHub"), "-u", "root", "-e", "sh", "-lc", command,
               timeout=timeout, check=check)


def wait_for(label: str, probe, timeout: int = 45) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if probe():
            logging.info("%s ready", label)
            return
        time.sleep(1)
    raise RuntimeError(f"{label} did not become ready within {timeout} seconds")


def hub_services_ready() -> bool:
    hub_dir = shlex.quote(CONFIG.get("wsl_hub_dir", "/opt/persona-hub"))
    result = wsl(f"cd {hub_dir} && docker compose ps --services --status running", check=False)
    return result.returncode == 0 and SERVICES.issubset(set(result.stdout.splitlines()))


def ensure_keepalive() -> None:
    result = wsl("ps -eo args= | grep -Fx 'sleep infinity'", check=False)
    if result.returncode == 0:
        logging.info("WSL keepalive already running")
        return
    subprocess.Popen(
        ["wsl.exe", "-d", CONFIG.get("wsl_distro", "PersonaHub"), "-u", "root", "-e", "sleep", "infinity"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
    )
    wait_for("WSL keepalive", lambda: wsl(
        "ps -eo args= | grep -Fx 'sleep infinity'", check=False).returncode == 0, timeout=12)


def ensure_hub() -> None:
    ensure_keepalive()
    if wsl("systemctl is-active docker", check=False).stdout.strip() != "active":
        logging.info("Starting Docker in PersonaHub")
        wsl("systemctl start docker", timeout=60)
    if not hub_services_ready():
        logging.info("Starting Persona Hub containers")
        hub_dir = shlex.quote(CONFIG.get("wsl_hub_dir", "/opt/persona-hub"))
        wsl(f"cd {hub_dir} && docker compose up -d --wait", timeout=180)
    wait_for("Persona Hub containers", hub_services_ready, timeout=45)


def link_status() -> dict:
    result = run(str(LINK), "status", "--json", check=False)
    if result.returncode != 0:
        return {}
    try:
        return json.loads(result.stdout or "")
    except json.JSONDecodeError:
        return {}


def link_ready() -> bool:
    status = link_status()
    return status.get("link", {}).get("state") == "connected" and status.get("link", {}).get("node") == "online"


def ensure_link() -> None:
    if not LINK.is_file():
        raise RuntimeError(f"Persona Link is missing: {LINK}")
    if link_ready():
        logging.info("Persona Link and Windows node already online")
        return
    status = link_status()
    if not status.get("service", {}).get("installed") or not LINK_SERVICE.is_file():
        logging.info("Installing the official Persona Link logon task")
        run(str(LINK), "install", timeout=90)
    else:
        logging.info("Starting the official Persona Link task")
        run("schtasks.exe", "/Run", "/TN", "Persona Link", check=False)
        if status.get("running"):
            run(str(LINK), "reconnect", check=False)
    wait_for("Persona Link and Windows node", link_ready, timeout=60)


def gateway_ready() -> bool:
    try:
        with OPENER.open("http://127.0.0.1:18766/api/v1/health", timeout=3) as response:
            return response.status == 200 and json.load(response).get("ok") is True
    except (OSError, ValueError):
        return False


def ensure_gateway() -> None:
    if not GATEWAY_SCRIPT.is_file():
        raise RuntimeError(f"Persona gateway starter is missing: {GATEWAY_SCRIPT}")
    if not gateway_ready():
        pwsh = configured_path("pwsh_bin", shutil.which("pwsh") or "%ProgramFiles%/PowerShell/7/pwsh.exe")
        caddy = configured_path("caddy_bin", shutil.which("caddy"))
        if not pwsh or not pwsh.is_file():
            raise RuntimeError("PowerShell 7 is required. Set pwsh_bin in the local configuration.")
        if not caddy or not caddy.is_file():
            raise RuntimeError("Caddy is required. Set caddy_bin in the local configuration.")
        logging.info("Starting the existing Caddy gateway")
        log_path = STATE / "gateway-startup.log"
        with log_path.open("a", encoding="utf-8") as output:
            starter = subprocess.Popen(
                [str(pwsh), "-NoProfile", "-NonInteractive", "-File", str(GATEWAY_SCRIPT),
                 "-CaddyPath", str(caddy), "-StateDir", str(STATE),
                 "-WslDistro", CONFIG.get("wsl_distro", "PersonaHub"),
                 "-HubDir", CONFIG.get("wsl_hub_dir", "/opt/persona-hub")],
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

        def ready() -> bool:
            exit_code = starter.poll()
            if exit_code not in (None, 0):
                raise RuntimeError(f"Caddy gateway starter exited with {exit_code}. See {log_path}")
            return gateway_ready()

        wait_for("Persona browser gateway", ready, timeout=55)
    else:
        logging.info("Persona browser gateway ready")


def ensure_herdr() -> None:
    herdr = configured_path("herdr_bin", shutil.which("herdr"))
    if not herdr:
        logging.warning("herdr is not installed; terminal Agents will be unavailable")
        return
    if not herdr.is_file():
        raise RuntimeError(f"herdr executable was not found: {herdr}")

    def herdr_ready() -> bool:
        result = run(str(herdr), "status", "server", check=False)
        return result.returncode == 0 and "status: running" in result.stdout

    if herdr_ready():
        logging.info("herdr already running")
        return
    logging.info("Starting herdr for terminal Agents")
    with (STATE / "herdr.log").open("a", encoding="utf-8") as output:
        subprocess.Popen(
            [str(herdr), "server"], cwd=herdr.parent,
            stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    wait_for("herdr", herdr_ready, timeout=20)


def agy_proxy_processes() -> list[int]:
    powershell = Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = (
        "Get-CimInstance Win32_Process -Filter \"Name='node.exe'\" | "
        "Where-Object { $_.CommandLine -match '--runtime\\s+agy(?:\\s|$)' "
        "-and $_.CommandLine -match 'companion\\.mjs' } | "
        "Select-Object -ExpandProperty ProcessId"
    )
    result = run(str(powershell), "-NoProfile", "-Command", command)
    return [int(line) for line in result.stdout.splitlines() if line.strip().isdigit()]


def agy_runtime_state() -> dict:
    directory = Path.home() / ".persona/run/runner-handover/companions"
    for path in sorted(directory.glob("agyc-*.json"), key=lambda item: item.stat().st_mtime,
                       reverse=True):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))["state"]
        except (OSError, ValueError, KeyError):
            continue
        if state.get("instance", "").startswith("builtin-agy-") and state.get("socket"):
            package_hash = state.get("package_hash", "")
            if not re.fullmatch(r"[0-9a-f]{64}", package_hash):
                continue
            package = (Path.home() / ".persona/runtime-packages/persona-antigravity-runtime-builtin"
                       / package_hash / "antigravity/companion.mjs")
            if package.is_file():
                return {"socket": state["socket"], "package": package}
    raise RuntimeError("Persona's built-in Antigravity companion is not ready")


def ensure_agy_proxy(proxy_url: str) -> None:
    parsed = urlsplit(proxy_url)
    if (parsed.scheme != "http" or not parsed.hostname or not parsed.port
            or parsed.username or parsed.password or parsed.path not in ("", "/")
            or parsed.query or parsed.fragment):
        raise RuntimeError("Antigravity proxy must be an HTTP host:port URL without credentials")
    agy = configured_path("agy_bin", shutil.which("agy"))
    node = configured_path("node_bin", shutil.which("node"))
    if not agy or not agy.is_file() or not node or not node.is_file():
        raise RuntimeError("Antigravity CLI or Node.js is missing")
    marker = STATE / "agy-managed.json"
    fingerprint = hashlib.sha256(proxy_url.encode("utf-8")).hexdigest()
    active = agy_proxy_processes()
    if active:
        try:
            saved = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        if len(active) == 1 and saved == {"pid": active[0], "proxy_hash": fingerprint}:
            logging.info("Proxied Antigravity companion already running")
            return
        raise RuntimeError("An external Antigravity companion is already running with unknown settings")

    state = None
    for _ in range(45):
        try:
            state = agy_runtime_state()
            break
        except RuntimeError:
            time.sleep(1)
    if state is None:
        raise RuntimeError("Persona's built-in Antigravity companion did not appear")
    environment = os.environ.copy()
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        environment[name] = proxy_url
    for name in ("NO_PROXY", "no_proxy"):
        environment[name] = "localhost,127.0.0.1,::1"
    environment.pop("ALL_PROXY", None)
    environment.pop("all_proxy", None)
    logging.info("Starting proxied Antigravity companion")
    log_path = STATE / "agy-managed.log"
    start_at = log_path.stat().st_size if log_path.exists() else 0
    with log_path.open("a", encoding="utf-8") as output:
        process = subprocess.Popen(
            [str(node), str(state["package"]), "--runtime", "agy",
             "--agy-bin", str(agy), "--personad-bin", str(LINK.with_name("personad.exe")),
             "--socket", state["socket"], "--no-update"],
            env=environment, cwd=ROOT, stdin=subprocess.DEVNULL,
            stdout=output, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    marker.write_text(json.dumps({"pid": process.pid, "proxy_hash": fingerprint}), encoding="utf-8")
    def connected() -> bool:
        if process.poll() is not None:
            raise RuntimeError("Antigravity companion exited before connecting to Persona")
        with log_path.open("rb") as log_file:
            log_file.seek(start_at)
            return b"connected to the node" in log_file.read()

    wait_for("Proxied Antigravity companion", connected, timeout=20)


def install_autostart() -> None:
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        raise RuntimeError(f"pythonw.exe is missing: {pythonw}")
    powershell = Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    task = run(str(powershell), "-NoProfile", "-Command",
               f"Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction SilentlyContinue",
               check=False)
    if task.returncode == 0 and task.stdout.strip():
        raise RuntimeError(f"Task {TASK_NAME} already exists; refusing to replace it")
    user = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    arguments = [str(Path(__file__).resolve()), "--resident"]
    if CONFIG_PATH.is_file():
        arguments += ["--config", str(CONFIG_PATH)]
    exe, arguments_text, directory, principal = (
        value.replace("'", "''") for value in (str(pythonw), subprocess.list2cmdline(arguments), str(ROOT), user)
    )
    script = (
        f"$action = New-ScheduledTaskAction -Execute '{exe}' "
        f"-Argument '{arguments_text}' -WorkingDirectory '{directory}'; "
        f"$trigger = New-ScheduledTaskTrigger -AtLogOn -User '{principal}'; "
        f"$principal = New-ScheduledTaskPrincipal -UserId '{principal}' "
        "-LogonType Interactive -RunLevel Limited; "
        "$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable "
        "-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) "
        "-RestartCount 3 -RestartInterval ([TimeSpan]::FromMinutes(1)); "
        f"Register-ScheduledTask -TaskName '{TASK_NAME}' -Action $action "
        "-Trigger $trigger -Principal $principal -Settings $settings | Out-Null"
    )
    run(str(powershell), "-NoProfile", "-Command", script, timeout=30)
    logging.info("Installed %s to run after Windows sign-in", TASK_NAME)


def main() -> int:
    global CONFIG_PATH, CONFIG, STATE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=os.environ.get("PERSONA_CONFIG") or None,
                        help="path to the local configuration JSON, also set by PERSONA_CONFIG")
    parser.add_argument("--install-autostart", action="store_true",
                        help="register a per-user task for every Windows sign-in")
    parser.add_argument("--agy-proxy", metavar="HTTP_URL",
                        help="use this HTTP proxy only for a separate Antigravity companion")
    parser.add_argument("--resident", action="store_true",
                        help="stay running to keep child processes alive after startup")
    args = parser.parse_args()
    try:
        if args.config:
            CONFIG_PATH = args.config.expanduser().resolve(strict=True)
        if CONFIG_PATH.is_file():
            CONFIG = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if not isinstance(CONFIG, dict) or any(not isinstance(value, str) for value in CONFIG.values()):
                raise ValueError("Expected a JSON object with string values")
        STATE = configured_path("state_dir", str(ROOT / ".state"))
        STATE.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError) as error:
        print(f"Persona configuration failed: {error}", file=sys.stderr)
        return 1
    args.agy_proxy = args.agy_proxy or CONFIG.get("agy_proxy")
    args.resident = args.resident or bool(args.agy_proxy)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(STATE / "startup.log", encoding="utf-8"),
                  logging.StreamHandler()],
    )
    try:
        if args.install_autostart:
            install_autostart()
            return 0
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel.CreateMutexW.restype = ctypes.c_void_p
        if args.resident:
            resident_lock = kernel.CreateMutexW(None, False, "Local\\PersonaLocalStack")
            if not resident_lock:
                raise RuntimeError("Cannot create the Persona resident lock")
            if ctypes.get_last_error() == 183:
                marker = STATE / "agy-managed.json"
                try:
                    saved = json.loads(marker.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    saved = {}
                requested_hash = (hashlib.sha256(args.agy_proxy.encode("utf-8")).hexdigest()
                                  if args.agy_proxy else None)
                if requested_hash and saved.get("proxy_hash") == requested_hash:
                    logging.info("Persona is already running with the requested Antigravity proxy")
                    return 0
                if args.agy_proxy:
                    raise RuntimeError("Persona is already running; stop it before changing proxy settings")
                args.resident = False

        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.ReleaseMutex.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        startup_lock = kernel.CreateMutexW(None, False, "Local\\PersonaLocalStartup")
        if not startup_lock:
            raise RuntimeError("Cannot create the Persona startup lock")
        try:
            if kernel.WaitForSingleObject(startup_lock, 360_000) not in (0, 0x80):
                raise RuntimeError("Another Persona startup did not finish within six minutes")
            try:
                ensure_hub()
                ensure_link()
                ensure_gateway()
                ensure_herdr()
            finally:
                kernel.ReleaseMutex(startup_lock)
        finally:
            kernel.CloseHandle(startup_lock)
        if args.agy_proxy:
            ensure_agy_proxy(args.agy_proxy)
        logging.info("Persona ready: http://127.0.0.1:18766/")
        if args.resident:
            logging.info("Resident mode active")
            while True:
                time.sleep(300)
        return 0
    except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as error:
        logging.error("Persona startup failed: %s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
