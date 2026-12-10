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
STATE = ROOT / ".state"
CONFIG_PATH = ROOT / "persona.local.json"
CONFIG = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.is_file() else {}
LINK = Path.home() / ".persona" / "bin" / "persona-link.exe"
LINK_SERVICE = LINK.with_name("persona-link-service.exe")
HERDR = Path(CONFIG.get("herdr_bin", ""))
AGY = Path(CONFIG.get("agy_bin", ""))
NODE = Path(CONFIG.get("node_bin", str(Path.home() / "AppData/Local/Programs/nodejs/node.exe")))
WSL_DISTRO = CONFIG.get("wsl_distro", "PersonaHub")
HUB_DIR = CONFIG.get("wsl_hub_dir", "/opt/persona-hub")
GATEWAY_SCRIPT = ROOT / "Start-LocalAssistant.ps1"
TASK_NAME = "Persona Local Stack"
SERVICES = {"edge", "hub-blue", "manager", "postgres"}
OPENER = build_opener(ProxyHandler({}))


def run(*command: str, timeout: int = 30, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout)
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[-700:]
        raise RuntimeError(f"{' '.join(command[:2])} failed: {detail}")
    return result


def wsl(command: str, timeout: int = 30, check: bool = True) -> subprocess.CompletedProcess[str]:
    return run("wsl.exe", "-d", WSL_DISTRO, "-u", "root", "-e", "sh", "-lc", command,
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
    result = wsl(f"cd {shlex.quote(HUB_DIR)} && docker compose ps --services --status running", check=False)
    return result.returncode == 0 and SERVICES.issubset(set(result.stdout.splitlines()))


def ensure_keepalive() -> None:
    result = wsl("ps -eo args= | grep -Fx 'sleep infinity'", check=False)
    if result.returncode == 0:
        logging.info("WSL keepalive already running")
        return
    subprocess.Popen(
        ["wsl.exe", "-d", WSL_DISTRO, "-u", "root", "-e", "sleep", "infinity"],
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
        wsl(f"cd {shlex.quote(HUB_DIR)} && docker compose up -d --wait", timeout=180)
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
        pwsh = shutil.which("pwsh") or str(Path("C:/Program Files/PowerShell/7/pwsh.exe"))
        if not Path(pwsh).is_file():
            raise RuntimeError("PowerShell 7 (pwsh.exe) is required for the Caddy gateway")
        logging.info("Starting the existing Caddy gateway")
        caddy = CONFIG.get("caddy_bin", "")
        if not caddy or not Path(caddy).is_file():
            raise RuntimeError("Set caddy_bin in persona.local.json")
        run(pwsh, "-NoProfile", "-File", str(GATEWAY_SCRIPT),
            "-CaddyPath", caddy, "-WslDistro", WSL_DISTRO,
            "-HubDir", HUB_DIR, timeout=45)
    wait_for("Persona browser gateway", gateway_ready, timeout=15)


def herdr_ready() -> bool:
    if not CONFIG.get("herdr_bin") or not HERDR.is_file():
        return False
    result = run(str(HERDR), "status", "server", check=False)
    return result.returncode == 0 and "status: running" in result.stdout


def ensure_herdr() -> None:
    if not CONFIG.get("herdr_bin") or not HERDR.is_file():
        logging.warning("herdr is not installed; terminal Agents will be unavailable")
        return
    if herdr_ready():
        logging.info("herdr already running")
        return
    logging.info("Starting herdr for terminal Agents")
    with (STATE / "herdr.log").open("a", encoding="utf-8") as output:
        subprocess.Popen(
            [str(HERDR), "server"], cwd=HERDR.parent,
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
    if not CONFIG.get("agy_bin") or not AGY.is_file() or not NODE.is_file():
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
            [str(NODE), str(state["package"]), "--runtime", "agy",
             "--agy-bin", str(AGY), "--personad-bin", str(LINK.with_name("personad.exe")),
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
    script = (
        f"$action = New-ScheduledTaskAction -Execute '{pythonw}' "
        f"-Argument '\"{Path(__file__).resolve()}\"' -WorkingDirectory '{ROOT}'; "
        f"$trigger = New-ScheduledTaskTrigger -AtLogOn -User '{user}'; "
        f"$principal = New-ScheduledTaskPrincipal -UserId '{user}' "
        "-LogonType Interactive -RunLevel Limited; "
        f"Register-ScheduledTask -TaskName '{TASK_NAME}' -Action $action "
        "-Trigger $trigger -Principal $principal | Out-Null"
    )
    run(str(powershell), "-NoProfile", "-Command", script, timeout=30)
    logging.info("Installed %s to run after Windows sign-in", TASK_NAME)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-autostart", action="store_true",
                        help="register a per-user task for every Windows sign-in")
    parser.add_argument("--agy-proxy", metavar="HTTP_URL",
                        help="use this HTTP proxy only for a separate Antigravity companion")
    parser.add_argument("--resident", action="store_true",
                        help="stay running to keep child processes alive after startup")
    args = parser.parse_args()
    args.agy_proxy = args.agy_proxy or CONFIG.get("agy_proxy")
    args.resident = args.resident or bool(args.agy_proxy)
    STATE.mkdir(exist_ok=True)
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
        if args.resident:
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
            kernel.CreateMutexW.restype = ctypes.c_void_p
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
                raise RuntimeError("Persona is already running; stop it before changing proxy settings")
        ensure_hub()
        ensure_link()
        ensure_gateway()
        ensure_herdr()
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
