#!/usr/bin/env python3
"""Link independently discovered skills into another agent's skill directory."""

import argparse
import json
import os
from pathlib import Path
import re
import sys


SKIP = {".git", ".system", "node_modules", "__pycache__", "scripts", "references", "assets", "tests", "examples", ".claude-plugin"}
NAME = re.compile(r"^name:\s*['\"]?([a-z0-9][a-z0-9-]{0,63})['\"]?\s*$", re.MULTILINE)
LIST_FIELD_INLINE = re.compile(r"^[ \t]*(os|agents):\s*\[([^\]]*)\]\s*$", re.MULTILINE)


def current_platform_name() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def parse_frontmatter(text: str) -> tuple[str | None, dict[str, list[str]]]:
    parts = text.split("---", 2)
    if len(parts) != 3 or parts[0].strip():
        return None, {}
    fm = parts[1]
    match = NAME.search(fm)
    if not match:
        return None, {}
    constraints: dict[str, list[str]] = {}
    for m in LIST_FIELD_INLINE.finditer(fm):
        key = m.group(1).strip().lower()
        items = [item.strip().strip("'\"").lower() for item in m.group(2).split(",") if item.strip().strip("'\"")]
        if items:
            constraints[key] = items
    # Also parse simple YAML block lists under metadata (e.g. `os:\n  - windows`)
    lines = fm.splitlines()
    idx = 0
    while idx < len(lines):
        m = re.match(r"^[ \t]*(os|agents):\s*$", lines[idx])
        if m:
            key = m.group(1).lower()
            base_indent = len(lines[idx]) - len(lines[idx].lstrip(" \t"))
            items = []
            idx += 1
            while idx < len(lines):
                raw = lines[idx]
                if not raw.strip():
                    idx += 1
                    continue
                indent = len(raw) - len(raw.lstrip(" \t"))
                item_m = re.match(r"^[ \t]*-\s*['\"]?([^'\"#]+?)['\"]?\s*(?:#.*)?$", raw)
                if indent > base_indent and item_m:
                    val = item_m.group(1).strip().lower()
                    if val:
                        items.append(val)
                    idx += 1
                    continue
                break
            if items and key not in constraints:
                constraints[key] = items
            continue
        idx += 1
    return match.group(1), constraints


def discover(root: Path, max_depth: int):
    root = root.resolve(strict=True)
    found = []
    visited = set()
    for current, dirs, files in os.walk(root, followlinks=True):
        path = Path(current)
        actual = path.resolve(strict=True)
        if actual in visited:
            dirs[:] = []
            continue
        visited.add(actual)
        depth = len(path.relative_to(root).parts)
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith(".") and depth < max_depth)
        if "SKILL.md" not in files:
            continue
        text = (path / "SKILL.md").read_text(encoding="utf-8-sig")
        name, constraints = parse_frontmatter(text)
        if name:
            found.append((name, path.resolve(strict=True), constraints))
    return found


def make_junction(destination: Path, source: Path) -> None:
    if os.name != "nt":
        destination.symlink_to(source, target_is_directory=True)
        return
    import ctypes
    import struct
    from ctypes import wintypes

    target = str(source.resolve(strict=True))
    if target.startswith("\\\\"):
        raise RuntimeError("Junction targets must be local paths")
    substitute = ("\\??\\" + target).encode("utf-16-le")
    display = target.encode("utf-16-le")
    path_buffer = substitute + b"\0\0" + display + b"\0\0"
    body = struct.pack("<HHHH", 0, len(substitute), len(substitute) + 2, len(display)) + path_buffer
    data = struct.pack("<IHH", 0xA0000003, len(body), 0) + body
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    destination.mkdir()
    handle = kernel.CreateFileW(str(destination), 0x40000000, 7, None, 3, 0x02200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        returned = wintypes.DWORD()
        buffer = ctypes.create_string_buffer(data)
        if not kernel.DeviceIoControl(handle, 0x000900A4, buffer, len(data), None, 0, ctypes.byref(returned), None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


def scan_broken_relative_markdown_refs(name: str, source: Path, dest: Path) -> list[dict[str, str]]:
    warnings = []
    for md_file in sorted(source.rglob("*.md")):
        rel_dir = md_file.parent.relative_to(source)
        dest_dir = dest / rel_dir
        try:
            contents = md_file.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        for ref in re.findall(r"\]\(([^)]+)\)", contents):
            ref = ref.split("#", 1)[0].strip().strip("<>")
            if not ref or ":" in ref or "$" in ref or ref.startswith("/"):
                continue
            source_target = md_file.parent / ref
            dest_target = dest_dir / ref
            if source_target.exists() and not dest_target.exists():
                warnings.append({
                    "name": name,
                    "file": md_file.relative_to(source).as_posix(),
                    "reference": ref,
                    "reason": "resolve relative to source",
                })
    return warnings


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", action="append", required=True, help="Skill source root; repeat for multiple roots")
    p.add_argument("--canonical-root", action="append", required=True, help="Authorized canonical source root; repeat for multiple roots")
    p.add_argument("--destination", required=True, help="Agent discovery directory")
    p.add_argument("--max-depth", type=int, default=3)
    p.add_argument("--skill", action="append", default=[], help="Only process the named skill(s); repeat as needed")
    p.add_argument("--exclude", action="append", default=[], help="Skip a skill name; repeat as needed")
    p.add_argument("--agent-id", default="", help="Target agent identifier for optional metadata.agents filtering")
    p.add_argument("--platform", default="", help="Override platform name (windows/macos/linux) for metadata.os filtering")
    p.add_argument("--apply", action="store_true", help="Create missing links; existing paths are never changed")
    args = p.parse_args()
    target = Path(args.destination).expanduser().resolve()
    canonical_roots = [Path(root).expanduser().resolve(strict=True) for root in args.canonical_root]
    selected_skills = set(args.skill)
    agent_id = args.agent_id.strip().lower()
    platform_name = (args.platform or current_platform_name()).strip().lower()
    candidates = {}
    constraints_by_source = {}
    rejected = []
    for source in args.source:
        root = Path(source).expanduser().resolve(strict=True)
        if target == root or root in target.parents or any(target == canonical or canonical in target.parents for canonical in canonical_roots):
            p.error("destination must not be inside a source root")
        for name, path, constraints in discover(root, args.max_depth):
            if selected_skills and name not in selected_skills:
                continue
            if not any(path == canonical or canonical in path.parents for canonical in canonical_roots):
                rejected.append({"name": name, "source": str(path), "reason": "outside canonical roots"})
                continue
            candidates.setdefault(name, set()).add(path)
            constraints_by_source[path] = constraints
    report = {"linked": [], "unchanged": [], "skipped": [], "conflicts": rejected, "warnings": [], "errors": []}
    if args.apply:
        target.mkdir(parents=True, exist_ok=True)
    for name, paths in sorted(candidates.items()):
        if name in args.exclude or any(item["name"] == name for item in rejected):
            continue
        dest = target / name
        if len(paths) != 1:
            if dest.is_dir() and dest.resolve() in paths:
                report["unchanged"].append(name)
                report["warnings"].append({"name": name, "reason": "multiple sources; existing selection retained"})
            else:
                report["conflicts"].append({"name": name, "sources": sorted(str(p) for p in paths), "reason": "multiple sources"})
            continue
        source = next(iter(paths))
        constraints = constraints_by_source.get(source, {})
        allowed_os = constraints.get("os")
        if allowed_os and platform_name not in allowed_os:
            report["skipped"].append({"name": name, "reason": f"incompatible os ({platform_name} not in {allowed_os})"})
            continue
        allowed_agents = constraints.get("agents")
        if allowed_agents and agent_id and agent_id not in allowed_agents:
            report["skipped"].append({"name": name, "reason": f"incompatible agent ({agent_id} not in {allowed_agents})"})
            continue
        if os.path.lexists(dest):
            if dest.is_dir() and dest.resolve() == source:
                report["unchanged"].append(name)
            else:
                report["conflicts"].append({"name": name, "destination": str(dest), "reason": "destination already exists"})
                continue
        elif args.apply:
            try:
                make_junction(dest, source)
                if dest.resolve(strict=True) != source or not (dest / "SKILL.md").is_file():
                    raise RuntimeError("created link does not resolve to the source")
            except Exception as exc:
                report["errors"].append({"name": name, "error": str(exc)})
                continue
            report["linked"].append({"name": name, "source": str(source), "destination": str(dest)})
        else:
            report["linked"].append({"name": name, "source": str(source), "destination": str(dest)})
        if dest.is_dir():
            report["warnings"].extend(scan_broken_relative_markdown_refs(name, source, dest))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
