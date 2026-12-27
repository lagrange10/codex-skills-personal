"""Read-only detector showing which easy-computer-use-setup subplans are installed and registered on this host."""
import json
import os
import shutil


def load_antigravity_mcp():
    cfg_path = os.path.join(os.path.expanduser("~"), ".gemini", "config", "mcp_config.json")
    if not os.path.exists(cfg_path):
        return {}
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            return (json.load(f) or {}).get("mcpServers") or {}
    except Exception:
        return {}


def main():
    servers = load_antigravity_mcp()
    cua_entry = servers.get("cua-driver")
    cua_cmd = (cua_entry or {}).get("command")
    cua_bin = shutil.which("cua-driver") or (cua_cmd if cua_cmd and os.path.exists(cua_cmd) else None)
    if not cua_bin:
        for cand in [r"E:\Apps\cua-driver\bin\cua-driver.exe", os.path.expandvars(r"%LOCALAPPDATA%\Programs\Cua\cua-driver\bin\cua-driver.exe")]:
            if os.path.exists(cand):
                cua_bin = cand
                break

    sbx_entry = servers.get("sandbox-desktop2")
    sbx_script = None
    if sbx_entry:
        for a in sbx_entry.get("args") or []:
            if str(a).endswith("sandbox_mcp_server.py") and os.path.exists(a):
                sbx_script = a
                break
    sbx_home = os.path.dirname(sbx_script) if sbx_script else None
    if not sbx_home:
        for cand in [r"E:\Apps\sandbox-desktop2", os.path.join(os.path.expanduser("~"), "sandbox-desktop2")]:
            if os.path.exists(os.path.join(cand, "desktop2.wsb")):
                sbx_home = cand
                break

    ff_registered = "freefall" in servers
    ff_codex_cfg = os.path.join(os.path.expanduser("~"), ".codex", "config.toml")
    ff_in_codex = False
    if os.path.exists(ff_codex_cfg):
        try:
            txt = open(ff_codex_cfg, "r", encoding="utf-8", errors="replace").read()
            ff_in_codex = "[mcp_servers.freefall]" in txt
        except Exception:
            pass

    report = {
        "cua-driver": {
            "installed": bool(cua_bin),
            "binary": cua_bin,
            "antigravity_mcp": bool(cua_entry),
            "antigravity_args": (cua_entry or {}).get("args") if cua_entry else None,
        },
        "sandbox-desktop2": {
            "installed": bool(sbx_home and os.path.exists(os.path.join(sbx_home, "desktop2.wsb"))),
            "home": sbx_home,
            "endpoint_ready": bool(sbx_home and os.path.exists(os.path.join(sbx_home, "ipc", "tcp_endpoint.json"))),
            "antigravity_mcp": bool(sbx_entry),
            "windows_sandbox_available": os.path.exists(r"C:\Windows\System32\WindowsSandbox.exe"),
        },
        "freefall-windows-mcp": {
            "antigravity_mcp": ff_registered,
            "codex_mcp": ff_in_codex,
            "binary_on_path": shutil.which("freefall"),
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
