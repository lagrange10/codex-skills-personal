import argparse
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys


def git(repo, *args, check=True):
    result = subprocess.run(["git", "-C", str(repo), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip())
    return result


def names(data):
    return [item.decode("utf-8", "surrogateescape") for item in data.split(b"\0") if item]


def has_link(path, root):
    while path != root:
        if path.exists() or path.is_symlink():
            stat = path.lstat()
            if path.is_symlink() or getattr(stat, "st_file_attributes", 0) & 0x400:
                return True
        path = path.parent
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--discovery", required=True, type=Path)
    args = parser.parse_args()
    repo = args.repo.resolve(strict=True)
    config = json.loads((repo / "nacos.config.json").read_text(encoding="utf-8-sig"))
    source = PurePosixPath(config["paths"]["sourceRoot"].replace("\\", "/"))
    if source.is_absolute() or ".." in source.parts:
        raise RuntimeError("sourceRoot must be a path inside the repository")
    branch = config["repository"]["branch"]
    if git(repo, "check-ref-format", "--branch", branch, check=False).returncode:
        raise RuntimeError("Invalid configured branch")
    if git(repo, "branch", "--show-current").stdout.decode().strip() != branch:
        raise RuntimeError("Current branch does not match the configured branch")
    git(repo, "fetch", "--no-tags", "origin", branch)
    target = git(repo, "rev-parse", "FETCH_HEAD").stdout.decode().strip()
    if git(repo, "merge-base", "--is-ancestor", "HEAD", target, check=False).returncode:
        raise RuntimeError("Local and remote history diverged; no files were changed")
    if git(repo, "diff", "--name-only", "--diff-filter=U", "-z").stdout:
        raise RuntimeError("Unresolved Git merge entries exist; no files were changed")
    changes = names(git(repo, "diff", "--name-status", "-z", "--no-renames", "HEAD", target).stdout)
    dirty = set(names(git(repo, "diff", "--name-only", "-z", "--no-renames").stdout))
    staged = set(names(git(repo, "diff", "--cached", "--name-only", "-z", "--no-renames").stdout))
    untracked = set(names(git(repo, "ls-files", "--others", "--exclude-standard", "-z").stdout))
    pairs = list(zip(changes[0::2], changes[1::2]))
    groups = {}
    blocked = {}
    materialized = []
    for status, path in pairs:
        relative = PurePosixPath(path)
        if relative.parts[:len(source.parts)] != source.parts or len(relative.parts) <= len(source.parts) + 1:
            skill = "@shared"
        else:
            skill = relative.parts[len(source.parts)]
        groups.setdefault(skill, []).append((status, path))
    for skill, entries in groups.items():
        prefix = source.as_posix() + "/" + skill + "/" if skill != "@shared" else None
        remote_paths = {path for _, path in entries}
        reasons = []
        if prefix:
            entry = args.discovery / skill
            if os.path.lexists(entry) and (not entry.is_dir() or entry.resolve() != (repo / prefix).resolve()):
                reasons.append(f"发现入口已存在且指向其他位置：{entry}")
        for status, path in entries:
            dest = repo.joinpath(*PurePosixPath(path).parts)
            if status not in ("A", "M"):
                reasons.append(f"远端删除或类型变更：{path}")
            if has_link(dest, repo):
                reasons.append(f"路径包含链接：{path}")
            if dest.exists() and not dest.is_file():
                reasons.append(f"目标不是普通文件：{path}")
            parent = dest.parent
            while parent != repo:
                if parent.exists() and not parent.is_dir():
                    reasons.append(f"目标父路径不是目录：{path}")
                    break
                parent = parent.parent
            tree = git(repo, "ls-tree", target, "--", path).stdout
            if not (tree.startswith(b"100644 blob ") or tree.startswith(b"100755 blob ")):
                reasons.append(f"远端不是普通文件：{path}")
            if path in staged:
                reasons.append(f"文件有暂存的本地改动：{path}")
            if path in dirty or path in untracked or (status == "A" and dest.exists()):
                if not dest.is_file():
                    reasons.append(f"本地文件与远端冲突：{path}")
                else:
                    actual = git(repo, "hash-object", "--path=" + path, "--", str(dest)).stdout.strip()
                    expected = git(repo, "rev-parse", f"{target}:{path}").stdout.strip()
                    if actual != expected:
                        reasons.append(f"本地文件与远端冲突：{path}")
                    else:
                        materialized.append(path)
        for path in dirty | staged | untracked:
            if prefix and path.startswith(prefix) and path not in remote_paths:
                reasons.append(f"同一 Skill 有其他本地改动：{path}")
        if reasons:
            blocked[skill] = sorted(set(reasons))
    if not blocked and not materialized:
        git(repo, "merge", "--ff-only", target)
        print(json.dumps({"status": "complete", "commit": target}, ensure_ascii=False))
        return 0
    if materialized and not blocked:
        blocked["@git"] = ["部分同步的文件已等于远端，但 Git 尚未快进；请先处理这些本地变更：" + ", ".join(materialized)]
    if "@shared" in groups and "@shared" not in blocked:
        blocked["@shared"] = ["部分同步时暂缓仓库公共文件，待冲突解决后完整同步"]
    applied = []
    for skill, entries in groups.items():
        if skill in blocked:
            continue
        for status, path in entries:
            dest = repo.joinpath(*PurePosixPath(path).parts)
            data = git(repo, "show", f"{target}:{path}").stdout
            dest.parent.mkdir(parents=True, exist_ok=True)
            if has_link(dest, repo):
                raise RuntimeError(f"Path changed into a link: {path}")
            if dest.exists():
                actual = git(repo, "hash-object", "--path=" + path, "--", str(dest)).stdout.strip()
                old = git(repo, "rev-parse", f"HEAD:{path}", check=False).stdout.strip()
                new = git(repo, "rev-parse", f"{target}:{path}").stdout.strip()
                if actual == new:
                    continue
                if actual != old:
                    raise RuntimeError(f"File changed during sync: {path}")
            elif status != "A":
                raise RuntimeError(f"File disappeared during sync: {path}")
            dest.write_bytes(data)
            if os.name != "nt":
                tree = git(repo, "ls-tree", target, "--", path).stdout
                if tree.startswith(b"100755 blob "):
                    os.chmod(dest, 0o755)
        applied.append(skill)
    print(json.dumps({"status": "partial", "remote_commit": target, "applied_skills": applied,
                      "blocked": blocked, "head_advanced": False}, ensure_ascii=False, indent=2))
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, KeyError, ValueError) as exc:
        print(f"同步停止：{exc}", file=sys.stderr)
        sys.exit(1)
