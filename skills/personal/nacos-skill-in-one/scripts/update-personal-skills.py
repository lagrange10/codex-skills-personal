import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--codex-skills-root", type=Path)
    args = parser.parse_args()
    repo = args.repo.resolve(strict=True)
    config = json.loads((repo / "nacos.config.json").read_text(encoding="utf-8-sig"))
    source = (repo / config["paths"]["sourceRoot"]).resolve(strict=True)
    configured = config["paths"]["codexSkillsRoot"].replace("%USERPROFILE%", str(Path.home()))
    discovery = (args.codex_skills_root or Path(os.path.expandvars(configured))) / "personal"
    git = shutil.which("git")
    if not git:
        git = next((p for p in [r"E:\Tools\Git\cmd\git.exe", r"C:\Program Files\Git\cmd\git.exe"] if Path(p).is_file()), None)
    if not git:
        raise RuntimeError("找不到 Git")
    env = os.environ.copy()
    env["PATH"] = str(Path(git).parent) + os.pathsep + env.get("PATH", "")
    env["GIT_TERMINAL_PROMPT"] = "0"
    folder = Path(__file__).resolve().parent
    result = subprocess.run([sys.executable, "-X", "utf8", str(folder / "safe-sync.py"), "--repo", str(repo), "--discovery", str(discovery)], env=env, capture_output=True, text=True, encoding="utf-8")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="")
    if result.returncode not in (0, 2):
        return 1
    report = json.loads(result.stdout)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    link_args = [sys.executable, "-X", "utf8", str(folder / "migrate-agent-skills.py"), "--source", str(source), "--canonical-root", str(source), "--destination", str(discovery), "--max-depth", "1"]
    for name in report.get("blocked", {}):
        if not name.startswith("@"):
            link_args.extend(["--exclude", name])
    for options in ([], ["--apply"]):
        link = subprocess.run(link_args + options, env=env, capture_output=True, text=True, encoding="utf-8")
        if link.returncode:
            print(link.stderr or link.stdout, file=sys.stderr)
            return 1
        data = json.loads(link.stdout)
        print(json.dumps(data, ensure_ascii=False, indent=2))
        if data["conflicts"] or data["errors"]:
            result = subprocess.CompletedProcess(result.args, 2)
    if result.returncode == 0:
        check = subprocess.run([sys.executable, "-X", "utf8", str(folder / "manage.py"), "reconcile", "--repo", str(repo), "--codex-skills-root", str(discovery.parent)], env=env)
        if check.returncode:
            return 2
    return result.returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        print(f"同步停止：{exc}", file=sys.stderr)
        sys.exit(1)
