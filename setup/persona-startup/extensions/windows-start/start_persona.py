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
import webbrowser
try:
    import tomllib
except ImportError:  # Python 3.10: keep startup working without a new dependency.
    tomllib = None
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener


ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "persona.local.json"
CONFIG = {}
STATE = ROOT / ".state"
GATEWAY_SCRIPT = ROOT / "Start-LocalAssistant.ps1"
TASK_NAME = "Persona Local Stack"
OPENER = build_opener(ProxyHandler({}))
AGY_SELECTION = "agy-selected.json"


def configured_port(key: str, default: int) -> int:
    value = CONFIG.get(key) or default
    try:
        port = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{key} must be a port number") from error
    if not 1 <= port <= 65535:
        raise ValueError(f"{key} must be between 1 and 65535")
    return port


def gateway_address() -> str:
    return f"http://127.0.0.1:{configured_port('gateway_port', 18766)}/"


def configured_path(key: str, default: str | None = None) -> Path | None:
    value = CONFIG.get(key) or default
    if not value:
        return None
    path = Path(os.path.expandvars(value)).expanduser()
    return (CONFIG_PATH.parent / path).resolve()


def windows_program(name: str) -> Path:
    """Use the same optional binary directory as the update script."""
    default = Path.home() / ".persona" / "bin"
    return (configured_path("windows_bin_dir", str(default)) or default) / name


def run(*command: str, timeout: int = 30, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout,
                            creationflags=subprocess.CREATE_NO_WINDOW)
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
    configured = CONFIG.get("required_services", "")
    required = {name.strip() for name in configured.split(",") if name.strip()}
    if not required:
        composition = wsl(f"cd {hub_dir} && docker compose config --services", check=False)
        if composition.returncode != 0:
            return False
        required = {name.strip() for name in composition.stdout.splitlines() if name.strip()}
    if not required:
        return False
    result = wsl(f"cd {hub_dir} && docker compose ps --services --status running", check=False)
    return result.returncode == 0 and required.issubset(set(result.stdout.splitlines()))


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
    result = run(str(windows_program("persona-link.exe")), "status", "--json", check=False)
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
    link = windows_program("persona-link.exe")
    link_service = windows_program("persona-link-service.exe")
    if not link.is_file():
        raise RuntimeError(f"Persona Link is missing: {link}")
    if link_ready():
        logging.info("Persona Link and Windows node already online")
        return
    status = link_status()
    running = status.get("running")
    installed = status.get("service", {}).get("installed")
    if not running and (not installed or not link_service.is_file()):
        logging.info("Installing the official Persona Link logon task")
        run(str(link), "install", timeout=90)
    else:
        logging.info("Starting the official Persona Link task")
        run("schtasks.exe", "/Run", "/TN", "Persona Link", check=False)
        if running:
            run(str(link), "reconnect", check=False)
    wait_for("Persona Link and Windows node", link_ready, timeout=60)


def gateway_ready() -> bool:
    try:
        with OPENER.open(gateway_address() + "api/v1/health", timeout=3) as response:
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
                 "-HubDir", CONFIG.get("wsl_hub_dir", "/opt/persona-hub"),
                 "-GatewayPort", str(configured_port("gateway_port", 18766)),
                 "-HubTlsPort", str(configured_port("hub_tls_port", 18662))],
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
        check_herdr_codex()
        return
    logging.info("Starting herdr for terminal Agents")
    with (STATE / "herdr.log").open("a", encoding="utf-8") as output:
        subprocess.Popen(
            [str(herdr), "server"], cwd=herdr.parent,
            stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    wait_for("herdr", herdr_ready, timeout=20)
    check_herdr_codex()


def check_herdr_codex() -> None:
    """Check the terminal shell and its Codex discovery without starting an agent."""
    config = Path(os.environ.get("APPDATA", "")) / "herdr" / "config.toml"
    shell = None
    if config.is_file():
        if tomllib is None:
            logging.warning("Python 3.10 无法解析 herdr TOML；请使用 Python 3.11+ 检查终端配置。")
            return
        try:
            with config.open("rb") as source:
                data = tomllib.load(source)
            value = data.get("terminal", {}).get("default_shell")
            if isinstance(value, str) and value.strip():
                shell = Path(os.path.expandvars(value)).expanduser()
        except (OSError, tomllib.TOMLDecodeError, AttributeError) as error:
            logging.warning("无法读取 herdr 终端配置 %s：%s", config, error)
            return
    if shell and not shell.is_file():
        logging.warning("herdr 配置的终端不存在：%s；运行中的服务不代表能创建终端。", shell)
        return
    if shell and shell.name.lower() not in ("pwsh.exe", "powershell.exe"):
        logging.info("herdr 使用非 PowerShell 终端，跳过 Codex 自动发现检查：%s", shell)
        return
    shell = shell or configured_path("pwsh_bin", shutil.which("pwsh"))
    if not shell or not shell.is_file():
        logging.warning("未找到 PowerShell，无法检查 Persona 的 Codex 启动器。")
        return
    try:
        probe = run(str(shell), "-NoLogo", "-NonInteractive", "-Command",
                    "$c = Get-Command codex -CommandType Application -ErrorAction SilentlyContinue "
                    "| Select-Object -First 1; if ($c) { "
                    "$p = Get-AppxPackage -Name OpenAI.Codex -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty InstallLocation; "
                    "[Console]::WriteLine((@{cli=$c.Source; packages=@($p)} | ConvertTo-Json -Compress)); "
                    "exit 0 } else { exit 3 }", timeout=20, check=False)
        if probe.returncode == 0:
            logging.info("终端 PowerShell 能发现 Codex；仍需在 Persona 中实际对话验收。")
            try:
                discovery = json.loads(probe.stdout.strip().splitlines()[-1])
                cli = Path(discovery["cli"]).resolve()
                bundled = any(cli.is_relative_to(Path(root).resolve()) for root in discovery["packages"] if root)
            except (ValueError, KeyError, TypeError, IndexError, OSError):
                logging.warning("无法确认 Codex CLI 的安装来源，请在 Persona 中实际对话验收。")
                return
            if bundled:
                logging.warning("当前发现的是 Codex 桌面版内置 CLI；部分版本缺少完整本地后台程序，"
                                "会在 Persona 启动时退出。可改用完整的独立 Codex CLI 后实测。")
        elif probe.returncode == 3:
            logging.warning("终端 PowerShell 未发现 Codex；检查节点使用的 PATH 和 PowerShell profile。")
        else:
            logging.warning("终端 PowerShell 的 Codex 检查异常退出（%s）；请检查 PowerShell profile。",
                            probe.returncode)
    except (OSError, subprocess.TimeoutExpired) as error:
        logging.warning("检查终端 Codex 时失败：%s", error)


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


def ensure_builtin_agy_blocked() -> None:
    guard = Path.home() / ".persona" / "agy-proxy"
    if guard.exists():
        logging.info("Native Antigravity proxy guard already exists")
        return
    guard.parent.mkdir(parents=True, exist_ok=True)
    try:
        with guard.open("x", encoding="utf-8") as output:
            output.write("http://127.0.0.1:9\n")
    except FileExistsError:
        pass
    logging.warning("Native Antigravity guard installed; Windows native runtime must reject this setting")


def verify_builtin_agy_guard() -> None:
    node = configured_path("node_bin", shutil.which("node"))
    if not node or not node.is_file():
        raise RuntimeError("Node.js is missing; cannot verify native Antigravity guard")
    try:
        package = agy_runtime_state()["package"]
    except RuntimeError:
        powershell = Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        command = ("Get-CimInstance Win32_Process -Filter \"Name='node.exe'\" | "
                   "Where-Object { $_.CommandLine -match 'companion\\.mjs.*--runtime\\s+agy(?:\\s|$)' } | "
                   "Select-Object -ExpandProperty CommandLine")
        processes = run(str(powershell), "-NoProfile", "-Command", command).stdout
        root = Path.home() / ".persona/runtime-packages/persona-antigravity-runtime-builtin"
        matches = [path for path in root.glob("*/antigravity/companion.mjs")
                   if str(path).lower() in processes.lower()]
        if len(matches) != 1:
            raise RuntimeError("Cannot identify the active Antigravity runtime for guard verification")
        package = matches[0]
    module = package.parent / "lib" / "required-proxy.js"
    guard = Path.home() / ".persona" / "agy-proxy"
    check = (
        "import {pathToFileURL} from 'node:url'; "
        "const m=await import(pathToFileURL(process.argv[1]).href); "
        "try {const p=m.supervisedNativeProxy(process.argv[2], 'win32'); "
        "if (!p) process.exit(2); await p.check(); process.exit(3)} "
        "catch(e) {if (!e.message) process.exit(4)}"
    )
    result = run(str(node), "--input-type=module", "-e", check, str(module), str(guard),
                 timeout=10, check=False)
    if result.returncode:
        raise RuntimeError("Native Antigravity guard could not be verified; check Persona runtime version")
    logging.info("Native Antigravity runtime rejects requests without the managed companion")


def agy_profile(value: str) -> str:
    name = value.lower()
    if (not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", name)
            or re.fullmatch(r"con|aux|prn|nul|com[1-9]|lpt[1-9]", name)):
        raise ValueError("Use an Antigravity profile name with 1–32 letters, digits, underscores or hyphens")
    return name


def agy_environment(proxy_url: str | None, profile: str) -> dict[str, str]:
    environment = os.environ.copy()
    if proxy_url:
        parsed = urlsplit(proxy_url)
        if (parsed.scheme != "http" or not parsed.hostname or not parsed.port
                or parsed.username or parsed.password or parsed.path not in ("", "/")
                or parsed.query or parsed.fragment):
            raise ValueError("Antigravity proxy must be an HTTP host:port URL without credentials")
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            environment[name] = proxy_url
        for name in ("NO_PROXY", "no_proxy"):
            environment[name] = "localhost,127.0.0.1,::1"
        environment.pop("ALL_PROXY", None)
        environment.pop("all_proxy", None)
    environment.pop("ANTIGRAVITY_CLI_CONFIG_DIR", None)
    environment.pop("AGY_CLI_FORCE_FILE_TOKEN_STORAGE", None)
    if profile != "shared":
        profiles = configured_path(
            "agy_profiles_dir", str(Path(os.environ["LOCALAPPDATA"]) / "PersonaExtensions/agy-accounts")
        )
        profile_dir = profiles / profile
        profile_dir.mkdir(parents=True, exist_ok=True)
        environment["ANTIGRAVITY_CLI_CONFIG_DIR"] = str(profile_dir)
        environment["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] = "1"
    temp = STATE / "agy-tmp"
    temp.mkdir(parents=True, exist_ok=True)
    environment["TEMP"] = str(temp)
    environment["TMP"] = str(temp)
    return environment


def agy_account_command(action: str, proxy_url: str | None, profile: str) -> int:
    agy = configured_path("agy_bin", shutil.which("agy"))
    if not agy or not agy.is_file():
        raise RuntimeError("Antigravity CLI is missing. Set agy_bin in the local configuration.")
    args = ["login"] if action == "login" else ["login", "--status"]
    return subprocess.run([str(agy), *args], env=agy_environment(proxy_url, profile)).returncode


def add_agy_to_user_path() -> bool:
    """Add the configured CLI directory to the Windows user PATH without replacing entries."""
    import winreg
    agy = configured_path("agy_bin", shutil.which("agy"))
    if not agy or not agy.is_file() or agy.name.lower() != "agy.exe":
        raise RuntimeError("找不到 agy.exe；请先在配置文件中设置有效的 agy_bin。")
    target = str(agy.parent)
    def normalized(value: str) -> str:
        return os.path.normcase(os.path.normpath(os.path.expandvars(value.strip().strip('"'))))
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
        try:
            current, value_type = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current, value_type = "", winreg.REG_EXPAND_SZ
        if not isinstance(current, str) or value_type not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
            raise RuntimeError("用户 PATH 不是字符串；未修改，请检查 Windows 环境变量。")
        if any(normalized(item) == normalized(target) for item in current.split(";") if item.strip()):
            logging.info("agy 目录已存在于用户 PATH：%s", target)
            return False
        updated = current.rstrip(";") + (";" if current.rstrip(";") else "") + target
        winreg.SetValueEx(key, "Path", 0, value_type, updated)
    logging.info("已将 %s 加入用户 PATH；已运行的 Persona Link/节点不会自动继承，需空闲时重启并验证。", target)
    return True


def stop_managed_companion(pid: int) -> None:
    powershell = Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = (
        "$ErrorActionPreference='Stop'; "
        f"$target=Get-CimInstance Win32_Process -Filter 'ProcessId={pid}'; "
        "if (!$target) { exit 0 }; "
        "if ($target.Name -ne 'node.exe' -or $target.CommandLine -notmatch 'companion\\.mjs.*--runtime\\s+agy(?:\\s|$)') "
        "{ throw 'Process no longer matches the Antigravity companion' }; "
        f"if (Get-CimInstance Win32_Process -Filter 'ParentProcessId={pid} AND Name=\"agy.exe\"') "
        "{ throw 'Antigravity still has an active worker. Close the session or wait for it to go idle.' }; "
        f"Stop-Process -Id {pid} -ErrorAction Stop"
    )
    run(str(powershell), "-NoProfile", "-Command", command)
    wait_for("Previous Antigravity companion stopped", lambda: pid not in agy_proxy_processes(), timeout=12)


def ensure_agy_proxy(proxy_url: str | None, profile: str = "shared", switch: bool = False) -> None:
    agy = configured_path("agy_bin", shutil.which("agy"))
    node = configured_path("node_bin", shutil.which("node"))
    if not agy or not agy.is_file() or not node or not node.is_file():
        raise RuntimeError("Antigravity CLI or Node.js is missing")
    marker = STATE / "agy-managed.json"
    fingerprint = hashlib.sha256((proxy_url or "").encode("utf-8")).hexdigest()
    environment = agy_environment(proxy_url, profile)
    if profile != "shared":
        status = subprocess.run([str(agy), "login", "--status"], env=environment,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if status.returncode != 0:
            raise RuntimeError(f"Antigravity profile {profile!r} is signed out. Run --agy-action login first.")
    active = agy_proxy_processes()
    if active:
        try:
            saved = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        if (len(active) == 1 and saved.get("pid") == active[0]
                and saved.get("proxy_hash") == fingerprint and saved.get("profile", "shared") == profile
                and not switch):
            logging.info("Proxied Antigravity companion already running")
            return
        if not switch or len(active) != 1 or saved.get("pid") != active[0]:
            raise RuntimeError("An external Antigravity companion is running. Confirm that this launcher owns it.")
        stop_managed_companion(active[0])

    state = None
    for _ in range(45):
        try:
            state = agy_runtime_state()
            break
        except RuntimeError:
            time.sleep(1)
    if state is None:
        raise RuntimeError(
            "未发现 Persona 内置 Antigravity companion。启动器找到的 agy_bin "
            f"为 {agy}，但 Persona 节点有独立的 PATH；请检查节点是否能发现该程序、"
            "Node.js 和节点日志。可运行 --add-agy-to-user-path 加入用户 PATH，"
            "再在节点空闲时重启 Persona Link 并确认节点实际发现；不要据此认定代理已生效。"
        )
    logging.info("Starting Antigravity companion for profile %s", profile)
    log_path = STATE / "agy-managed.log"
    start_at = log_path.stat().st_size if log_path.exists() else 0
    with log_path.open("a", encoding="utf-8") as output:
        process = subprocess.Popen(
            [str(node), str(state["package"]), "--runtime", "agy",
             "--agy-bin", str(agy), "--personad-bin", str(windows_program("personad.exe")),
             "--socket", state["socket"], "--no-update"],
            env=environment, cwd=ROOT, stdin=subprocess.DEVNULL,
            stdout=output, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    def connected() -> bool:
        if process.poll() is not None:
            raise RuntimeError("Antigravity companion exited before connecting to Persona")
        with log_path.open("rb") as log_file:
            log_file.seek(start_at)
            return b"connected to the node" in log_file.read()

    try:
        wait_for("Antigravity companion", connected, timeout=60)
    except (OSError, RuntimeError):
        if process.poll() is None:
            process.terminate()
        raise
    marker.write_text(json.dumps({"pid": process.pid, "proxy_hash": fingerprint, "profile": profile}), encoding="utf-8")


def start_agy_with_retry(proxy_url: str | None, profile: str, switch: bool = False) -> None:
    attempts = 3 if proxy_url and not switch else 1
    for attempt in range(attempts):
        try:
            ensure_agy_proxy(proxy_url, profile, switch=switch)
            return
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            if attempt + 1 == attempts:
                raise
            logging.warning("Antigravity startup failed (%s); retrying in 10 seconds", error)
            time.sleep(10)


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
    parser.add_argument("--open-browser", action="store_true", help="启动完成后打开配置的本机浏览器地址")
    parser.add_argument("--add-agy-to-user-path", action="store_true",
                        help="将配置的 agy.exe 目录添加到 Windows 用户 PATH，不重启运行中的节点")
    parser.add_argument("--agy-proxy", metavar="HTTP_URL",
                        help="use this HTTP proxy only for a separate Antigravity companion")
    parser.add_argument("--agy-action", choices=("status", "login", "switch"),
                        help="check, sign in to, or activate an Antigravity account")
    parser.add_argument("--agy-profile", type=agy_profile,
                        help="local Antigravity profile name, or 'shared' for the Windows sign-in")
    lifetime = parser.add_mutually_exclusive_group()
    lifetime.add_argument("--resident", action="store_true",
                          help="stay running to keep child processes alive after startup")
    lifetime.add_argument("--once", action="store_true", help="exit after checking and starting the services")
    args = parser.parse_args()
    if args.agy_action in ("login", "switch") and not args.agy_profile:
        parser.error("--agy-action login or switch requires --agy-profile")
    if args.agy_action and args.resident:
        parser.error("--agy-action runs once and cannot be combined with --resident")
    try:
        if args.config:
            CONFIG_PATH = args.config.expanduser().resolve(strict=True)
        if CONFIG_PATH.is_file():
            CONFIG = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if not isinstance(CONFIG, dict) or any(not isinstance(value, str) for value in CONFIG.values()):
                raise ValueError("Expected a JSON object with string values")
        configured_port("gateway_port", 18766)
        configured_port("hub_tls_port", 18662)
        STATE = configured_path("state_dir", str(ROOT / ".state"))
        STATE.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError) as error:
        print(f"Persona configuration failed: {error}", file=sys.stderr)
        return 1
    args.agy_proxy = args.agy_proxy or CONFIG.get("agy_proxy")
    selection = STATE / AGY_SELECTION
    args.resident = not args.once and (args.resident or (bool(args.agy_proxy) and not args.agy_action))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(STATE / "startup.log", encoding="utf-8"),
                  logging.StreamHandler()],
    )
    try:
        if args.add_agy_to_user_path:
            add_agy_to_user_path()
            return 0
        saved_profile = agy_profile(selection.read_text(encoding="utf-8").strip()) if selection.is_file() else None
        selected_profile = args.agy_profile or saved_profile or "shared"
        if args.agy_action in ("status", "login"):
            return agy_account_command(args.agy_action, args.agy_proxy, selected_profile)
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
                if (requested_hash and saved.get("proxy_hash") == requested_hash
                        and saved.get("profile", "shared") == selected_profile
                        and saved.get("pid") in agy_proxy_processes()):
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
                saved_profile = agy_profile(selection.read_text(encoding="utf-8").strip()) if selection.is_file() else None
                selected_profile = args.agy_profile or saved_profile or "shared"
                if args.agy_proxy:
                    ensure_builtin_agy_blocked()
                ensure_hub()
                ensure_link()
                if args.agy_proxy:
                    verify_builtin_agy_guard()
                ensure_gateway()
                ensure_herdr()
                if args.agy_proxy or args.agy_profile or saved_profile or args.agy_action == "switch":
                    start_agy_with_retry(args.agy_proxy, selected_profile, switch=args.agy_action == "switch")
                    if args.agy_action == "switch":
                        temporary_selection = selection.with_suffix(".tmp")
                        temporary_selection.write_text(selected_profile, encoding="utf-8")
                        temporary_selection.replace(selection)
            finally:
                kernel.ReleaseMutex(startup_lock)
        finally:
            kernel.CloseHandle(startup_lock)
        logging.info("Persona ready: %s", gateway_address())
        if args.open_browser:
            webbrowser.open(gateway_address())
        if args.resident:
            logging.info("Resident mode active")
            while True:
                time.sleep(15)
                if args.agy_proxy:
                    try:
                        ensure_builtin_agy_blocked()
                        selected_profile = agy_profile(selection.read_text(encoding="utf-8").strip()) if selection.is_file() else "shared"
                        ensure_agy_proxy(args.agy_proxy, selected_profile)
                    except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as error:
                        logging.error("Antigravity monitoring failed; will retry: %s", error)
        return 0
    except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as error:
        logging.error("Persona startup failed: %s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
