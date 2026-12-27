"""Cross-machine installer, launcher, MCP registrar, and verifier for Windows Sandbox Desktop 2."""
import argparse
import ctypes
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import xml.sax.saxutils as saxutils
import zipfile

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS_DIR = os.path.join(SKILL_DIR, "assets")

DEFAULT_HOME = r"E:\Apps\sandbox-desktop2" if os.path.exists("E:\\") else os.path.join(os.path.expanduser("~"), "sandbox-desktop2")
DEFAULT_TAG = "v0.5.2"
DEFAULT_PORT = 19421
ARCHIVE_NAME = "deskdive-x86_64-pc-windows-msvc.zip"
OFFICIAL_BASE = "https://github.com/lymvista/DeskDive/releases/download"
VC_DLLS = ["vcruntime140.dll", "vcruntime140_1.dll"]


def run_ps(command, timeout=20):
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return res.returncode, res.stdout.strip(), res.stderr.strip()


def host_foreground():
    u = ctypes.windll.user32
    hwnd = u.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(512)
    u.GetWindowTextW(hwnd, buf, 512)
    return {"hwnd": hwnd, "title": buf.value}


def check_env():
    if os.name != "nt":
        raise RuntimeError("This skill only supports Windows hosts.")
    rc, os_out, _ = run_ps(
        "(Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber) | ConvertTo-Json -Compress"
    )
    os_info = json.loads(os_out) if rc == 0 and os_out else {}
    rc2, cs_out, _ = run_ps(
        "$c = Get-CimInstance Win32_ComputerSystem; "
        "[pscustomobject]@{ram_gb=[math]::Round($c.TotalPhysicalMemory/1GB,1);hypervisor=$c.HypervisorPresent} | ConvertTo-Json -Compress"
    )
    cs_info = json.loads(cs_out) if rc2 == 0 and cs_out else {}

    sbx_exe = r"C:\Windows\System32\WindowsSandbox.exe"
    sys32 = r"C:\Windows\System32"
    vc_status = {d: os.path.exists(os.path.join(sys32, d)) for d in VC_DLLS}
    report = {
        "os": os_info,
        "hardware": cs_info,
        "python": sys.executable,
        "python_version": sys.version.split()[0],
        "windows_sandbox_exe": os.path.exists(sbx_exe),
        "host_vc_dlls": vc_status,
        "antigravity_mcp_config": os.path.exists(os.path.join(os.path.expanduser("~"), ".gemini", "config", "mcp_config.json")),
        "codex_cli": shutil.which("codex"),
        "agy_cli": shutil.which("agy"),
    }
    return report


def cmd_check(_args):
    rep = check_env()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    missing = []
    if not rep["windows_sandbox_exe"]:
        missing.append("WindowsSandbox.exe not found (enable 'Windows Sandbox' in Windows Features on Pro/Enterprise, then reboot).")
    if not rep["hardware"].get("hypervisor"):
        missing.append("HypervisorPresent is not True (enable hardware virtualization in BIOS/UEFI and Windows Hypervisor).")
    if not rep["host_vc_dlls"].get("vcruntime140.dll"):
        missing.append("Host System32 is missing vcruntime140.dll (install Microsoft Visual C++ 2015-2022 Redistributable x64).")
    if missing:
        print("\nBLOCKERS:")
        for m in missing:
            print("  -", m)
        return 1
    print("\nREADY: host meets Windows Sandbox Desktop 2 prerequisites.")
    return 0


def download_bytes(url, timeout=180):
    req = urllib.request.Request(url, headers={"User-Agent": "sandbox-desktop2-installer"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_expected_sha(sums_text, target_name):
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and os.path.basename(parts[-1].lstrip("*")) == target_name:
            return parts[0].lower()
    raise RuntimeError(f"{target_name} not found in SHA256SUMS")


def write_wsb(home, memory_mb, port, review_policy, extra_maps, read_only_bin, isolated):
    bin_dir = os.path.join(home, "bin")
    ipc_dir = os.path.join(home, "ipc")
    networking = "Disable" if isolated else "Enable"
    clip = "Disable" if isolated else "Enable"
    audio = "Disable" if isolated else "Enable"
    video = "Disable" if isolated else "Enable"
    printer = "Disable" if isolated else "Enable"

    folders = [
        (bin_dir, r"C:\sandbox-bin", "true" if read_only_bin else "false"),
        (ipc_dir, r"C:\sandbox-ipc", "false"),
    ]
    for spec in extra_maps:
        parts = spec.split(":")
        # Allow Windows drive letter like F:\path:C:\dest:rw
        if len(spec) >= 3 and spec[1] == ":":
            # Re-parse carefully from right side
            rest = spec
            mode = "rw"
            if rest.endswith(":ro") or rest.endswith(":rw"):
                mode = rest[-2:]
                rest = rest[:-3]
            idx = rest.rfind(":C:\\")
            if idx == -1:
                idx = rest.rfind(":c:\\")
            if idx == -1:
                raise ValueError(f"Invalid --map value '{spec}'. Use HOST_DIR:C:\\SANDBOX_DIR[:ro|rw]")
            host_dir = rest[:idx]
            sbx_dir = rest[idx + 1:]
        else:
            raise ValueError(f"Invalid --map value '{spec}'. Use HOST_DIR:C:\\SANDBOX_DIR[:ro|rw]")
        if not os.path.isdir(host_dir):
            raise FileNotFoundError(f"Mapped host directory does not exist: {host_dir}")
        folders.append((os.path.abspath(host_dir), sbx_dir, "true" if mode == "ro" else "false"))

    xml_folders = []
    for h, s, ro in folders:
        xml_folders.append(
            "    <MappedFolder>\n"
            f"      <HostFolder>{saxutils.escape(h)}</HostFolder>\n"
            f"      <SandboxFolder>{saxutils.escape(s)}</SandboxFolder>\n"
            f"      <ReadOnly>{ro}</ReadOnly>\n"
            "    </MappedFolder>"
        )
    cmd = (
        f"powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized "
        f"-File C:\\sandbox-bin\\tcp_bridge.ps1 -Port {int(port)} -ReviewPolicy {review_policy}"
    )
    wsb = (
        "<Configuration>\n"
        "  <VGpu>Enable</VGpu>\n"
        f"  <Networking>{networking}</Networking>\n"
        f"  <MemoryInMB>{int(memory_mb)}</MemoryInMB>\n"
        f"  <ClipboardRedirection>{clip}</ClipboardRedirection>\n"
        f"  <PrinterRedirection>{printer}</PrinterRedirection>\n"
        f"  <AudioInput>{audio}</AudioInput>\n"
        f"  <VideoInput>{video}</VideoInput>\n"
        "  <MappedFolders>\n"
        + "\n".join(xml_folders)
        + "\n  </MappedFolders>\n"
        "  <LogonCommand>\n"
        f"    <Command>{saxutils.escape(cmd)}</Command>\n"
        "  </LogonCommand>\n"
        "</Configuration>\n"
    )
    wsb_path = os.path.join(home, "desktop2.wsb")
    with open(wsb_path, "w", encoding="utf-8") as f:
        f.write(wsb)
    return wsb_path


def probe_tools_schema(deskdive_exe, out_path):
    proc = subprocess.Popen(
        [deskdive_exe, "mcp", "--headless", "--review-policy", "standard"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        def rpc(obj):
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()

        rpc({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "installer", "version": "1.0"}},
        })
        init = json.loads(proc.stdout.readline())
        if "error" in init:
            raise RuntimeError(f"DeskDive init error: {init}")
        rpc({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tl = json.loads(proc.stdout.readline())
        tools = tl["result"]["tools"]
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(tools, f, ensure_ascii=False, indent=2)
        return len(tools), init["result"]["serverInfo"]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


def cmd_install(args):
    rep = check_env()
    if not rep["windows_sandbox_exe"]:
        raise RuntimeError("WindowsSandbox.exe not found. Run 'check' for details.")
    if not rep["host_vc_dlls"].get("vcruntime140.dll"):
        raise RuntimeError("Host is missing vcruntime140.dll. Install VC++ 2015-2022 Redistributable x64 first.")

    home = os.path.abspath(args.home)
    bin_dir = os.path.join(home, "bin")
    ipc_dir = os.path.join(home, "ipc")
    dl_dir = os.path.join(home, "downloads")
    if os.path.exists(home) and os.listdir(home) and not args.force:
        raise RuntimeError(f"Target directory is not empty: {home} (pass --force to overwrite).")
    for d in (bin_dir, ipc_dir, os.path.join(ipc_dir, "shots"), dl_dir):
        os.makedirs(d, exist_ok=True)

    tag = args.tag
    sums_url = f"{OFFICIAL_BASE}/{tag}/SHA256SUMS"
    zip_url = f"{OFFICIAL_BASE}/{tag}/{ARCHIVE_NAME}"
    print(f"Downloading SHA256SUMS from {sums_url} ...")
    sums_text = download_bytes(sums_url, timeout=60).decode("utf-8", errors="replace")
    expected_sha = parse_expected_sha(sums_text, ARCHIVE_NAME)

    print(f"Downloading {ARCHIVE_NAME} ({tag}) ...")
    zip_bytes = download_bytes(zip_url, timeout=240)
    actual_sha = hashlib.sha256(zip_bytes).hexdigest().lower()
    if actual_sha != expected_sha:
        raise RuntimeError(f"SHA-256 mismatch! expected={expected_sha} actual={actual_sha}")
    print(f"SHA-256 VERIFIED: {actual_sha} ({len(zip_bytes)/1024/1024:.2f} MiB)")

    zip_path = os.path.join(dl_dir, f"{tag}-{ARCHIVE_NAME}")
    with open(zip_path, "wb") as f:
        f.write(zip_bytes)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(bin_dir)

    exe_path = os.path.join(bin_dir, "deskdive.exe")
    if not os.path.exists(exe_path):
        raise RuntimeError("Extracted archive did not contain deskdive.exe")

    # Clean Windows Sandbox images omit vcruntime140.dll; bundle app-local copies from host System32.
    copied_dlls = []
    for dll in VC_DLLS:
        src = os.path.join(r"C:\Windows\System32", dll)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(bin_dir, dll))
            copied_dlls.append(dll)
    print(f"Bundled app-local VC runtime DLLs: {copied_dlls}")

    # Copy bridge and host scripts from skill assets
    shutil.copy2(os.path.join(ASSETS_DIR, "tcp_bridge.ps1"), os.path.join(bin_dir, "tcp_bridge.ps1"))
    shutil.copy2(os.path.join(ASSETS_DIR, "host_tcp_client.py"), os.path.join(home, "host_tcp_client.py"))
    shutil.copy2(os.path.join(ASSETS_DIR, "sandbox_mcp_server.py"), os.path.join(home, "sandbox_mcp_server.py"))

    # Cache live DeskDive MCP tool schema
    schema_path = os.path.join(bin_dir, "deskdive_tools_schema.json")
    count, server_info = probe_tools_schema(exe_path, schema_path)
    print(f"Cached DeskDive MCP schema: {count} tools ({server_info})")

    wsb_path = write_wsb(
        home=home,
        memory_mb=args.memory_mb,
        port=args.port,
        review_policy=args.review_policy,
        extra_maps=args.map,
        read_only_bin=args.read_only_bin,
        isolated=args.isolated,
    )
    print(f"Wrote Sandbox config: {wsb_path}")
    if args.isolated:
        print("NOTE: --isolated sets <Networking>Disable</Networking>, which blocks host-to-sandbox TCP. Remove --isolated when you want the fast TCP bridge.")
    return 0


def cmd_register(args):
    home = os.path.abspath(args.home)
    server_script = os.path.join(home, "sandbox_mcp_server.py")
    if not os.path.exists(server_script):
        raise FileNotFoundError(f"Missing {server_script}. Run 'install' first.")

    python_exe = os.path.abspath(args.python or sys.executable)
    snippet = {
        "command": python_exe,
        "args": ["-u", server_script],
        "disabled": False,
    }

    if args.agent == "antigravity":
        cfg_path = os.path.join(os.path.expanduser("~"), ".gemini", "config", "mcp_config.json")
        if os.path.exists(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        else:
            os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
            cfg = {"mcpServers": {}}
        servers = cfg.setdefault("mcpServers", {})
        if args.name in servers and not args.force:
            print(f"SKIP: '{args.name}' already exists in {cfg_path} (pass --force to overwrite).")
            return 0
        if os.path.exists(cfg_path):
            ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            bak = f"{cfg_path}.bak-desktop2-{ts}"
            shutil.copy2(cfg_path, bak)
            print(f"Backup saved: {bak}")
        servers[args.name] = snippet
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        print(f"Registered '{args.name}' in {cfg_path}")
        print("Start a new Antigravity session to load the new MCP tools.")
    elif args.agent == "codex":
        print("Run the following command to register in Codex:")
        print(f'  codex mcp add {args.name} -- "{python_exe}" -u "{server_script}"')
    else:
        print(json.dumps({"mcpServers": {args.name: snippet}}, ensure_ascii=False, indent=2))
    return 0


def cmd_start(args):
    home = os.path.abspath(args.home)
    wsb_path = os.path.join(home, "desktop2.wsb")
    ep_path = os.path.join(home, "ipc", "tcp_endpoint.json")
    if not os.path.exists(wsb_path):
        raise FileNotFoundError(f"Missing {wsb_path}. Run 'install' first.")
    if os.path.exists(ep_path):
        os.remove(ep_path)

    # Use WMI Win32_Process.Create so Windows Sandbox runs detached from the caller's job object.
    sbx_cmd = f'"C:\\Windows\\System32\\WindowsSandbox.exe" "{wsb_path}"'
    ps_cmd = (
        f"$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{ CommandLine = '{sbx_cmd}' }}; "
        "Write-Output ($r.ReturnValue.ToString() + ':' + $r.ProcessId.ToString())"
    )
    rc, out, err = run_ps(ps_cmd, timeout=20)
    if rc != 0 or not out.startswith("0:"):
        raise RuntimeError(f"Failed to launch Windows Sandbox via WMI: rc={rc} out={out} err={err}")
    print(f"Launched Windows Sandbox detached (pid={out.split(':',1)[1]}). Waiting for TCP endpoint...")

    t0 = time.time()
    while time.time() - t0 < args.timeout:
        if os.path.exists(ep_path):
            with open(ep_path, "r", encoding="utf-8-sig") as f:
                ep = json.load(f)
            print(f"READY in {time.time()-t0:.1f}s: {json.dumps(ep, ensure_ascii=False)}")
            return 0
        time.sleep(0.5)
    raise TimeoutError(f"Timed out after {args.timeout}s waiting for {ep_path}. Check ipc/tcp-bridge.log.")


def cmd_verify(args):
    home = os.path.abspath(args.home)
    sys.path.insert(0, home)
    from host_tcp_client import Desktop2TcpClient, save_images

    fg_before = host_foreground()
    cli = Desktop2TcpClient(os.path.join(home, "ipc", "tcp_endpoint.json"), timeout=20.0)
    t0 = time.perf_counter()
    ack = cli.connect()
    conn_ms = (time.perf_counter() - t0) * 1000

    pings = []
    for _ in range(3):
        tp = time.perf_counter()
        cli.rpc("__bridge_ping")
        pings.append(round((time.perf_counter() - tp) * 1000, 2))

    to = time.perf_counter()
    obs = cli.call_tool("desktop_observe", {"include_image": True, "max_size": [1280, 720]})
    obs_ms = round((time.perf_counter() - to) * 1000, 1)
    imgs = save_images(obs, "verify")
    fg_after = host_foreground()
    cli.close()

    result = {
        "ack": ack,
        "connect_ms": round(conn_ms, 1),
        "ping_ms": pings,
        "observe_ms": obs_ms,
        "saved_images": imgs,
        "host_foreground_before": fg_before,
        "host_foreground_after": fg_after,
        "focus_unchanged": fg_before["hwnd"] == fg_after["hwnd"],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_stop(_args):
    rc, out, err = run_ps(
        "Get-Process WindowsSandboxRemoteSession, WindowsSandboxClient, WindowsSandbox -ErrorAction SilentlyContinue | Stop-Process -Force; 'STOPPED'"
    )
    print(out or err)
    return 0 if rc == 0 else 1


def main():
    ap = argparse.ArgumentParser(description="Set up and verify Windows Sandbox Desktop 2 + DeskDive TCP MCP.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="Check host prerequisites (Win11 Pro/Enterprise, Hypervisor, Sandbox, VC runtime).")

    ins = sub.add_parser("install", help="Download SHA256-verified DeskDive, bundle VC runtime, and generate bridge + desktop2.wsb.")
    ins.add_argument("--home", default=DEFAULT_HOME)
    ins.add_argument("--tag", default=DEFAULT_TAG, help="Official DeskDive release tag (default: v0.5.2).")
    ins.add_argument("--memory-mb", type=int, default=4096)
    ins.add_argument("--port", type=int, default=DEFAULT_PORT)
    ins.add_argument("--review-policy", choices=["standard", "reduced", "unattended"], default="unattended")
    ins.add_argument("--map", action="append", default=[], help="Extra MappedFolder HOST_DIR:C:\\SANDBOX_DIR[:ro|rw]")
    ins.add_argument("--read-only-bin", action="store_true", help="Mount C:\\sandbox-bin as read-only inside Sandbox.")
    ins.add_argument("--isolated", action="store_true", help="Disable networking/clipboard/audio/printer (blocks TCP bridge).")
    ins.add_argument("--force", action="store_true")

    reg = sub.add_parser("register", help="Register sandbox-desktop2 MCP server (non-destructive with backup).")
    reg.add_argument("--home", default=DEFAULT_HOME)
    reg.add_argument("--agent", choices=["antigravity", "codex", "print"], default="antigravity")
    reg.add_argument("--name", default="sandbox-desktop2")
    reg.add_argument("--python", default=None)
    reg.add_argument("--force", action="store_true")

    st = sub.add_parser("start", help="Launch desktop2.wsb detached in a visible window and wait for TCP endpoint.")
    st.add_argument("--home", default=DEFAULT_HOME)
    st.add_argument("--timeout", type=int, default=120)

    vf = sub.add_parser("verify", help="Benchmark TCP ping, desktop_observe capture, and check host focus unchanged.")
    vf.add_argument("--home", default=DEFAULT_HOME)

    sub.add_parser("stop", help="Stop running Windows Sandbox processes.")

    args = ap.parse_args()
    handlers = {
        "check": cmd_check,
        "install": cmd_install,
        "register": cmd_register,
        "start": cmd_start,
        "verify": cmd_verify,
        "stop": cmd_stop,
    }
    sys.exit(handlers[args.cmd](args))


if __name__ == "__main__":
    main()
