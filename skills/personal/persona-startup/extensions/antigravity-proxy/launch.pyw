from __future__ import annotations

import argparse
import ctypes
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import urlsplit


DEFAULT_CONFIG = Path(__file__).with_name("config.local.json")


def main() -> int:
    parser = argparse.ArgumentParser(description="Start Antigravity Desktop with an HTTP proxy.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--check", action="store_true", help="Check configuration and proxy without starting the app.")
    args = parser.parse_args()

    config = json.loads(args.config.read_text(encoding="utf-8-sig"))
    app = Path(config.get("app_path", ""))
    proxy = config.get("proxy", "")
    parsed = urlsplit(proxy)
    if (parsed.scheme != "http" or not parsed.hostname or not parsed.port
            or parsed.username or parsed.password or parsed.path not in ("", "/")
            or parsed.query or parsed.fragment):
        raise ValueError("Proxy must be an HTTP host:port URL without credentials.")
    if not app.is_file():
        raise FileNotFoundError("Antigravity executable was not found. Check app_path in the local configuration.")

    pwsh = shutil.which("pwsh") or shutil.which("powershell")
    if not pwsh:
        raise RuntimeError("Cannot check Antigravity processes: PowerShell was not found.")
    query = (
        "$ErrorActionPreference = 'Stop'; "
        "$apps = Get-CimInstance Win32_Process -Filter \"Name='Antigravity.exe'\"; "
        "$apps = @($apps | Where-Object { $_.CommandLine -notlike '*sidecar_sdk*register_loader.js*' }); "
        "if ($apps.Count -gt 0) { exit 1 }"
    )
    running = subprocess.run(
        [pwsh, "-NoProfile", "-Command", query], capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10,
    )
    if running.returncode not in (0, 1) or (running.returncode == 1 and running.stderr):
        raise RuntimeError("Cannot check Antigravity processes.")

    connection = http.client.HTTPSConnection(parsed.hostname, parsed.port, timeout=10)
    try:
        connection.set_tunnel("www.google.com", 443)
        connection.request("GET", "/generate_204")
        response = connection.getresponse()
        if response.status != 204:
            raise RuntimeError(f"Proxy check returned HTTP {response.status}.")
    finally:
        connection.close()

    if args.check:
        print("Proxy check succeeded. Antigravity is " + ("running." if running.returncode else "not running."))
        return 0
    if running.returncode:
        raise RuntimeError("Antigravity is already running. Close all Antigravity windows and try again.")

    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PERSONA_")}
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "GRPC_PROXY",
                 "http_proxy", "https_proxy", "all_proxy", "grpc_proxy"):
        env[name] = proxy
    env["NO_PROXY"] = env["no_proxy"] = "localhost,127.0.0.1,::1"
    subprocess.Popen([str(app), f"--proxy-server={proxy}", "--disable-quic"], cwd=str(app.parent), env=env)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, http.client.HTTPException) as error:
        if Path(sys.executable).name.lower() == "pythonw.exe":
            ctypes.windll.user32.MessageBoxW(None, f"Could not start with proxy.\n\n{error}", "Antigravity Proxy", 0x10)
        else:
            print(f"Could not start with proxy: {error}", file=sys.stderr)
        raise SystemExit(1)
