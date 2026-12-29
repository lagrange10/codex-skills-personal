"""Install a separate build and launcher. Never edit the input checkout or launcher."""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REV = "e92774592e0f7502c630040acdf3fe2df6da1872"
HOOK = '''
ADAPTER = ROOT / "brief-adapter"
SETTINGS = ADAPTER / "settings.json"
CONFIG = json.loads(SETTINGS.read_text(encoding="utf-8-sig")) if SETTINGS.exists() else {}
ENABLED = CONFIG.get("enabled") is True
BRAIN_ARGS = [str(ADAPTER / "adapter.py")] if ENABLED else ["-m", "freefall.cli"]
'''


def launcher(text):
    replacements = [
        ("NO_WINDOW = subprocess.CREATE_NO_WINDOW", HOOK + "\nNO_WINDOW = subprocess.CREATE_NO_WINDOW"),
        ('"-m", "freefall.cli", "serve"', '*BRAIN_ARGS, "serve"'),
        ("    client = subprocess.Popen(\n        [str(CLIENT),", '''    env = os.environ.copy()
    binary = CLIENT
    readiness = None
    if ENABLED and app == CONFIG["app"]:
        binary = ADAPTER / "freefall-windows.exe"
        env["FREEFALL_PREFERRED_WINDOW"] = CONFIG["window"]
        if CONFIG.get("window_readiness", {}).get("enabled") is True:
            if str(ADAPTER) not in sys.path:
                sys.path.insert(0, str(ADAPTER))
            from window_readiness import WindowReadiness

            readiness = WindowReadiness(CONFIG)
            window, outcome = readiness.prepare()
    client = subprocess.Popen(
        [str(binary),'''),
        ('"--private", app, "--listen"],', '"--private", app, "--listen"],\n        env=env,'),
        ('        if await attached():\n            target = app\n', '''        if await attached():
            if readiness is not None:
                try:
                    readiness.verify(window)
                except Exception:
                    await disconnect()
                    raise
                target = app
                result = {"target": target, "mode": "background", "scope": "selected application only",
                          "window_readiness": outcome}
                if readiness.app_started:
                    result["application_startup"] = "started_once"
                return result
            target = app
'''),
    ]
    for old, new in replacements:
        if text.count(old) != 1:
            raise ValueError("unsupported launcher or adapter already installed")
        text = text.replace(old, new)
    compile(text, "brief launcher", "exec")
    return text


def build(source):
    rev = subprocess.check_output(["git", "-C", source, "rev-parse", "HEAD"], text=True).strip()
    if rev != REV or '"--listen"' not in (source / "clients/core/src/runner.rs").read_text(encoding="utf-8"):
        raise ValueError("expected a trusted v0.2.0 checkout with the listen patch")
    work = Path(tempfile.mkdtemp(prefix="brief-build-"))
    print("Build location:", work)
    shutil.copytree(source / "clients", work / "clients", ignore=shutil.ignore_patterns("target", ".git"))
    subprocess.run(["git", "apply", "--ignore-space-change", ROOT / "assets/multimonitor.patch"], cwd=work, check=True)
    env = dict(os.environ, CARGO_TARGET_DIR=str(work / "target"))
    subprocess.run(["cargo", "build", "--locked", "--release", "-p", "freefall-windows",
                    "--bin", "freefall-windows"], cwd=work / "clients", env=env, check=True)
    return work / "target/release/freefall-windows.exe"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "enable", "disable"])
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("--launcher", type=Path)
    parser.add_argument("--settings", type=Path)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--source", type=Path)
    source.add_argument("--built-client", type=Path)
    args = parser.parse_args()
    home = args.home.resolve(strict=True)
    dest = home / "brief-adapter"
    path = dest / "settings.json"
    output = home / "brief-mcp.py"
    if args.action == "install":
        if dest.exists() or output.exists():
            parser.error("destination already exists")
        if not (args.launcher and args.settings and (args.source or args.built_client)):
            parser.error("install needs --launcher, --settings and --source or --built-client")
        text = launcher(args.launcher.read_text(encoding="utf-8-sig"))
        cfg = json.loads(args.settings.read_text(encoding="utf-8-sig"))
        if not all(isinstance(cfg.get(k), str) and cfg[k].strip() for k in ("app", "window", "title", "prefix", "zone")):
            parser.error("incomplete settings")
        binary = args.built_client or build(args.source)
        dest.mkdir()
        shutil.copyfile(binary, dest / "freefall-windows.exe")
        shutil.copyfile(ROOT / "scripts/adapter.py", dest / "adapter.py")
        shutil.copyfile(ROOT / "scripts/window_readiness.py", dest / "window_readiness.py")
        output.write_text(text, encoding="utf-8")
        print("Launcher:", output)
    else:
        cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    cfg["enabled"] = args.action != "disable"
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Enabled for new sessions:", cfg["enabled"])


if __name__ == "__main__":
    main()
