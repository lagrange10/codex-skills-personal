import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def config(repo):
    return json.loads((repo / "nacos.config.json").read_text(encoding="utf-8-sig"))


def resolve(repo, value):
    value = os.path.expandvars(value.replace("%USERPROFILE%", str(Path.home())))
    path = Path(value)
    return path if path.is_absolute() else repo / path


def git():
    exe = shutil.which("git")
    if not exe:
        exe = next((p for p in [r"E:\Tools\Git\cmd\git.exe", r"C:\Program Files\Git\cmd\git.exe"] if Path(p).is_file()), None)
    if not exe:
        raise RuntimeError("找不到 Git")
    return exe


def run(*args, cwd=None, timeout=None):
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(args, cwd=cwd, env=env, check=True, timeout=timeout, capture_output=True, text=True, encoding="utf-8", errors="replace")


def junction(destination, source):
    spec = importlib.util.spec_from_file_location("skill_migration", HERE / "migrate-agent-skills.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.make_junction(destination, source)


def paths(repo):
    c = config(repo)
    return (resolve(repo, c["paths"]["sourceRoot"]),
            resolve(repo, c["paths"]["codexSkillsRoot"]) / "personal",
            resolve(repo, c["paths"]["backupRoot"]))


def valid_name(name):
    if not NAME.fullmatch(name):
        raise RuntimeError(f"非法 Skill 名称：{name}")


def is_link(path):
    return path.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(path))


def probe(args):
    start = time.monotonic()
    try:
        run(git(), "ls-remote", "--heads", args.url, timeout=args.timeout)
        status = "reachable"
    except subprocess.TimeoutExpired:
        status = "timeout"
    except subprocess.CalledProcessError:
        status = "unreachable"
    print(json.dumps({"reachable": status == "reachable", "status": status,
                      "elapsed_ms": round((time.monotonic() - start) * 1000)}, ensure_ascii=False))
    return 0 if status == "reachable" else 2


def bootstrap(args):
    root = args.repo.resolve()
    if args.create and not args.github_name:
        raise RuntimeError("创建仓库时必须提供 --github-name")
    if args.url and not args.offline:
        if probe(argparse.Namespace(url=args.url, timeout=args.timeout)):
            return 2
        if (root / ".git").exists():
            raise RuntimeError("已有仓库请使用 sync，初始化不会覆盖或直接 pull")
        root.parent.mkdir(parents=True, exist_ok=True)
        run(git(), "clone", "--branch", args.branch, args.url, str(root))
    else:
        root.mkdir(parents=True, exist_ok=True)
        if not (root / ".git").exists():
            run(git(), "-C", str(root), "init", "-b", args.branch)
        if args.create:
            gh = shutil.which("gh")
            if not gh:
                raise RuntimeError("未找到 gh，请先创建仓库后提供地址")
            run(gh, "repo", "create", args.github_name, "--" + args.visibility, "--source", str(root), "--remote", "origin", "--push")
    (root / "skills" / "personal").mkdir(parents=True, exist_ok=True)
    target = root / "nacos.config.json"
    if not target.exists():
        data = {"repository": {"url": args.url, "branch": args.branch, "visibility": args.visibility,
                               "status": "pending" if args.offline else "verified" if args.url else "not-configured"},
                "paths": {"sourceRoot": "skills/personal", "codexSkillsRoot": "%USERPROFILE%/.codex/skills",
                          "backupRoot": "%USERPROFILE%/.codex/skill-link-backups"}, "linkType": "junction"}
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"仓库已准备：{root}")
    return 0


def validate(args):
    source, discovery, _ = paths(args.repo)
    if args.codex_skills_root:
        discovery = args.codex_skills_root / "personal"
    manifest = json.loads((args.repo / "skill-links.json").read_text(encoding="utf-8-sig"))
    issues = []
    for item in source.iterdir():
        if item.is_dir():
            entry = discovery / item.name
            if not is_link(entry) or entry.resolve() != item.resolve():
                issues.append(f"缺失或不匹配的链接：{entry}")
    if discovery.exists():
        for item in discovery.iterdir():
            if item.is_dir() and not (source / item.name).is_dir() and item.name not in manifest.get("localOnlySkills", []):
                issues.append(f"未登记的本地 Skill：{item}")
    for value in manifest.get("legacyPaths", []):
        old = resolve(args.repo, value)
        if os.path.lexists(old):
            issues.append(f"旧入口仍存在：{old}")
    print(json.dumps({"status": "failed" if issues else "ok", "issues": issues}, ensure_ascii=False, indent=2))
    return 1 if issues else 0


def reconcile(args):
    source, discovery, _ = paths(args.repo)
    if args.codex_skills_root:
        discovery = args.codex_skills_root / "personal"
    manifest_path = args.repo / "skill-links.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    existing = {p.name for p in source.iterdir() if p.is_dir()}
    legacy = {resolve(args.repo, p).absolute() for p in manifest.get("legacyPaths", [])}
    local_only = sorted(p.name for p in discovery.iterdir() if p.is_dir() and p.name not in existing and p.absolute() not in legacy) if discovery.exists() else []
    if local_only != manifest.get("localOnlySkills", []):
        status = run(git(), "-C", str(args.repo), "status", "--porcelain", "--", "skill-links.json").stdout
        if status.strip():
            raise RuntimeError("skill-links.json 有本地改动，不自动覆盖")
        manifest["localOnlySkills"] = local_only
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已更新本地清单：{manifest_path}")
    return validate(args)


def rename(args):
    valid_name(args.old); valid_name(args.new)
    if args.old == args.new:
        raise RuntimeError("新旧名称相同")
    source, discovery, backup = paths(args.repo)
    old, new = source / args.old, source / args.new
    old_link, new_link = discovery / args.old, discovery / args.new
    if not old.is_dir() or is_link(old) or os.path.lexists(new) or os.path.lexists(new_link):
        raise RuntimeError("源不存在、源为链接或新名称冲突")
    if os.path.lexists(old_link) and (not is_link(old_link) or old_link.resolve() != old.resolve()):
        raise RuntimeError("旧发现入口不匹配，保留原状")
    skill = old / "SKILL.md"
    text = skill.read_bytes().decode("utf-8")
    replaced, count = re.subn(r"(?m)^name:[ \t]*" + re.escape(args.old) + r"[ \t]*\r?$", "name: " + args.new, text, count=1)
    if count != 1:
        raise RuntimeError("Skill 名称与目录不一致")
    if os.path.lexists(old_link):
        backup.mkdir(parents=True, exist_ok=True)
        backup_link = backup / f"{args.old}-{time.time_ns()}"
        old_link.rename(backup_link)
        print(f"旧入口备份：{backup_link}")
    old.rename(new)
    (new / "SKILL.md").write_bytes(replaced.encode("utf-8"))
    discovery.mkdir(parents=True, exist_ok=True)
    junction(new_link, new)
    print(f"已改名：{old} -> {new}")
    return 0


def delete(args):
    valid_name(args.name)
    source, discovery, backup = paths(args.repo)
    root = source / args.name
    local_only = False
    if not root.is_dir() and args.allow_local_only:
        root = discovery / args.name
        local_only = True
    if not root.is_dir() or is_link(root):
        raise RuntimeError("未找到普通 Skill 源目录；不处理链接")
    roots = [discovery, Path.home() / ".agents/skills", Path.home() / ".claude/skills", Path.home() / ".cursor/skills"]
    links = []
    for directory in roots:
        entry = directory / args.name
        if entry == root:
            continue
        if os.path.lexists(entry) and is_link(entry) and entry.resolve() == root.resolve():
            links.append(entry)
        elif os.path.lexists(entry):
            print(f"保留不匹配的入口：{entry}")
    backup_path = backup / f"{args.name}-{time.time_ns()}"
    print(json.dumps({"source": str(root), "backup": str(backup_path), "links": list(map(str, links)), "apply": args.apply}, ensure_ascii=False, indent=2))
    if not args.apply:
        return 0
    manifest_path = args.repo / "skill-links.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if not local_only:
        status = run(git(), "-C", str(args.repo), "status", "--porcelain", "--", str(root)).stdout
        if status.strip():
            raise RuntimeError("目标 Skill 有本地改动，停止删除")
    if any(is_link(item) for item in root.rglob("*")):
        raise RuntimeError("源包含链接，停止删除以避免跨目录操作")
    backup.mkdir(parents=True, exist_ok=True)
    shutil.copytree(root, backup_path)
    def hashes(folder):
        return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*") if p.is_file()}
    if not (backup_path / "SKILL.md").is_file() or hashes(root) != hashes(backup_path):
        raise RuntimeError("备份校验失败；未删除源")
    for entry in links:
        if not is_link(entry) or entry.resolve() != root.resolve():
            raise RuntimeError(f"入口发生变化：{entry}")
        entry.rmdir() if os.name == "nt" else entry.unlink()
    shutil.rmtree(root)
    if args.name in manifest.get("localOnlySkills", []):
        manifest["localOnlySkills"].remove(args.name)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("删除完成")
    return 0


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("probe"); p.add_argument("--url", required=True); p.add_argument("--timeout", type=int, default=8); p.set_defaults(fn=probe)
    p = sub.add_parser("bootstrap"); p.add_argument("--repo", type=Path, required=True); p.add_argument("--url", default=""); p.add_argument("--branch", default="main"); p.add_argument("--visibility", choices=["private", "public"], default="private"); p.add_argument("--offline", action="store_true"); p.add_argument("--create", action="store_true"); p.add_argument("--github-name"); p.add_argument("--timeout", type=int, default=8); p.set_defaults(fn=bootstrap)
    p = sub.add_parser("validate"); p.add_argument("--repo", type=Path, required=True); p.add_argument("--codex-skills-root", type=Path); p.set_defaults(fn=validate)
    p = sub.add_parser("reconcile"); p.add_argument("--repo", type=Path, required=True); p.add_argument("--codex-skills-root", type=Path); p.set_defaults(fn=reconcile)
    p = sub.add_parser("rename"); p.add_argument("old"); p.add_argument("new"); p.add_argument("--repo", type=Path, required=True); p.set_defaults(fn=rename)
    p = sub.add_parser("delete"); p.add_argument("name"); p.add_argument("--repo", type=Path, required=True); p.add_argument("--apply", action="store_true"); p.add_argument("--allow-local-only", action="store_true"); p.set_defaults(fn=delete)
    args = parser.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"操作停止：{exc}", file=sys.stderr)
        sys.exit(1)
