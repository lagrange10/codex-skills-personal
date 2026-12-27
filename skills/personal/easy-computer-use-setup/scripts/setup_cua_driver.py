"""Cross-machine installer, registrar, daemon launcher, and autostart helper for cua-driver on Windows."""
import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

DEFAULT_HOME = r"E:\Apps\cua-driver" if os.path.exists("E:\\") else os.path.join(os.path.expanduser("~"), ".cua-driver")
INSTALL_PS1_URL = "https://raw.githubusercontent.com/trycua/cua/main/libs/cua-driver/scripts/install.ps1"


def driver_exe(home):
    return os.path.join(os.path.abspath(home), "bin", "cua-driver.exe")


def run_ps(command, env=None, timeout=60):
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=merged_env,
        timeout=timeout,
    )


def free_disk_gb(drive_letter):
    path = f"{drive_letter}:\\"
    if not os.path.exists(path):
        return None
    usage = shutil.disk_usage(path)
    return round(usage.free / (1024 ** 3), 1)


def cmd_check(args):
    home = os.path.abspath(args.home)
    exe = driver_exe(home)
    on_path = shutil.which("cua-driver")
    disks = {d: free_disk_gb(d) for d in ["C", "D", "E", "F"] if free_disk_gb(d) is not None}
    report = {
        "os": os.name,
        "python": sys.executable,
        "free_gb_by_drive": disks,
        "target_home": home,
        "target_exe_exists": os.path.exists(exe),
        "cua_driver_on_path": on_path,
        "antigravity_mcp_config": os.path.exists(os.path.join(os.path.expanduser("~"), ".gemini", "config", "mcp_config.json")),
        "codex_cli": shutil.which("codex"),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_install(args):
    if os.name != "nt":
        raise RuntimeError("This installer targets Windows hosts only.")
    home = os.path.abspath(args.home)
    bin_dir = os.path.join(home, "bin")
    os.makedirs(home, exist_ok=True)

    print(f"Downloading official cua-driver installer from {INSTALL_PS1_URL} ...")
    req = urllib.request.Request(INSTALL_PS1_URL, headers={"User-Agent": "easy-computer-use-setup"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        script_bytes = resp.read()
    with tempfile.NamedTemporaryFile(prefix="cua-install-", suffix=".ps1", delete=False) as tf:
        tf.write(script_bytes)
        tmp_ps1 = tf.name

    try:
        env = os.environ.copy()
        env["CUA_DRIVER_RS_HOME"] = home
        env["CUA_DRIVER_RS_INSTALL_DIR"] = bin_dir
        if args.version:
            env["CUA_DRIVER_RS_VERSION"] = args.version
        print(f"Installing cua-driver into {home} ...")
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tmp_ps1],
            env=env,
            timeout=300,
        )
        if res.returncode != 0:
            raise RuntimeError(f"Installer exited with code {res.returncode}")
    finally:
        try:
            os.remove(tmp_ps1)
        except OSError:
            pass

    exe = driver_exe(home)
    if not os.path.exists(exe):
        raise RuntimeError(f"Expected binary not found after install: {exe}")

    if not args.keep_telemetry:
        subprocess.run([exe, "telemetry", "disable"], check=False)

    print("\n=== cua-driver doctor ===")
    doc = subprocess.run([exe, "doctor"])
    return doc.returncode


def cmd_register(args):
    home = os.path.abspath(args.home)
    exe = driver_exe(home)
    if not os.path.exists(exe):
        exe = shutil.which("cua-driver") or exe
    if not os.path.exists(exe):
        raise FileNotFoundError(f"cua-driver binary not found at {exe}. Run 'install' first.")

    mcp_args = ["mcp"]
    if args.mode == "allow-foreground":
        mcp_args.append("--allow-foreground")
    elif args.mode == "foreground":
        mcp_args.append("--foreground")

    exe_fwd = exe.replace("\\", "/")
    snippet = {"command": exe_fwd, "args": mcp_args, "disabled": False}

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
            bak = f"{cfg_path}.bak-cua-{ts}"
            shutil.copy2(cfg_path, bak)
            print(f"Backup saved: {bak}")
        servers[args.name] = snippet
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        print(f"Registered '{args.name}' ({args.mode}) in {cfg_path}")
        print("Start a new Antigravity session to load the MCP tools.")
    elif args.agent == "codex":
        arg_str = " ".join(mcp_args)
        print("Run the following command to register in Codex:")
        print(f'  codex mcp add {args.name} -- "{exe}" {arg_str}')
    else:
        print(json.dumps({"mcpServers": {args.name: snippet}}, ensure_ascii=False, indent=2))
    return 0


def cmd_serve(args):
    exe = driver_exe(args.home)
    if not os.path.exists(exe):
        raise FileNotFoundError(f"Missing {exe}. Run 'install' first.")
    st = subprocess.run([exe, "status"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if st.returncode == 0 and "running" in st.stdout.lower():
        print(st.stdout.strip())
        return 0
    escaped = exe.replace("'", "''")
    ps_cmd = (
        "$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }; "
        f"$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{ CommandLine = '\"{escaped}\" serve'; ProcessStartupInformation = $si }}; "
        "Write-Output ($r.ReturnValue.ToString() + ':' + $r.ProcessId.ToString())"
    )
    sr = run_ps(ps_cmd, timeout=20)
    if sr.returncode != 0 or not sr.stdout.strip().startswith("0:"):
        raise RuntimeError(f"Failed to start hidden daemon: {sr.stdout} {sr.stderr}")
    for _ in range(25):
        time.sleep(0.25)
        st2 = subprocess.run([exe, "status"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if st2.returncode == 0 and "running" in st2.stdout.lower():
            print(st2.stdout.strip())
            return 0
    raise TimeoutError("cua-driver serve did not become ready in time.")


def cmd_autostart(args):
    exe = driver_exe(args.home)
    if not os.path.exists(exe):
        raise FileNotFoundError(f"Missing {exe}. Run 'install' first.")
    if args.enable:
        rc = subprocess.run([exe, "autostart", "enable"]).returncode
        if rc != 0:
            return rc
    elif args.disable:
        rc = subprocess.run([exe, "autostart", "disable"]).returncode
        if rc != 0:
            return rc
    return subprocess.run([exe, "autostart", "status"]).returncode


def main():
    ap = argparse.ArgumentParser(description="Install, register, and manage cua-driver on Windows.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ck = sub.add_parser("check")
    ck.add_argument("--home", default=DEFAULT_HOME)

    ins = sub.add_parser("install")
    ins.add_argument("--home", default=DEFAULT_HOME)
    ins.add_argument("--version", default=None, help="Optional pinned release version.")
    ins.add_argument("--keep-telemetry", action="store_true")

    reg = sub.add_parser("register")
    reg.add_argument("--home", default=DEFAULT_HOME)
    reg.add_argument("--agent", choices=["antigravity", "codex", "print"], default="antigravity")
    reg.add_argument("--name", default="cua-driver")
    reg.add_argument("--mode", choices=["background", "allow-foreground", "foreground"], default="allow-foreground")
    reg.add_argument("--force", action="store_true")

    sv = sub.add_parser("serve")
    sv.add_argument("--home", default=DEFAULT_HOME)

    au = sub.add_parser("autostart")
    au.add_argument("--home", default=DEFAULT_HOME)
    grp = au.add_mutually_exclusive_group()
    grp.add_argument("--enable", action="store_true")
    grp.add_argument("--disable", action="store_true")

    args = ap.parse_args()
    handlers = {
        "check": cmd_check,
        "install": cmd_install,
        "register": cmd_register,
        "serve": cmd_serve,
        "autostart": cmd_autostart,
    }
    sys.exit(handlers[args.cmd](args))


if __name__ == "__main__":
    main()
