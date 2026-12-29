import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request


VERSION = "v0.2.0"
COMMIT = "e92774592e0f7502c630040acdf3fe2df6da1872"
MSI_SHA256 = "2ffaef857ce97a0719af6f79349a1a11cac9f1d2ec482842788fdda46cc37ab4"
MSI_URL = f"https://github.com/walidboulanouar/freefall/releases/download/{VERSION}/Freefall-windows-x64.msi"
REPO_URL = "https://github.com/walidboulanouar/freefall.git"
SKILL = Path(__file__).resolve().parents[1]


def require(name):
    executable = shutil.which(name)
    if not executable:
        raise RuntimeError(f"找不到 {name}；请先安装并加入当前终端的 PATH")
    return executable


def run(args, **kwargs):
    print("执行：", args[0], *args[1:], flush=True)
    subprocess.run(args, check=True, **kwargs)


def install(home):
    git = require("git")
    cargo = require("cargo")
    if home.exists() and any(home.iterdir()):
        raise RuntimeError(f"安装目录不是空目录：{home}；请选择新目录，现有文件未被修改")
    home.mkdir(parents=True, exist_ok=True)
    package = home / "Freefall-windows-x64.msi"
    print(f"下载 Freefall {VERSION} 安装包……", flush=True)
    with urllib.request.urlopen(MSI_URL, timeout=120) as response, package.open("xb") as output:
        shutil.copyfileobj(response, output)
    with package.open("rb") as source_file:
        digest = hashlib.file_digest(source_file, "sha256").hexdigest()
    if digest != MSI_SHA256:
        raise RuntimeError(f"安装包 SHA-256 不匹配：{digest}；已停止安装")
    msi = str(Path(os.environ["SystemRoot"]) / "System32" / "msiexec.exe")
    run([msi, "/a", str(package), "/qn", f"TARGETDIR={home / 'portable'}"], creationflags=subprocess.CREATE_NO_WINDOW)
    python = home / "portable" / "PFiles64" / "Freefall" / "brain" / "python" / "python.exe"
    if not python.is_file():
        raise RuntimeError("安装包解压后找不到 Freefall Python，请检查安装日志")
    source = home / "source"
    run([git, "clone", "--depth", "1", "--branch", VERSION, REPO_URL, str(source)])
    commit = subprocess.check_output([git, "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    if commit != COMMIT:
        raise RuntimeError(f"上游版本与预期不同：{commit}；已停止编译")
    run([git, "-C", str(source), "apply", "--check", str(SKILL / "assets" / "windows-listen.patch")])
    run([git, "-C", str(source), "apply", str(SKILL / "assets" / "windows-listen.patch")])
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(home / "build")
    run([cargo, "build", "--locked", "--release", "-p", "freefall-windows", "--bin", "freefall-windows"],
        cwd=source / "clients", env=env)
    executable = home / "build" / "release" / "freefall-windows.exe"
    if not executable.is_file():
        raise RuntimeError("编译结束后找不到 Windows 客户端")
    print(f"安装完成：{home}\n下一步可运行 register 注册 Codex MCP。")


def register(home):
    codex = require("codex")
    python = home / "portable" / "PFiles64" / "Freefall" / "brain" / "python" / "python.exe"
    client = home / "build" / "release" / "freefall-windows.exe"
    if not python.is_file() or not client.is_file():
        raise RuntimeError(f"安装不完整：{home}；请先执行 install")
    existing = subprocess.run([codex, "mcp", "get", "freefall"], capture_output=True, text=True)
    if existing.returncode == 0:
        raise RuntimeError("Codex 已存在 freefall MCP 配置；为避免覆盖已有配置，未作更改")
    run([codex, "mcp", "add", "freefall", "--", str(python), "-B", str(SKILL / "scripts" / "freefall_mcp.py"), "--home", str(home)])
    run([codex, "mcp", "get", "freefall"])
    print("请新建 Codex 会话以加载 MCP。")


def main():
    parser = argparse.ArgumentParser(description="安装 Freefall Windows MCP，并按需注册到 Codex")
    parser.add_argument("action", choices=("install", "register"))
    parser.add_argument("--home", required=True, type=Path, help="此工具专用的安装目录")
    args = parser.parse_args()
    if sys.platform != "win32":
        raise RuntimeError("此安装器需要 Windows，不支持在 WSL 内安装 Windows 客户端")
    home = args.home.expanduser().resolve()
    if args.action == "install":
        install(home)
    else:
        register(home)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        print(f"失败：{exc}", file=sys.stderr)
        sys.exit(1)
