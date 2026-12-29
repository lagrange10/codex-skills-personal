"""Mocked behavior and syntax tests for start_persona_remote.py.

All tests use synthetic/documentation addresses (100.64.0.x, hub.tailnet.ts.net)
and an in-memory command runner; no real WSL, Docker, or Tailscale state is modified.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import py_compile
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import start_persona_remote as remote


def make_ts_status_json(
    *,
    backend_state: str = "Running",
    online: bool = True,
    ipv4: str | None = "100.64.0.10",
    dns_name: str = "hub.tailnet.ts.net.",
    auth_url: str = "",
    include_top_ips: bool = True,
) -> str:
    ips = [ipv4, "fd7a:115c:a1e0::10"] if ipv4 else []
    payload = {
        "Version": "1.106.4-test",
        "BackendState": backend_state,
        "AuthURL": auth_url,
        "Self": {
            "Online": online,
            "DNSName": dns_name,
            "HostName": "hub-test",
            "TailscaleIPs": ips,
            "PublicKey": "nodekey:0000000000000000000000000000000000000000000000000000000000000000",
        },
        "User": {
            "1": {"LoginName": "private-user@example.invalid"},
        },
    }
    if include_top_ips:
        payload["TailscaleIPs"] = ips
    return json.dumps(payload)


class FakeWslEnv:
    """Stateful mock of WSL + Hub + Tailscale CLI commands."""

    def __init__(
        self,
        *,
        tailscale_installed: bool = True,
        wsl_error: str | None = None,
        hub_health_rc: int = 0,
        hub_health_stdout: str | None = None,
        hub_health_stderr: str = "",
        ts_status_rc: int = 0,
        ts_status_stdout: str | None = None,
        ts_status_stderr: str = "",
        ts_ip4_stdout: str = "100.64.0.10\n",
        serve_json_supported: bool = True,
        serve_json_rc: int = 0,
        serve_json_stderr: str = "",
        serve_state_json: dict | None = None,
        serve_text_rc: int = 0,
        serve_text_stdout: str = "No serve config\n",
        serve_text_stderr: str = "",
        serve_apply_rc: int = 0,
        serve_apply_stderr: str = "",
        serve_apply_mutates: bool = True,
    ) -> None:
        self.tailscale_installed = tailscale_installed
        self.wsl_error = wsl_error
        self.hub_health_rc = hub_health_rc
        self.hub_health_stdout = (
            hub_health_stdout
            if hub_health_stdout is not None
            else json.dumps(
                {
                    "ok": True,
                    "tls_port": 18662,
                    "fp": "SHOULD_NOT_LEAK_FP",
                    "hub_id": "SHOULD_NOT_LEAK_HUB_ID",
                }
            )
        )
        self.hub_health_stderr = hub_health_stderr
        self.ts_status_rc = ts_status_rc
        self.ts_status_stdout = (
            ts_status_stdout if ts_status_stdout is not None else make_ts_status_json()
        )
        self.ts_status_stderr = ts_status_stderr
        self.ts_ip4_stdout = ts_ip4_stdout
        self.serve_json_supported = serve_json_supported
        self.serve_json_rc = serve_json_rc
        self.serve_json_stderr = serve_json_stderr
        self.serve_state_json: dict = {} if serve_state_json is None else json.loads(json.dumps(serve_state_json))
        self.serve_text_rc = serve_text_rc
        self.serve_text_stdout = serve_text_stdout
        self.serve_text_stderr = serve_text_stderr
        self.serve_apply_rc = serve_apply_rc
        self.serve_apply_stderr = serve_apply_stderr
        self.serve_apply_mutates = serve_apply_mutates
        self.commands: list[list[str]] = []

    def write_commands(self) -> list[list[str]]:
        writes = []
        for cmd in self.commands:
            if cmd[:2] == ["tailscale", "serve"] and (len(cmd) < 3 or cmd[2] != "status"):
                writes.append(cmd)
            elif cmd[:2] in (["tailscale", "up"], ["tailscale", "login"], ["tailscale", "funnel"], ["tailscale", "switch"]):
                writes.append(cmd)
        return writes

    def __call__(self, args: list[str], timeout: int = 20) -> remote.CommandResult:
        self.commands.append(list(args))

        if self.wsl_error is not None:
            return remote.CommandResult(returncode=1, stdout="", stderr=self.wsl_error)

        if args[:2] == ["sh", "-lc"] and "command -v tailscale" in args[2]:
            if self.tailscale_installed:
                return remote.CommandResult(returncode=0, stdout="/usr/bin/tailscale\n", stderr="")
            return remote.CommandResult(returncode=1, stdout="", stderr="")

        if args[:2] == ["sh", "-lc"] and "/api/v1/health" in args[2]:
            return remote.CommandResult(
                returncode=self.hub_health_rc,
                stdout=self.hub_health_stdout,
                stderr=self.hub_health_stderr,
            )

        if args == ["tailscale", "status", "--json"]:
            return remote.CommandResult(
                returncode=self.ts_status_rc,
                stdout=self.ts_status_stdout,
                stderr=self.ts_status_stderr,
            )

        if args == ["tailscale", "ip", "-4"]:
            return remote.CommandResult(returncode=0, stdout=self.ts_ip4_stdout, stderr="")

        if args == ["tailscale", "serve", "status", "--json"]:
            if not self.serve_json_supported:
                return remote.CommandResult(
                    returncode=2,
                    stdout="",
                    stderr="flag provided but not defined: -json",
                )
            if self.serve_json_rc != 0:
                return remote.CommandResult(
                    returncode=self.serve_json_rc,
                    stdout="",
                    stderr=self.serve_json_stderr,
                )
            return remote.CommandResult(
                returncode=0,
                stdout=json.dumps(self.serve_state_json),
                stderr="",
            )

        if args == ["tailscale", "serve", "status"]:
            return remote.CommandResult(
                returncode=self.serve_text_rc,
                stdout=self.serve_text_stdout,
                stderr=self.serve_text_stderr,
            )

        if args[:3] == ["tailscale", "serve", "--bg"]:
            if self.serve_apply_rc != 0:
                return remote.CommandResult(
                    returncode=self.serve_apply_rc,
                    stdout="",
                    stderr=self.serve_apply_stderr,
                )
            if self.serve_apply_mutates:
                tcp_flag = next(a for a in args if a.startswith("--tcp="))
                port_str = tcp_flag.split("=", 1)[1]
                target = remote.normalize_tcp_target(args[-1])
                self.serve_state_json.setdefault("TCP", {})[port_str] = {"TCPForward": target}
                self.serve_text_stdout = (
                    f"|-- tcp://hub.tailnet.ts.net:{port_str} (tailnet only)\n"
                    f"|-- tcp://100.64.0.10:{port_str}\n"
                    f"|--> tcp://{target}\n"
                )
            return remote.CommandResult(returncode=0, stdout="Available within your tailnet:\n", stderr="")

        raise AssertionError(f"Unexpected command executed in mock: {args!r}")


class StartPersonaRemoteTests(unittest.TestCase):
    def test_syntax_compiles_cleanly(self) -> None:
        for filename in ("start_persona_remote.py", "start_persona.py", "update_persona.py"):
            py_compile.compile(str(SCRIPT_DIR / filename), doraise=True)

    def test_example_config_compatible_with_start_persona_string_schema(self) -> None:
        example_path = SCRIPT_DIR / "persona.local.example.json"
        data = json.loads(example_path.read_text(encoding="utf-8-sig"))
        self.assertIsInstance(data, dict)
        for key, value in data.items():
            self.assertIsInstance(
                value,
                str,
                f"persona.local.example.json key {key!r} must stay a string for start_persona.py compatibility",
            )

    def test_missing_wsl_executable_on_windows(self) -> None:
        buf = io.StringIO()
        with mock.patch("os.name", "nt"), mock.patch.object(remote, "find_wsl_executable", return_value=None):
            with mock.patch("sys.stdout", buf):
                rc = remote.main(["--check", "--json"])
        self.assertEqual(rc, 1)
        data = json.loads(buf.getvalue())
        self.assertFalse(data["ok"])
        self.assertIn("wsl.exe", data["message"])

    def test_missing_wsl_distro(self) -> None:
        env = FakeWslEnv(wsl_error="There is no distribution with the supplied name.")
        report = remote.execute_remote_access(
            runner=env,
            wsl_distro="MissingDistro",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(report.ok)
        self.assertIn("MissingDistro", report.message)
        self.assertEqual(env.write_commands(), [])

    def test_missing_tailscale_dependency(self) -> None:
        env = FakeWslEnv(tailscale_installed=False)
        report = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(report.ok)
        self.assertIn("not installed", report.message.lower())
        self.assertEqual(env.write_commands(), [])

    def test_tailscale_daemon_not_running(self) -> None:
        env = FakeWslEnv(
            ts_status_rc=1,
            ts_status_stdout="",
            ts_status_stderr="failed to connect to local tailscaled (which appears to be running as tailscaled, but is it?)",
        )
        report = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(report.ok)
        self.assertEqual(report.tailscale_daemon, "stopped")
        self.assertIn("tailscaled", report.message.lower())
        self.assertEqual(env.write_commands(), [])

    def test_unauthenticated_tailscale_does_not_leak_auth_url_or_login(self) -> None:
        secret_auth_url = "https://login.tailscale.com/a/secret-token-xyz"
        env = FakeWslEnv(
            ts_status_stdout=make_ts_status_json(
                backend_state="NeedsLogin",
                online=False,
                ipv4=None,
                auth_url=secret_auth_url,
            )
        )
        report = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(report.ok)
        self.assertEqual(report.tailscale_login, "NeedsLogin")
        rendered = remote.format_report(report)
        self.assertNotIn(secret_auth_url, rendered)
        self.assertNotIn("private-user@example.invalid", rendered)
        self.assertEqual(env.write_commands(), [])

    def test_unhealthy_hub_blocks_serve_creation(self) -> None:
        env = FakeWslEnv(
            hub_health_rc=7,
            hub_health_stdout="",
            hub_health_stderr="curl: (7) Failed to connect to 127.0.0.1 port 18660: Connection refused",
        )
        report = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(report.ok)
        self.assertFalse(report.hub_healthy)
        self.assertIn("unreachable", report.message.lower())
        self.assertEqual(env.write_commands(), [])

    def test_hub_tls_port_mismatch_blocks_serve_creation(self) -> None:
        env = FakeWslEnv(hub_health_stdout=json.dumps({"ok": True, "tls_port": 18999}))
        report = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(report.ok)
        self.assertFalse(report.hub_healthy)
        self.assertIn("18999", report.message)
        self.assertEqual(env.write_commands(), [])

    def test_existing_matching_target_is_idempotent_no_write(self) -> None:
        env = FakeWslEnv(serve_state_json={"TCP": {"18662": {"TCPForward": "127.0.0.1:18662"}}})
        report = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertTrue(report.ok)
        self.assertFalse(report.changed)
        self.assertEqual(report.serve_status, "configured")
        self.assertEqual(report.private_entry_url, "https://100.64.0.10:18662")
        self.assertEqual(report.funnel_status, "disabled")
        self.assertEqual(env.write_commands(), [])

        rendered = remote.format_report(report)
        self.assertNotIn("SHOULD_NOT_LEAK_FP", rendered)
        self.assertNotIn("SHOULD_NOT_LEAK_HUB_ID", rendered)
        self.assertNotIn("private-user@example.invalid", rendered)

    def test_create_then_repeated_idempotent_runs_preserve_other_ports(self) -> None:
        env = FakeWslEnv(
            serve_state_json={
                "TCP": {"8443": {"TCPForward": "127.0.0.1:8443"}},
            }
        )
        first = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertTrue(first.ok)
        self.assertTrue(first.changed)
        self.assertEqual(first.serve_status, "configured")
        self.assertEqual(
            env.write_commands(),
            [["tailscale", "serve", "--bg", "--tcp=18662", "tcp://127.0.0.1:18662"]],
        )
        # Other port rule must remain untouched
        self.assertIn("8443", env.serve_state_json["TCP"])
        self.assertIn("18662", env.serve_state_json["TCP"])

        # Second run must not execute any write command
        second = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertTrue(second.ok)
        self.assertFalse(second.changed)
        self.assertEqual(len(env.write_commands()), 1)

    def test_same_port_different_target_conflict_stops_without_modifying(self) -> None:
        env = FakeWslEnv(serve_state_json={"TCP": {"18662": {"TCPForward": "127.0.0.1:9999"}}})
        report = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(report.ok)
        self.assertEqual(report.serve_status, "conflict")
        self.assertIn("127.0.0.1:9999", report.message)
        self.assertEqual(env.write_commands(), [])
        self.assertEqual(env.serve_state_json["TCP"]["18662"]["TCPForward"], "127.0.0.1:9999")

    def test_same_port_web_handler_and_tls_terminate_conflicts(self) -> None:
        for state in (
            {"Web": {"hub.tailnet.ts.net:18662": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}}},
            {"TCP": {"18662": {"HTTPS": True}}},
            {"TCP": {"18662": {"TCPForward": "127.0.0.1:18662", "TerminateTLS": "hub.tailnet.ts.net"}}},
            {"TCP": {"18662": {"TCPForward": "127.0.0.1:18662", "ProxyProtocol": 1}}},
        ):
            env = FakeWslEnv(serve_state_json=state)
            report = remote.execute_remote_access(
                runner=env,
                wsl_distro="PersonaHub",
                port=18662,
                target_port=18662,
                health_port=18660,
                check_only=False,
            )
            self.assertFalse(report.ok, f"Expected conflict for {state}")
            self.assertEqual(report.serve_status, "conflict")
            self.assertEqual(env.write_commands(), [])

    def test_funnel_detected_on_target_port_refused(self) -> None:
        env = FakeWslEnv(
            serve_state_json={
                "TCP": {"18662": {"TCPForward": "127.0.0.1:18662"}},
                "AllowFunnel": {"hub.tailnet.ts.net:18662": True},
            }
        )
        report = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(report.ok)
        self.assertEqual(report.serve_status, "conflict")
        self.assertEqual(report.funnel_status, "enabled")
        self.assertEqual(env.write_commands(), [])

    def test_check_mode_never_writes_when_missing_or_present_or_conflicting(self) -> None:
        # Absent -> non-zero, no write
        env_absent = FakeWslEnv(serve_state_json={})
        rep_absent = remote.execute_remote_access(
            runner=env_absent,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=True,
        )
        self.assertFalse(rep_absent.ok)
        self.assertEqual(rep_absent.serve_status, "not_configured")
        self.assertEqual(env_absent.write_commands(), [])

        # Present -> ok, no write
        env_ok = FakeWslEnv(serve_state_json={"TCP": {"18662": {"TCPForward": "127.0.0.1:18662"}}})
        rep_ok = remote.execute_remote_access(
            runner=env_ok,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=True,
        )
        self.assertTrue(rep_ok.ok)
        self.assertEqual(rep_ok.serve_status, "configured")
        self.assertFalse(rep_ok.changed)
        self.assertEqual(env_ok.write_commands(), [])

        # Present but Hub unhealthy -> non-zero, no write
        env_bad_hub = FakeWslEnv(
            hub_health_rc=7,
            hub_health_stdout="",
            serve_state_json={"TCP": {"18662": {"TCPForward": "127.0.0.1:18662"}}},
        )
        rep_bad_hub = remote.execute_remote_access(
            runner=env_bad_hub,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=True,
        )
        self.assertFalse(rep_bad_hub.ok)
        self.assertFalse(rep_bad_hub.hub_healthy)
        self.assertEqual(rep_bad_hub.serve_status, "configured")
        self.assertEqual(env_bad_hub.write_commands(), [])

    def test_text_fallback_across_tailscale_versions(self) -> None:
        # Older Tailscale CLI format (1.5x-1.7x)
        old_text = (
            "https://hub.tailnet.ts.net:8443 (tailnet only)\n"
            "|-- / proxy http://127.0.0.1:3000\n\n"
            "tcp://hub.tailnet.ts.net:18662 (tailnet only)\n"
            "|-- tcp://127.0.0.1:18662\n"
        )
        env_old = FakeWslEnv(serve_json_supported=False, serve_text_stdout=old_text)
        rep_old = remote.execute_remote_access(
            runner=env_old,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=True,
        )
        self.assertTrue(rep_old.ok)
        self.assertEqual(rep_old.serve_status, "configured")

        # Newer Tailscale CLI format (1.8x-1.106+)
        new_text = (
            "|-- tcp://hub.tailnet.ts.net:18662 (tailnet only)\n"
            "|-- tcp://100.64.0.10:18662\n"
            "|-- tcp://[fd7a:115c:a1e0::10]:18662\n"
            "|--> tcp://127.0.0.1:18662\n"
        )
        env_new = FakeWslEnv(serve_json_supported=False, serve_text_stdout=new_text)
        rep_new = remote.execute_remote_access(
            runner=env_new,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=True,
        )
        self.assertTrue(rep_new.ok)

        # Older CLI conflict with non-loopback target
        conflict_text = (
            "tcp://hub.tailnet.ts.net:18662 (tailnet only)\n"
            "|-- tcp://192.168.1.50:9999\n"
        )
        env_conflict = FakeWslEnv(serve_json_supported=False, serve_text_stdout=conflict_text)
        rep_conflict = remote.execute_remote_access(
            runner=env_conflict,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(rep_conflict.ok)
        self.assertEqual(rep_conflict.serve_status, "conflict")
        self.assertEqual(env_conflict.write_commands(), [])

        # Plain-text Funnel detection
        funnel_text = (
            "https://hub.tailnet.ts.net:18662 (Funnel on)\n"
            "|-- / proxy http://127.0.0.1:18662\n"
        )
        env_funnel = FakeWslEnv(serve_json_supported=False, serve_text_stdout=funnel_text)
        rep_funnel = remote.execute_remote_access(
            runner=env_funnel,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(rep_funnel.ok)
        self.assertEqual(rep_funnel.funnel_status, "enabled")
        self.assertEqual(env_funnel.write_commands(), [])

    def test_permission_error_and_secret_sanitization(self) -> None:
        env = FakeWslEnv(
            serve_state_json={},
            serve_apply_rc=1,
            serve_apply_stderr=(
                "Serve is not enabled on your tailnet. "
                "To enable, visit: https://login.tailscale.com/f/serve?node=abc123&token=secret999"
            ),
        )
        report = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(report.ok)
        self.assertIn("Serve disabled", report.message)
        self.assertNotIn("secret999", report.message)
        self.assertNotIn("login.tailscale.com", report.message)

    def test_post_apply_verification_failure_reported(self) -> None:
        env = FakeWslEnv(serve_state_json={}, serve_apply_rc=0, serve_apply_mutates=False)
        report = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(report.ok)
        self.assertIn("verification failed", report.message.lower())

    def test_tailscale_ip4_fallback_when_status_omits_ips(self) -> None:
        env = FakeWslEnv(
            ts_status_stdout=make_ts_status_json(ipv4=None, include_top_ips=False),
            ts_ip4_stdout="100.64.0.42\n",
            serve_state_json={"TCP": {"18662": {"TCPForward": "127.0.0.1:18662"}}},
        )
        report = remote.execute_remote_access(
            runner=env,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=True,
        )
        self.assertTrue(report.ok)
        self.assertEqual(report.tailscale_ipv4, "100.64.0.42")
        self.assertEqual(report.private_entry_url, "https://100.64.0.42:18662")

    def test_config_and_env_port_and_distro_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "custom.local.json"
            cfg.write_text(
                json.dumps(
                    {
                        "wsl_distro": "CustomDistro",
                        "wsl_hub_dir": "/opt/persona-hub",
                        "remote_tcp_port": "19662",
                        "remote_target_port": "18662",
                        "remote_health_port": "18660",
                        "agy_proxy": "http://127.0.0.1:7890",
                    }
                ),
                encoding="utf-8",
            )
            env = FakeWslEnv(serve_state_json={"TCP": {"19662": {"TCPForward": "127.0.0.1:18662"}}})
            buf = io.StringIO()
            with mock.patch.dict(os.environ, {"PERSONA_CONFIG": str(cfg)}), mock.patch("sys.stdout", buf):
                rc = remote.main(["--check", "--json"], runner=env)
            self.assertEqual(rc, 0)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["wsl_distro"], "CustomDistro")
            self.assertEqual(data["port"], 19662)
            self.assertEqual(data["private_entry_url"], "https://100.64.0.10:19662")

            # CLI --port overrides config
            buf2 = io.StringIO()
            env2 = FakeWslEnv(serve_state_json={"TCP": {"20662": {"TCPForward": "127.0.0.1:18662"}}})
            with mock.patch("sys.stdout", buf2):
                rc2 = remote.main(["--config", str(cfg), "--port", "20662", "--check", "--json"], runner=env2)
            self.assertEqual(rc2, 0)
            data2 = json.loads(buf2.getvalue())
            self.assertEqual(data2["port"], 20662)

    def test_decode_utf16_wsl_stderr_and_strip_proxy_warning(self) -> None:
        warning = "wsl: 检测到 localhost 代理配置，但未镜像到 WSL。\r\n"
        encoded = warning.encode("utf-16-le")
        decoded = remote.decode_process_bytes(encoded)
        self.assertEqual(remote.strip_wsl_proxy_warning(decoded), "")

        combined = (warning + "Real error message\n").encode("utf-16-le")
        self.assertEqual(remote.strip_wsl_proxy_warning(remote.decode_process_bytes(combined)), "Real error message")

    def test_invalid_port_values_rejected(self) -> None:
        for bad in ("abc", "0", "70000", True, -1):
            with self.assertRaises(ValueError):
                remote.parse_port(bad, "--port", 18662)

    def test_hub_invalid_json_or_ok_false_or_missing_probe_tools(self) -> None:
        for rc, out, err in (
            (0, "not-json", ""),
            (0, json.dumps({"ok": False}), ""),
            (127, "", "neither curl nor python3 is installed"),
        ):
            env = FakeWslEnv(hub_health_rc=rc, hub_health_stdout=out, hub_health_stderr=err)
            report = remote.execute_remote_access(
                runner=env,
                wsl_distro="PersonaHub",
                port=18662,
                target_port=18662,
                health_port=18660,
                check_only=False,
            )
            self.assertFalse(report.ok)
            self.assertFalse(report.hub_healthy)
            self.assertEqual(env.write_commands(), [])

    def test_tailscale_offline_node_and_serve_status_permission_error(self) -> None:
        env_offline = FakeWslEnv(ts_status_stdout=make_ts_status_json(backend_state="Running", online=False))
        rep_offline = remote.execute_remote_access(
            runner=env_offline,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=False,
        )
        self.assertFalse(rep_offline.ok)
        self.assertFalse(rep_offline.tailscale_online)
        self.assertEqual(env_offline.write_commands(), [])

        env_perm = FakeWslEnv(
            serve_json_rc=1,
            serve_json_stderr="Access denied: must be root or Tailscale operator",
        )
        rep_perm = remote.execute_remote_access(
            runner=env_perm,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=True,
        )
        self.assertFalse(rep_perm.ok)
        self.assertEqual(rep_perm.serve_status, "error")
        self.assertIn("permission", rep_perm.message.lower())
        self.assertEqual(env_perm.write_commands(), [])

    def test_wsl_timeout_and_missing_explicit_config_file(self) -> None:
        def timeout_runner(args: list[str], timeout: int = 20) -> remote.CommandResult:
            return remote.CommandResult(returncode=124, stdout="", stderr="Command timed out after 10s")

        rep = remote.execute_remote_access(
            runner=timeout_runner,
            wsl_distro="PersonaHub",
            port=18662,
            target_port=18662,
            health_port=18660,
            check_only=True,
        )
        self.assertFalse(rep.ok)
        self.assertIn("timed out", rep.message.lower())

        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = remote.main(["--config", str(SCRIPT_DIR / "does-not-exist-config.json"), "--check", "--json"])
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(buf.getvalue())["ok"])

    def test_example_config_loads_defaults_in_remote_script(self) -> None:
        env = FakeWslEnv(serve_state_json={"TCP": {"18662": {"TCPForward": "127.0.0.1:18662"}}})
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = remote.main(
                ["--config", str(SCRIPT_DIR / "persona.local.example.json"), "--check", "--json"],
                runner=env,
            )
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["wsl_distro"], "PersonaHub")
        self.assertEqual(data["port"], 18662)
        self.assertEqual(data["target_port"], 18662)
        self.assertEqual(data["health_port"], 18660)


if __name__ == "__main__":
    unittest.main()
