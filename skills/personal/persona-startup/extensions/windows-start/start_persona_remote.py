"""Manage on-demand private Tailscale Serve remote access for Persona Hub."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Callable


ROOT = Path(__file__).resolve().parent
DEFAULT_WSL_DISTRO = "PersonaHub"
DEFAULT_TCP_PORT = 18662
DEFAULT_TARGET_PORT = 18662
DEFAULT_HEALTH_PORT = 18660
DEFAULT_TIMEOUT = 20

SENSITIVE_PATTERNS = (
    re.compile(r"https?://login\.tailscale\.com/\S+", re.IGNORECASE),
    re.compile(r"https?://tailscale\.com/f/\S+", re.IGNORECASE),
    re.compile(r"persona://\S+", re.IGNORECASE),
    re.compile(r"\btskey-[A-Za-z0-9_-]+\b"),
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)([?&](?:token|pair|code|secret|auth|key)=)[^&\s]+"),
    re.compile(r'(?i)("(?:token|secret|password|auth_url|authurl|pairing_url|pair_url)"\s*:\s*)"[^"]*"'),
)

PERMISSION_HINTS = (
    "permission denied",
    "access denied",
    "operation not permitted",
    "must be root",
    "need to be root",
    "requires root",
    "sudo",
    "operator",
    "not authorized",
    "serve is not enabled",
    "not enabled on your tailnet",
)

DAEMON_DOWN_HINTS = (
    "failed to connect to local tailscaled",
    "is tailscaled running",
    "tailscaled.sock",
    "connect: connection refused",
    "connect: no such file or directory",
    "daemon is not running",
)

UNKNOWN_FLAG_HINTS = (
    "flag provided but not defined",
    "unknown flag",
    "unrecognized option",
    "invalid flag",
)

MISSING_CMD_HINTS = (
    "command not found",
    "not found",
    "executable file not found",
    "no such file or directory",
)


@dataclass
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


CommandRunner = Callable[[list[str], int], CommandResult]


@dataclass
class HubHealth:
    healthy: bool
    detail: str
    tls_port: int | None = None


@dataclass
class TailscaleState:
    installed: bool = True
    daemon_running: bool = False
    logged_in: bool = False
    online: bool = False
    backend_state: str = "Unknown"
    ipv4: str | None = None
    dns_name: str | None = None
    permission_error: bool = False
    detail: str = ""


@dataclass
class ServeInspection:
    state: str  # "absent", "match", "conflict", "error"
    detail: str
    funnel_detected: bool = False
    existing_target: str | None = None
    source_format: str = "json"
    permission_error: bool = False


@dataclass
class RemoteReport:
    action: str  # "check" or "ensure"
    ok: bool
    wsl_distro: str
    port: int
    target_port: int
    health_port: int
    hub_healthy: bool | None = None
    tailscale_daemon: str = "unknown"
    tailscale_login: str = "unknown"
    tailscale_online: bool | None = None
    tailscale_ipv4: str | None = None
    tailscale_dns: str | None = None
    private_entry_url: str | None = None
    serve_status: str = "unknown"
    funnel_status: str = "disabled"
    changed: bool = False
    message: str = ""
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "ok": self.ok,
            "wsl_distro": self.wsl_distro,
            "port": self.port,
            "target_port": self.target_port,
            "health_port": self.health_port,
            "hub_healthy": self.hub_healthy,
            "tailscale_daemon": self.tailscale_daemon,
            "tailscale_login": self.tailscale_login,
            "tailscale_online": self.tailscale_online,
            "tailscale_ipv4": self.tailscale_ipv4,
            "tailscale_dns": self.tailscale_dns,
            "private_entry_url": self.private_entry_url,
            "serve_status": self.serve_status,
            "funnel_status": self.funnel_status,
            "changed": self.changed,
            "message": self.message,
            "errors": list(self.errors),
        }


def decode_process_bytes(data: bytes) -> str:
    if not data:
        return ""
    if b"\x00" in data:
        try:
            text = data.decode("utf-16-le", errors="replace")
            return text.lstrip("\ufeff")
        except UnicodeError:
            pass
    return data.decode("utf-8", errors="replace").lstrip("\ufeff")


def strip_wsl_proxy_warning(stderr: str) -> str:
    kept: list[str] = []
    for line in stderr.splitlines():
        normalized = line.strip()
        if not normalized:
            continue
        lower = normalized.lower()
        if lower.startswith("wsl:") and "localhost" in lower and ("proxy" in lower or "代理" in normalized):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def sanitize_text(text: str) -> str:
    cleaned = strip_wsl_proxy_warning(text)
    for pattern in SENSITIVE_PATTERNS:
        if pattern.groups == 2:
            cleaned = pattern.sub(r'\1"[redacted]"', cleaned)
        elif pattern.groups == 1:
            cleaned = pattern.sub(r"\1[redacted]", cleaned)
        else:
            cleaned = pattern.sub("[redacted]", cleaned)
    return cleaned.strip()


def parse_port(value: Any, label: str, default: int) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError(f"{label} must be an integer TCP port between 1 and 65535")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        if not text.isdigit():
            raise ValueError(f"{label} must be an integer TCP port between 1 and 65535")
        port = int(text)
    elif isinstance(value, int):
        port = value
    else:
        raise ValueError(f"{label} must be an integer TCP port between 1 and 65535")
    if not (1 <= port <= 65535):
        raise ValueError(f"{label} must be between 1 and 65535, got {port}")
    return port


def load_local_config(config_arg: Path | None, default_dir: Path | None = None) -> tuple[dict[str, Any], Path | None]:
    base_dir = default_dir or ROOT
    if config_arg is not None:
        config_path = config_arg.expanduser().resolve(strict=True)
    else:
        candidate = base_dir / "persona.local.json"
        if not candidate.is_file():
            return {}, None
        config_path = candidate.resolve()
    raw = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("Expected a JSON object in the local configuration")
    return raw, config_path


def find_wsl_executable() -> str | None:
    found = shutil.which("wsl.exe") or shutil.which("wsl")
    if found:
        return found
    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
    if windir:
        candidate = Path(windir) / "System32" / "wsl.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def make_wsl_runner(wsl_bin: str, distro: str) -> CommandRunner:
    def run_in_wsl(args: list[str], timeout: int = DEFAULT_TIMEOUT) -> CommandResult:
        cmd = [wsl_bin, "-d", distro, "-u", "root", "--", *args]
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            return CommandResult(returncode=124, stdout="", stderr=f"Command timed out after {timeout}s")
        except OSError as exc:
            return CommandResult(returncode=127, stdout="", stderr=str(exc))
        stdout = decode_process_bytes(proc.stdout)
        stderr = strip_wsl_proxy_warning(decode_process_bytes(proc.stderr))
        return CommandResult(returncode=proc.returncode, stdout=stdout, stderr=stderr)

    return run_in_wsl


def make_local_runner() -> CommandRunner:
    def run_local(args: list[str], timeout: int = DEFAULT_TIMEOUT) -> CommandResult:
        try:
            proc = subprocess.run(
                args,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return CommandResult(returncode=124, stdout="", stderr=f"Command timed out after {timeout}s")
        except OSError as exc:
            return CommandResult(returncode=127, stdout="", stderr=str(exc))
        return CommandResult(
            returncode=proc.returncode,
            stdout=decode_process_bytes(proc.stdout),
            stderr=decode_process_bytes(proc.stderr).strip(),
        )

    return run_local


def _combined_lower(result: CommandResult) -> str:
    return f"{result.stderr}\n{result.stdout}".lower()


def _has_hint(text: str, hints: tuple[str, ...]) -> bool:
    return any(hint in text for hint in hints)


def check_wsl_and_tailscale_installed(runner: CommandRunner, distro: str) -> tuple[bool, str]:
    probe = runner(["sh", "-lc", "command -v tailscale"], 10)
    if probe.returncode == 0 and probe.stdout.strip():
        return True, probe.stdout.strip().splitlines()[0]
    detail = sanitize_text(probe.stderr or probe.stdout)
    lower = detail.lower()
    if "there is no distribution" in lower or "找不到" in detail or "does not exist" in lower:
        return False, f"WSL distribution {distro!r} was not found: {detail}"
    if "access is denied" in lower or "permission denied" in lower:
        return False, f"Insufficient permissions to run commands in WSL distribution {distro!r}: {detail}"
    if probe.returncode == 124:
        return False, f"Timed out connecting to WSL distribution {distro!r}"
    if detail and not _has_hint(lower, MISSING_CMD_HINTS):
        return False, f"Cannot verify tailscale in WSL distribution {distro!r}: {detail}"
    return False, (
        f"Tailscale CLI is not installed in WSL distribution {distro!r}. "
        "Install Tailscale manually and retry (this script does not install software)."
    )


def check_hub_health(runner: CommandRunner, health_port: int, target_port: int) -> HubHealth:
    url = f"http://127.0.0.1:{health_port}/api/v1/health"
    probe_script = (
        f"if command -v curl >/dev/null 2>&1; then "
        f"curl -fsS --max-time 5 {url}; "
        f"elif command -v python3 >/dev/null 2>&1; then "
        f"python3 -c \"import urllib.request,sys; "
        f"r=urllib.request.urlopen('{url}', timeout=5); "
        f"sys.stdout.write(r.read().decode('utf-8','replace'))\"; "
        f"else echo 'neither curl nor python3 is installed' >&2; exit 127; fi"
    )
    result = runner(["sh", "-lc", probe_script], 15)
    if result.returncode != 0:
        detail = sanitize_text(result.stderr or result.stdout)
        if result.returncode == 127 and "neither curl nor python3" in detail.lower():
            return HubHealth(healthy=False, detail="Missing dependency inside WSL: neither curl nor python3 is installed")
        return HubHealth(
            healthy=False,
            detail=f"Persona Hub health endpoint {url} is unreachable or unhealthy"
            + (f": {detail}" if detail else ""),
        )
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        return HubHealth(healthy=False, detail=f"Persona Hub health endpoint {url} returned invalid JSON")
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return HubHealth(healthy=False, detail=f"Persona Hub health endpoint {url} did not report ok=true")
    reported_tls_port = payload.get("tls_port")
    parsed_tls_port: int | None = None
    if isinstance(reported_tls_port, int) and not isinstance(reported_tls_port, bool):
        parsed_tls_port = reported_tls_port
        if parsed_tls_port != target_port:
            return HubHealth(
                healthy=False,
                tls_port=parsed_tls_port,
                detail=(
                    f"Persona Hub health reports tls_port={parsed_tls_port}, "
                    f"which does not match target port {target_port}. "
                    "Pass --target-port or update remote_target_port to match."
                ),
            )
    return HubHealth(healthy=True, detail="healthy", tls_port=parsed_tls_port)


def _pick_ipv4(candidates: Any) -> str | None:
    if not isinstance(candidates, list):
        return None
    for item in candidates:
        if isinstance(item, str) and re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", item.strip()):
            return item.strip()
    return None


def check_tailscale_status(runner: CommandRunner) -> TailscaleState:
    result = runner(["tailscale", "status", "--json"], 15)
    combined_lower = _combined_lower(result)
    if result.returncode != 0:
        detail = sanitize_text(result.stderr or result.stdout)
        if _has_hint(combined_lower, DAEMON_DOWN_HINTS):
            return TailscaleState(
                installed=True,
                daemon_running=False,
                logged_in=False,
                backend_state="Stopped",
                detail=f"Tailscale daemon (tailscaled) is not running: {detail}",
            )
        if _has_hint(combined_lower, PERMISSION_HINTS):
            return TailscaleState(
                installed=True,
                daemon_running=True,
                logged_in=False,
                backend_state="PermissionDenied",
                permission_error=True,
                detail=f"Insufficient permissions to query Tailscale status: {detail}",
            )
        if result.returncode == 127 or _has_hint(combined_lower, MISSING_CMD_HINTS):
            return TailscaleState(
                installed=False,
                daemon_running=False,
                logged_in=False,
                backend_state="Missing",
                detail="Tailscale CLI is not installed",
            )
        return TailscaleState(
            installed=True,
            daemon_running=False,
            logged_in=False,
            backend_state="Error",
            detail=f"tailscale status --json failed (exit {result.returncode}): {detail}",
        )

    try:
        data = json.loads(result.stdout)
    except ValueError:
        return TailscaleState(
            installed=True,
            daemon_running=True,
            logged_in=False,
            backend_state="InvalidOutput",
            detail="tailscale status --json returned invalid JSON",
        )

    if not isinstance(data, dict):
        return TailscaleState(
            installed=True,
            daemon_running=True,
            logged_in=False,
            backend_state="InvalidOutput",
            detail="tailscale status --json did not return a JSON object",
        )

    backend_state = str(data.get("BackendState") or "Unknown")
    self_info = data.get("Self") if isinstance(data.get("Self"), dict) else {}
    raw_dns = self_info.get("DNSName")
    dns_name = raw_dns.rstrip(".") if isinstance(raw_dns, str) and raw_dns.strip() else None
    ipv4 = _pick_ipv4(data.get("TailscaleIPs")) or _pick_ipv4(self_info.get("TailscaleIPs"))
    online = self_info.get("Online")
    is_online = bool(online) if isinstance(online, bool) else (backend_state == "Running")

    if backend_state != "Running":
        return TailscaleState(
            installed=True,
            daemon_running=True,
            logged_in=False,
            online=False,
            backend_state=backend_state,
            ipv4=ipv4,
            dns_name=dns_name,
            detail=(
                f"Tailscale is not logged in or active (BackendState={backend_state}). "
                "Sign in manually inside WSL with 'tailscale up'; this script does not log in or switch accounts."
            ),
        )

    if not ipv4:
        ip_res = runner(["tailscale", "ip", "-4"], 10)
        if ip_res.returncode == 0:
            ipv4 = _pick_ipv4([line.strip() for line in ip_res.stdout.splitlines() if line.strip()])

    if not is_online:
        return TailscaleState(
            installed=True,
            daemon_running=True,
            logged_in=True,
            online=False,
            backend_state=backend_state,
            ipv4=ipv4,
            dns_name=dns_name,
            detail="Tailscale is logged in (BackendState=Running) but the node reports Online=false",
        )

    if not ipv4:
        return TailscaleState(
            installed=True,
            daemon_running=True,
            logged_in=True,
            online=is_online,
            backend_state=backend_state,
            ipv4=None,
            dns_name=dns_name,
            detail="Tailscale is Running but no Tailscale IPv4 address was reported",
        )

    return TailscaleState(
        installed=True,
        daemon_running=True,
        logged_in=True,
        online=is_online,
        backend_state=backend_state,
        ipv4=ipv4,
        dns_name=dns_name,
        detail="Running",
    )


def normalize_tcp_target(target: str) -> str:
    cleaned = target.strip()
    if cleaned.lower().startswith("tcp://"):
        cleaned = cleaned[6:]
    return cleaned.rstrip("/")


def _port_key_matches(key: str, port: int) -> bool:
    return key.strip().endswith(f":{port}")


def parse_serve_status_json(raw_json: str, port: int, target_port: int) -> ServeInspection:
    text = raw_json.strip()
    if not text or text == "null":
        return ServeInspection(state="absent", detail="No Tailscale Serve configuration found", source_format="json")
    try:
        data = json.loads(text)
    except ValueError as exc:
        return ServeInspection(
            state="error",
            detail=f"Failed to parse tailscale serve status --json output: {exc}",
            source_format="json",
        )
    if data is None or data == {}:
        return ServeInspection(state="absent", detail="No Tailscale Serve configuration found", source_format="json")
    if not isinstance(data, dict):
        return ServeInspection(
            state="error",
            detail="Unexpected tailscale serve status --json payload (expected JSON object)",
            source_format="json",
        )

    expected_target = f"127.0.0.1:{target_port}"

    allow_funnel = data.get("AllowFunnel")
    if isinstance(allow_funnel, dict):
        for host_port, enabled in allow_funnel.items():
            if isinstance(host_port, str) and _port_key_matches(host_port, port) and bool(enabled):
                return ServeInspection(
                    state="conflict",
                    funnel_detected=True,
                    existing_target=f"Funnel({host_port})",
                    detail=(
                        f"Port {port} has public Tailscale Funnel enabled ({host_port}). "
                        "Refusing to use or overwrite Funnel; disable Funnel manually if private tailnet-only access is intended."
                    ),
                    source_format="json",
                )

    web_handlers = data.get("Web")
    if isinstance(web_handlers, dict):
        for host_port, config in web_handlers.items():
            if isinstance(host_port, str) and _port_key_matches(host_port, port) and config:
                return ServeInspection(
                    state="conflict",
                    existing_target=f"Web({host_port})",
                    detail=(
                        f"Port {port} is already occupied by a Tailscale Serve HTTP/HTTPS handler ({host_port}). "
                        "Stopping without modifying existing Serve configuration."
                    ),
                    source_format="json",
                )

    tcp_map = data.get("TCP")
    if not isinstance(tcp_map, dict) or str(port) not in tcp_map or not tcp_map[str(port)]:
        return ServeInspection(
            state="absent",
            detail=f"No Tailscale Serve entry configured on TCP port {port}",
            source_format="json",
        )

    entry = tcp_map[str(port)]
    if not isinstance(entry, dict):
        return ServeInspection(
            state="conflict",
            existing_target=str(entry),
            detail=f"Port {port} has an unrecognized Tailscale Serve TCP entry; stopping without modifying it.",
            source_format="json",
        )

    if entry.get("HTTP") or entry.get("HTTPS"):
        mode = "HTTPS" if entry.get("HTTPS") else "HTTP"
        return ServeInspection(
            state="conflict",
            existing_target=mode,
            detail=(
                f"Port {port} is already occupied by Tailscale Serve {mode} handler. "
                "Stopping without modifying existing Serve configuration."
            ),
            source_format="json",
        )

    if entry.get("TerminateTLS"):
        return ServeInspection(
            state="conflict",
            existing_target=f"TerminateTLS({entry.get('TCPForward') or ''})",
            detail=(
                f"Port {port} is configured with TLS-terminated TCP instead of raw TCP pass-through. "
                "Stopping without modifying existing Serve configuration."
            ),
            source_format="json",
        )

    if entry.get("ProxyProtocol"):
        return ServeInspection(
            state="conflict",
            existing_target=f"ProxyProtocol={entry.get('ProxyProtocol')}->{entry.get('TCPForward') or ''}",
            detail=(
                f"Port {port} is configured with PROXY protocol v{entry.get('ProxyProtocol')}. "
                "Stopping without modifying existing Serve configuration."
            ),
            source_format="json",
        )

    tcp_forward = entry.get("TCPForward")
    if not isinstance(tcp_forward, str) or not tcp_forward.strip():
        return ServeInspection(
            state="conflict",
            existing_target=json.dumps(entry, sort_keys=True),
            detail=(
                f"Port {port} is already configured in Tailscale Serve without a matching TCPForward target. "
                "Stopping without modifying existing Serve configuration."
            ),
            source_format="json",
        )

    normalized_existing = normalize_tcp_target(tcp_forward)
    if normalized_existing == expected_target:
        return ServeInspection(
            state="match",
            existing_target=normalized_existing,
            detail=f"Tailscale Serve TCP {port} -> {normalized_existing} is already active (tailnet only)",
            source_format="json",
        )

    return ServeInspection(
        state="conflict",
        existing_target=normalized_existing,
        detail=(
            f"Port {port} conflict: Tailscale Serve already forwards TCP {port} to {normalized_existing} "
            f"(expected {expected_target}). Stopping without modifying existing Serve configuration."
        ),
        source_format="json",
    )


def parse_serve_status_text(raw_text: str, port: int, target_port: int) -> ServeInspection:
    text = raw_text.strip()
    if not text or "no serve config" in text.lower():
        return ServeInspection(state="absent", detail="No Tailscale Serve configuration found", source_format="text")

    expected_target = f"127.0.0.1:{target_port}"
    port_suffix = f":{port}"
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    # Group listener headers with their subsequent target lines across Tailscale CLI versions:
    # - Newer CLI (e.g. 1.8x-1.106+): listener lines start with "|-- ", target lines start with "|--> "
    # - Older CLI (e.g. 1.5x-1.7x):   listener lines have no prefix, target lines start with "|-- "
    blocks: list[tuple[list[str], list[str]]] = []
    current_headers: list[str] = []
    current_targets: list[str] = []
    headers_prefixed = False
    for line in lines:
        if line.startswith("|-->"):
            current_targets.append(line[4:].strip())
            continue
        if line.startswith("|--"):
            body = line[3:].strip()
            if current_headers and not headers_prefixed:
                current_targets.append(body)
                continue
            if current_targets:
                blocks.append((current_headers, current_targets))
                current_headers = []
                current_targets = []
            headers_prefixed = True
            current_headers.append(body)
            continue
        if current_targets:
            blocks.append((current_headers, current_targets))
            current_headers = []
            current_targets = []
        headers_prefixed = False
        current_headers.append(line)
    if current_headers or current_targets:
        blocks.append((current_headers, current_targets))

    matched_blocks: list[tuple[list[str], list[str]]] = []
    for headers, targets in blocks:
        for hdr in headers:
            if re.search(rf":{port}(?:\b|$|\s|\))", hdr):
                matched_blocks.append((headers, targets))
                break

    if not matched_blocks:
        if re.search(rf"(?<!\d){port}(?!\d)", text):
            return ServeInspection(
                state="conflict",
                detail=(
                    f"Port {port} appears in unrecognized tailscale serve status output. "
                    "Stopping without modifying existing Serve configuration."
                ),
                source_format="text",
            )
        return ServeInspection(
            state="absent",
            detail=f"No Tailscale Serve entry configured on TCP port {port}",
            source_format="text",
        )

    for headers, targets in matched_blocks:
        joined_headers = " ".join(headers)
        lower_headers = joined_headers.lower()
        if "funnel on" in lower_headers:
            return ServeInspection(
                state="conflict",
                funnel_detected=True,
                existing_target=joined_headers,
                detail=(
                    f"Port {port} has public Tailscale Funnel enabled. "
                    "Refusing to use or overwrite Funnel."
                ),
                source_format="text",
            )
        if any(h.lower().startswith(("http://", "https://")) and port_suffix in h for h in headers):
            return ServeInspection(
                state="conflict",
                existing_target=joined_headers,
                detail=(
                    f"Port {port} is already occupied by an HTTP/HTTPS Serve handler. "
                    "Stopping without modifying existing Serve configuration."
                ),
                source_format="text",
            )
        if "tls-terminated" in lower_headers:
            return ServeInspection(
                state="conflict",
                existing_target=joined_headers,
                detail=(
                    f"Port {port} is configured with TLS-terminated TCP. "
                    "Stopping without modifying existing Serve configuration."
                ),
                source_format="text",
            )
        if len(targets) != 1:
            return ServeInspection(
                state="conflict",
                existing_target=", ".join(targets) or joined_headers,
                detail=(
                    f"Port {port} has unexpected Serve target configuration ({', '.join(targets) or 'none'}). "
                    "Stopping without modifying existing Serve configuration."
                ),
                source_format="text",
            )
        target_str = targets[0]
        if not target_str.lower().startswith("tcp://"):
            return ServeInspection(
                state="conflict",
                existing_target=target_str,
                detail=(
                    f"Port {port} is already occupied by non-TCP target {target_str!r}. "
                    "Stopping without modifying existing Serve configuration."
                ),
                source_format="text",
            )
        normalized = normalize_tcp_target(target_str)
        if normalized != expected_target:
            return ServeInspection(
                state="conflict",
                existing_target=normalized,
                detail=(
                    f"Port {port} conflict: Tailscale Serve already forwards TCP {port} to {normalized} "
                    f"(expected {expected_target}). Stopping without modifying existing Serve configuration."
                ),
                source_format="text",
            )

    return ServeInspection(
        state="match",
        existing_target=expected_target,
        detail=f"Tailscale Serve TCP {port} -> {expected_target} is already active (tailnet only)",
        source_format="text",
    )


def inspect_serve_status(runner: CommandRunner, port: int, target_port: int) -> ServeInspection:
    json_res = runner(["tailscale", "serve", "status", "--json"], 15)
    if json_res.returncode == 0:
        return parse_serve_status_json(json_res.stdout, port, target_port)

    combined_lower = _combined_lower(json_res)
    if _has_hint(combined_lower, PERMISSION_HINTS):
        return ServeInspection(
            state="error",
            permission_error=True,
            detail=f"Insufficient permissions to read Tailscale Serve status: {sanitize_text(json_res.stderr or json_res.stdout)}",
        )
    if _has_hint(combined_lower, DAEMON_DOWN_HINTS):
        return ServeInspection(
            state="error",
            detail=f"Tailscale daemon is unavailable while reading Serve status: {sanitize_text(json_res.stderr or json_res.stdout)}",
        )

    if _has_hint(combined_lower, UNKNOWN_FLAG_HINTS) or "usage:" in combined_lower:
        text_res = runner(["tailscale", "serve", "status"], 15)
        if text_res.returncode == 0:
            return parse_serve_status_text(text_res.stdout, port, target_port)
        text_lower = _combined_lower(text_res)
        return ServeInspection(
            state="error",
            permission_error=_has_hint(text_lower, PERMISSION_HINTS),
            detail=f"tailscale serve status failed (exit {text_res.returncode}): {sanitize_text(text_res.stderr or text_res.stdout)}",
            source_format="text",
        )

    return ServeInspection(
        state="error",
        detail=f"tailscale serve status --json failed (exit {json_res.returncode}): {sanitize_text(json_res.stderr or json_res.stdout)}",
    )


def apply_serve_tcp_rule(runner: CommandRunner, port: int, target_port: int) -> tuple[bool, str]:
    target = f"tcp://127.0.0.1:{target_port}"
    res = runner(["tailscale", "serve", "--bg", f"--tcp={port}", target], 25)
    if res.returncode == 0:
        return True, "created"
    detail = sanitize_text(res.stderr or res.stdout)
    lower = detail.lower()
    if _has_hint(lower, PERMISSION_HINTS):
        return False, f"Insufficient permissions or Serve disabled on tailnet while enabling TCP {port}: {detail}"
    return False, f"Failed to configure Tailscale Serve TCP {port} -> {target} (exit {res.returncode}): {detail}"


def execute_remote_access(
    *,
    runner: CommandRunner,
    wsl_distro: str,
    port: int,
    target_port: int,
    health_port: int,
    check_only: bool,
) -> RemoteReport:
    report = RemoteReport(
        action="check" if check_only else "ensure",
        ok=False,
        wsl_distro=wsl_distro,
        port=port,
        target_port=target_port,
        health_port=health_port,
    )

    installed, install_detail = check_wsl_and_tailscale_installed(runner, wsl_distro)
    if not installed:
        report.tailscale_daemon = "unavailable"
        report.tailscale_login = "unavailable"
        report.serve_status = "unavailable"
        report.errors.append(install_detail)
        report.message = install_detail
        return report

    hub = check_hub_health(runner, health_port, target_port)
    report.hub_healthy = hub.healthy
    if not hub.healthy:
        report.errors.append(hub.detail)

    ts = check_tailscale_status(runner)
    report.tailscale_daemon = "running" if ts.daemon_running else "stopped"
    report.tailscale_login = ts.backend_state
    report.tailscale_online = ts.online
    report.tailscale_ipv4 = ts.ipv4
    report.tailscale_dns = ts.dns_name
    if ts.ipv4:
        report.private_entry_url = f"https://{ts.ipv4}:{port}"

    if not ts.daemon_running or not ts.logged_in or not ts.online or not ts.ipv4:
        report.serve_status = "unavailable"
        report.errors.append(ts.detail)
        report.message = "; ".join(report.errors)
        return report

    serve = inspect_serve_status(runner, port, target_port)
    report.funnel_status = "enabled" if serve.funnel_detected else "disabled"

    if serve.state == "error":
        report.serve_status = "error"
        report.errors.append(serve.detail)
        report.message = "; ".join(report.errors)
        return report

    if serve.state == "conflict":
        report.serve_status = "conflict"
        report.errors.append(serve.detail)
        report.message = "; ".join(report.errors)
        return report

    if check_only:
        if serve.state == "match":
            report.serve_status = "configured"
            if report.hub_healthy:
                report.ok = True
                report.message = (
                    f"Ready (check-only): TCP {port} -> 127.0.0.1:{target_port} is active on tailnet only."
                )
            else:
                report.message = "; ".join(report.errors)
        else:
            report.serve_status = "not_configured"
            report.errors.append(serve.detail)
            report.message = "; ".join(report.errors)
        return report

    # Ensure mode: refuse to create Serve rule if Hub is unhealthy.
    if not report.hub_healthy:
        report.serve_status = "configured" if serve.state == "match" else "not_configured"
        report.message = "; ".join(report.errors)
        return report

    if serve.state == "match":
        report.serve_status = "configured"
        report.changed = False
        report.ok = True
        report.message = (
            f"Already configured (idempotent): TCP {port} -> 127.0.0.1:{target_port} is active on tailnet only."
        )
        return report

    # serve.state == "absent": create rule without touching other ports/rules.
    created, create_detail = apply_serve_tcp_rule(runner, port, target_port)
    if not created:
        report.serve_status = "error"
        report.errors.append(create_detail)
        report.message = "; ".join(report.errors)
        return report

    verified = inspect_serve_status(runner, port, target_port)
    report.funnel_status = "enabled" if verified.funnel_detected else "disabled"
    if verified.state != "match" or verified.funnel_detected:
        report.serve_status = verified.state
        err = (
            f"Verification failed after configuring Tailscale Serve TCP {port}: {verified.detail}"
        )
        report.errors.append(err)
        report.message = err
        return report

    report.serve_status = "configured"
    report.changed = True
    report.ok = True
    report.message = (
        f"Configured and verified: TCP {port} -> 127.0.0.1:{target_port} is active on tailnet only."
    )
    return report


def format_report(report: RemoteReport) -> str:
    lines = [
        f"Persona Remote Access ({report.action}): {'OK' if report.ok else 'FAILED'}",
        f"  WSL distro:        {report.wsl_distro}",
        f"  Hub health:        {'healthy' if report.hub_healthy is True else ('unhealthy' if report.hub_healthy is False else 'not checked')}",
        f"  Tailscale daemon:  {report.tailscale_daemon}",
        f"  Tailscale login:   {report.tailscale_login}"
        + ("" if report.tailscale_online is None else f" (online={str(report.tailscale_online).lower()})"),
        f"  Tailscale IPv4:    {report.tailscale_ipv4 or 'unavailable'}",
        f"  Tailscale DNS:     {report.tailscale_dns or 'unavailable'}",
        f"  Remote TCP port:   {report.port} -> 127.0.0.1:{report.target_port}",
        f"  Private entry URL: {report.private_entry_url or 'unavailable'}",
        f"  Serve status:      {report.serve_status} (tailnet-only, funnel={report.funnel_status})",
        f"  Changed:           {'yes' if report.changed else 'no'}",
        f"  Summary:           {report.message}",
    ]
    if report.errors:
        lines.append("  Details:")
        for item in report.errors:
            lines.append(f"    - {item}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Enable or check on-demand private Tailscale Serve TCP forwarding "
            "for Persona Hub inside WSL (tailnet-only; never uses Funnel)."
        )
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(os.environ["PERSONA_CONFIG"]) if os.environ.get("PERSONA_CONFIG") else None,
        help="Path to persona.local.json (also read from PERSONA_CONFIG).",
    )
    parser.add_argument(
        "--wsl-distro",
        help=f"Override wsl_distro from config (default: {DEFAULT_WSL_DISTRO}).",
    )
    parser.add_argument(
        "--port",
        type=int,
        help=f"Tailscale Serve TCP port to expose on tailnet (default: remote_tcp_port or {DEFAULT_TCP_PORT}).",
    )
    parser.add_argument(
        "--target-port",
        type=int,
        help=f"Local Persona Hub TLS port inside WSL (default: remote_target_port or {DEFAULT_TARGET_PORT}).",
    )
    parser.add_argument(
        "--health-port",
        type=int,
        help=f"Local Persona Hub HTTP health port inside WSL (default: remote_health_port or {DEFAULT_HEALTH_PORT}).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Read-only check: inspect Hub, Tailscale, and Serve status without modifying anything.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON output (never includes tokens, pairing links, or credentials).",
    )
    return parser


def main(argv: list[str] | None = None, runner: CommandRunner | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        config, _ = load_local_config(args.config)
        wsl_distro = (args.wsl_distro or config.get("wsl_distro") or DEFAULT_WSL_DISTRO)
        if not isinstance(wsl_distro, str) or not wsl_distro.strip():
            raise ValueError("wsl_distro must be a non-empty string")
        wsl_distro = wsl_distro.strip()
        port = parse_port(args.port if args.port is not None else config.get("remote_tcp_port"), "--port", DEFAULT_TCP_PORT)
        target_port = parse_port(
            args.target_port if args.target_port is not None else config.get("remote_target_port"),
            "--target-port",
            DEFAULT_TARGET_PORT,
        )
        health_port = parse_port(
            args.health_port if args.health_port is not None else config.get("remote_health_port"),
            "--health-port",
            DEFAULT_HEALTH_PORT,
        )
    except (OSError, ValueError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": f"Configuration failed: {exc}"}, ensure_ascii=False))
        else:
            print(f"Persona remote configuration failed: {exc}", file=sys.stderr)
        return 1

    active_runner = runner
    if active_runner is None:
        if os.name == "nt":
            wsl_bin = find_wsl_executable()
            if not wsl_bin:
                report = RemoteReport(
                    action="check" if args.check else "ensure",
                    ok=False,
                    wsl_distro=wsl_distro,
                    port=port,
                    target_port=target_port,
                    health_port=health_port,
                    tailscale_daemon="unavailable",
                    tailscale_login="unavailable",
                    serve_status="unavailable",
                    message="wsl.exe was not found on this machine. Install WSL manually and retry.",
                    errors=["wsl.exe was not found on this machine. Install WSL manually and retry."],
                )
                print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2) if args.json else format_report(report))
                return 1
            active_runner = make_wsl_runner(wsl_bin, wsl_distro)
        else:
            active_runner = make_local_runner()

    report = execute_remote_access(
        runner=active_runner,
        wsl_distro=wsl_distro,
        port=port,
        target_port=target_port,
        health_port=health_port,
        check_only=args.check,
    )

    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
