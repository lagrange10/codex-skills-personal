from __future__ import annotations

import argparse
import ctypes
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import struct
import sys
from urllib.parse import urlsplit


DEFAULT_CONFIG = Path(__file__).with_name("config.local.json")


def install_pending_update(app: Path, pwsh: str, env: dict[str, str]) -> None:
    pending = Path(os.environ["LOCALAPPDATA"]) / "antigravity-updater" / "pending"
    metadata_path = pending / "update-info.json"
    if not metadata_path.is_file():
        return

    metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
    if metadata.get("fileName") != "Antigravity-x64.exe":
        raise RuntimeError("Unexpected Antigravity update filename.")
    installer = pending / metadata["fileName"]
    if not installer.is_file():
        raise RuntimeError("The downloaded Antigravity update is missing.")

    result = subprocess.run(
        [pwsh, "-NoProfile", "-Command",
         "$s = Get-AuthenticodeSignature -LiteralPath $env:AGY_UPDATE_PATH; "
         "if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch "
         "'(^|,\\s*)O=Google LLC(,|$)') { exit 1 }; "
         "(Get-Item -LiteralPath $env:AGY_UPDATE_PATH).VersionInfo.ProductVersion"],
        capture_output=True, text=True, timeout=30,
        env={**env, "AGY_UPDATE_PATH": str(installer)},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError("The downloaded Antigravity update has an invalid signature.")
    update_version = tuple(int(part) for part in result.stdout.strip().split("."))

    with (app.parent / "resources" / "app.asar").open("rb") as archive:
        _, header_size, _, json_size = struct.unpack("<4I", archive.read(16))
        header = json.loads(archive.read(json_size))
        package = header["files"]["package.json"]
        archive.seek(8 + header_size + int(package["offset"]))
        installed_version = tuple(int(part) for part in json.loads(archive.read(package["size"]))["version"].split("."))
    if update_version <= installed_version:
        return

    running = subprocess.run(
        [pwsh, "-NoProfile", "-Command",
         "$ErrorActionPreference = 'Stop'; "
         "if (Get-CimInstance Win32_Process -Filter \"Name='Antigravity.exe'\") { exit 1 }; "
         "$servers = Get-CimInstance Win32_Process -Filter \"Name='language_server.exe'\"; "
         "if (@($servers | Where-Object { $_.ExecutablePath -and "
         "$_.ExecutablePath.StartsWith($env:AGY_INSTALL_DIR, [StringComparison]::OrdinalIgnoreCase) }).Count) { exit 1 }"],
        capture_output=True, timeout=10,
        env={**env, "AGY_INSTALL_DIR": str(app.parent) + os.sep},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if running.returncode:
        raise RuntimeError("Close all Antigravity processes before installing its update.")

    digest = hashlib.sha512()
    with installer.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    if base64.b64encode(digest.digest()).decode("ascii") != metadata.get("sha512"):
        raise RuntimeError("The downloaded Antigravity update failed its integrity check.")

    result = subprocess.run([str(installer), "--updated"], env=env, timeout=600)
    if result.returncode:
        raise RuntimeError(f"Antigravity update failed with exit code {result.returncode}.")
    with (app.parent / "resources" / "app.asar").open("rb") as archive:
        _, header_size, _, json_size = struct.unpack("<4I", archive.read(16))
        header = json.loads(archive.read(json_size))
        package = header["files"]["package.json"]
        archive.seek(8 + header_size + int(package["offset"]))
        actual_version = tuple(int(part) for part in json.loads(archive.read(package["size"]))["version"].split("."))
    if actual_version < update_version:
        raise RuntimeError("Antigravity update did not update the configured installation.")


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
    install_pending_update(app, pwsh, env)
    subprocess.Popen([str(app), f"--proxy-server={proxy}", "--disable-quic"], cwd=str(app.parent), env=env)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, struct.error, RuntimeError, subprocess.SubprocessError, http.client.HTTPException) as error:
        if Path(sys.executable).name.lower() == "pythonw.exe":
            ctypes.windll.user32.MessageBoxW(None, f"Could not start with proxy.\n\n{error}", "Antigravity Proxy", 0x10)
        else:
            print(f"Could not start with proxy: {error}", file=sys.stderr)
        raise SystemExit(1)
