import argparse
import datetime
import difflib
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
SECRET_SCAN_RE = re.compile(
    "(?:"
    + r"\bts" + r"key-[A-Za-z0-9_-]{8,}\b|"
    + r"\bgh[pousr]_[A-Za-z0-9]{20,}\b|"
    + r"\bsk-[A-Za-z0-9]{20,}\b|"
    + "pers" + r"ona://[A-Za-z0-9._~:/?#@!$&'()*+,;=%-]+|"
    + "https?://login\\.tail" + r"scale\.com/[A-Za-z0-9._~:/?#@!$&'()*+,;=%-]+|"
    + "-----BEGIN (?:RSA |EC |OPENSSH )?" + "PRIVATE KEY-----"
    + ")",
    re.IGNORECASE,
)

RULES_START = "<!-- nacos-skill-in-one:rules:start -->"
RULES_END = "<!-- nacos-skill-in-one:rules:end -->"
AT_INCLUDE_RE = re.compile(r"^\s*@([^\s]+)\s*$", re.MULTILINE)

KNOWN_AGENTS = {
    "codex": {
        "skillsRoot": "~/.codex/skills/personal",
        "detectRoot": "~/.codex",
        "ruleFile": "~/.codex/AGENTS.md",
        "ruleMode": "marker-block",
        "hooksFile": "~/.codex/hooks.json",
        "hooksFormat": "codex-hooks",
    },
    "claude-code": {
        "skillsRoot": "~/.claude/skills",
        "detectRoot": "~/.claude",
        "ruleFile": "~/.claude/CLAUDE.md",
        "ruleMode": "marker-block",
        "hooksFile": "~/.claude/settings.json",
        "hooksFormat": "claude-settings",
    },
    "antigravity": {
        "skillsRoot": "~/.gemini/config/skills",
        "detectRoot": "~/.gemini",
        "ruleFile": "~/.gemini/config/GEMINI.md",
        "ruleMode": "marker-block",
        "hooksFile": "~/.gemini/config/hooks.json",
        "hooksFormat": "antigravity-hooks",
    },
    "workbuddy": {
        "skillsRoot": "~/.workbuddy/skills",
        "detectRoot": "~/.workbuddy",
    },
    "cursor": {
        "skillsRoot": "~/.cursor/skills",
        "detectRoot": "~/.cursor",
        "ruleFile": "~/.cursor/rules/nacos-shared-rules.md",
        "ruleMode": "dedicated-file",
        "hooksFile": "~/.cursor/hooks.json",
        "hooksFormat": "cursor-hooks",
    },
    "agents": {
        "skillsRoot": "~/.agents/skills",
        "detectRoot": "~/.agents",
    },
}


def config(repo: Path) -> dict:
    return json.loads((repo / "nacos.config.json").read_text(encoding="utf-8-sig"))


def resolve(repo: Path, value: str) -> Path:
    value = value.replace("%USERPROFILE%", str(Path.home()))
    value = os.path.expandvars(value)
    path = Path(value).expanduser()
    return path if path.is_absolute() else (repo / path)


def git() -> str:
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


def load_migration_module():
    spec = importlib.util.spec_from_file_location("skill_migration", HERE / "migrate-agent-skills.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_hooks_module():
    spec = importlib.util.spec_from_file_location("nacos_hooks_manager", HERE / "hooks_manager.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def junction(destination: Path, source: Path) -> None:
    load_migration_module().make_junction(destination, source)


def paths(repo: Path):
    c = config(repo)
    return (
        resolve(repo, c["paths"]["sourceRoot"]),
        resolve(repo, c["paths"]["codexSkillsRoot"]) / "personal",
        resolve(repo, c["paths"]["backupRoot"]),
    )


def valid_name(name: str) -> None:
    if not NAME.fullmatch(name):
        raise RuntimeError(f"非法 Skill 名称：{name}")


def is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(path))


def read_link_target(path: Path) -> Path | None:
    """Return the normalized target of a symlink/junction even if broken."""
    if not is_link(path):
        return None
    try:
        raw = os.readlink(path)
    except OSError:
        return None
    if raw.startswith("\\\\?\\") or raw.startswith("\\??\\"):
        raw = raw[4:]
    target = Path(raw)
    if not target.is_absolute():
        target = Path(os.path.normpath(str(path.parent / target)))
    else:
        target = Path(os.path.normpath(str(target)))
    return target


def same_path(a: Path | None, b: Path | None) -> bool:
    if a is None or b is None:
        return False
    return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))


def is_under_path(child: Path | None, parent: Path) -> bool:
    if child is None:
        return False
    c_norm = os.path.normcase(os.path.normpath(str(child)))
    p_norm = os.path.normcase(os.path.normpath(str(parent))).rstrip("\\/")
    return c_norm == p_norm or c_norm.startswith(p_norm + os.sep)


def remove_link(entry: Path) -> None:
    if os.name == "nt":
        if entry.is_dir() or (hasattr(os.path, "isjunction") and os.path.isjunction(entry)):
            entry.rmdir()
        else:
            entry.unlink()
    else:
        entry.unlink()


def local_config_path(repo: Path, override: Path | None = None) -> Path:
    return override.expanduser().resolve() if override else (repo / "nacos.local.json")


def load_local_config(repo: Path, override: Path | None = None) -> dict:
    path = local_config_path(repo, override)
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise RuntimeError(f"本机配置文件不是 JSON 对象：{path}")
    return data


def default_agent_specs(repo: Path, codex_skills_root: Path | None = None) -> dict[str, dict]:
    specs = {name: dict(info) for name, info in KNOWN_AGENTS.items()}
    if codex_skills_root:
        specs["codex"]["skillsRoot"] = str(codex_skills_root / "personal")
        specs["codex"]["detectRoot"] = str(codex_skills_root.parent)
    elif (repo / "nacos.config.json").is_file():
        cfg = config(repo)
        codex_root = cfg.get("paths", {}).get("codexSkillsRoot")
        if codex_root:
            specs["codex"]["skillsRoot"] = codex_root.rstrip("/\\") + "/personal"
            specs["codex"]["detectRoot"] = str(resolve(repo, codex_root).parent)
    return specs


def resolve_agents(
    repo: Path,
    *,
    local_override: Path | None = None,
    codex_skills_root: Path | None = None,
    selected: list[str] | None = None,
    include_disabled: bool = False,
) -> dict[str, dict]:
    """Return resolved agent entries: {name: {enabled, skillsRoot, detectRoot, installed}}."""
    defaults = default_agent_specs(repo, codex_skills_root)
    local_data = load_local_config(repo, local_override)
    configured = local_data.get("agents") if isinstance(local_data.get("agents"), dict) else None

    result: dict[str, dict] = {}
    if configured:
        for name, item in configured.items():
            if not isinstance(item, dict) or not item.get("skillsRoot"):
                continue
            enabled = bool(item.get("enabled", True))
            if not include_disabled and not enabled:
                continue
            skills_root = resolve(repo, str(item["skillsRoot"]))
            detect_raw = item.get("detectRoot") or defaults.get(name, {}).get("detectRoot") or str(skills_root.parent)
            detect_root = resolve(repo, str(detect_raw))
            rule_raw = item.get("ruleFile") or defaults.get(name, {}).get("ruleFile")
            rule_mode = item.get("ruleMode") or defaults.get(name, {}).get("ruleMode")
            hooks_raw = item.get("hooksFile") or defaults.get(name, {}).get("hooksFile")
            hooks_format = item.get("hooksFormat") or defaults.get(name, {}).get("hooksFormat")
            result[name] = {
                "enabled": enabled,
                "skillsRoot": skills_root,
                "detectRoot": detect_root,
                "ruleFile": resolve(repo, str(rule_raw)) if rule_raw else None,
                "ruleMode": rule_mode,
                "hooksFile": resolve(repo, str(hooks_raw)) if hooks_raw else None,
                "hooksFormat": hooks_format,
                "installed": detect_root.exists() or skills_root.exists(),
                "source": "local-config",
            }
    else:
        for name, item in defaults.items():
            skills_root = resolve(repo, item["skillsRoot"])
            detect_root = resolve(repo, item["detectRoot"])
            installed = detect_root.exists() or skills_root.exists()
            if not include_disabled and not installed and name != "codex":
                continue
            rule_raw = item.get("ruleFile")
            hooks_raw = item.get("hooksFile")
            result[name] = {
                "enabled": installed or name == "codex",
                "skillsRoot": skills_root,
                "detectRoot": detect_root,
                "ruleFile": resolve(repo, str(rule_raw)) if rule_raw else None,
                "ruleMode": item.get("ruleMode"),
                "hooksFile": resolve(repo, str(hooks_raw)) if hooks_raw else None,
                "hooksFormat": item.get("hooksFormat"),
                "installed": installed,
                "source": "auto-detect",
            }

    if selected:
        filtered: dict[str, dict] = {}
        for name in selected:
            if name in result:
                filtered[name] = result[name]
            elif name in defaults:
                item = defaults[name]
                skills_root = resolve(repo, item["skillsRoot"])
                detect_root = resolve(repo, item["detectRoot"])
                rule_raw = item.get("ruleFile")
                hooks_raw = item.get("hooksFile")
                filtered[name] = {
                    "enabled": True,
                    "skillsRoot": skills_root,
                    "detectRoot": detect_root,
                    "ruleFile": resolve(repo, str(rule_raw)) if rule_raw else None,
                    "ruleMode": item.get("ruleMode"),
                    "hooksFile": resolve(repo, str(hooks_raw)) if hooks_raw else None,
                    "hooksFormat": item.get("hooksFormat"),
                    "installed": detect_root.exists() or skills_root.exists(),
                    "source": "explicit",
                }
            else:
                raise RuntimeError(f"未知 Agent：{name}（已知：{', '.join(sorted(defaults))}）")
        return filtered
    return result


def all_known_agent_roots(repo: Path, local_override: Path | None = None, codex_skills_root: Path | None = None) -> dict[str, Path]:
    """Union of configured agents and all known built-in agent roots for cleanup/rename."""
    roots: dict[str, Path] = {}
    for name, item in default_agent_specs(repo, codex_skills_root).items():
        roots[name] = resolve(repo, item["skillsRoot"])
    for name, item in resolve_agents(repo, local_override=local_override, codex_skills_root=codex_skills_root, include_disabled=True).items():
        roots[name] = item["skillsRoot"]
    return roots


def inspect_agent_directory(source: Path, discovery: Path) -> dict:
    source_resolved = source.resolve()
    repo_skills = {p.name: p.resolve() for p in sorted(source.iterdir()) if p.is_dir() and (p / "SKILL.md").is_file()}
    linked = []
    missing = []
    conflicts = []
    broken_repo_links = []
    other_entries = []

    if discovery.exists():
        for entry in sorted(discovery.iterdir()):
            if entry.name.startswith("."):
                continue
            name = entry.name
            if is_link(entry):
                raw_target = read_link_target(entry)
                if not entry.exists():
                    if is_under_path(raw_target, source_resolved):
                        broken_repo_links.append({"name": name, "entry": str(entry), "target": str(raw_target)})
                    else:
                        other_entries.append({"name": name, "kind": "broken-external-link"})
                    continue
                resolved_target = entry.resolve()
                if name in repo_skills:
                    if same_path(resolved_target, repo_skills[name]):
                        linked.append(name)
                    else:
                        conflicts.append({"name": name, "entry": str(entry), "target": str(resolved_target), "expected": str(repo_skills[name])})
                else:
                    if is_under_path(resolved_target, source_resolved):
                        other_entries.append({"name": name, "kind": "repo-subskill-link", "target": str(resolved_target)})
                    else:
                        other_entries.append({"name": name, "kind": "external-link", "target": str(resolved_target)})
            elif entry.is_dir():
                if name in repo_skills:
                    conflicts.append({"name": name, "entry": str(entry), "reason": "ordinary directory collides with repo skill"})
                else:
                    other_entries.append({"name": name, "kind": "local-directory"})

    linked_set = set(linked)
    conflict_names = {item["name"] for item in conflicts}
    for name in sorted(repo_skills):
        if name not in linked_set and name not in conflict_names:
            missing.append(name)

    return {
        "skillsRoot": str(discovery),
        "exists": discovery.exists(),
        "repoSkillCount": len(repo_skills),
        "linked": linked,
        "missing": missing,
        "conflicts": conflicts,
        "brokenRepoLinks": broken_repo_links,
        "otherEntries": other_entries,
    }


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


def run_migrate_for_agent(
    source: Path,
    destination: Path,
    *,
    agent_id: str,
    skills: list[str] | None = None,
    excludes: list[str] | None = None,
    apply: bool = False,
) -> dict:
    cmd = [
        sys.executable,
        "-X",
        "utf8",
        str(HERE / "migrate-agent-skills.py"),
        "--source",
        str(source),
        "--canonical-root",
        str(source),
        "--destination",
        str(destination),
        "--max-depth",
        "1",
        "--agent-id",
        agent_id,
    ]
    for skill in skills or []:
        cmd.extend(["--skill", skill])
    for item in excludes or []:
        cmd.extend(["--exclude", item])
    if apply:
        cmd.append("--apply")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode not in (0, 1) or not proc.stdout.strip():
        raise RuntimeError(f"migrate-agent-skills.py 失败（{agent_id}）：{proc.stderr or proc.stdout}")
    return json.loads(proc.stdout)


def agents_detect(args):
    repo = args.repo.resolve(strict=True)
    source, _, _ = paths(repo)
    local_path = local_config_path(repo, args.local_config)
    defaults = default_agent_specs(repo, args.codex_skills_root)
    local_data = load_local_config(repo, args.local_config)
    configured = local_data.get("agents") if isinstance(local_data.get("agents"), dict) else {}

    all_names = sorted(set(defaults) | set(configured))
    summary = {}
    for name in all_names:
        cfg_entry = configured.get(name) if isinstance(configured.get(name), dict) else {}
        default_entry = defaults.get(name, {})
        skills_raw = cfg_entry.get("skillsRoot") or default_entry.get("skillsRoot")
        detect_raw = cfg_entry.get("detectRoot") or default_entry.get("detectRoot")
        if not skills_raw:
            continue
        skills_root = resolve(repo, str(skills_raw))
        detect_root = resolve(repo, str(detect_raw)) if detect_raw else skills_root.parent
        installed = detect_root.exists() or skills_root.exists()
        enabled = bool(cfg_entry.get("enabled", installed or name == "codex")) if configured else (installed or name == "codex")
        details = inspect_agent_directory(source, skills_root)
        summary[name] = {
            "installed": installed,
            "enabled": enabled,
            "configured": name in configured,
            "detectRoot": str(detect_root),
            **details,
        }
    print(json.dumps({
        "repo": str(repo),
        "localConfig": str(local_path),
        "localConfigExists": local_path.is_file(),
        "agents": summary,
    }, ensure_ascii=False, indent=2))
    return 0


def agents_init(args):
    repo = args.repo.resolve(strict=True)
    defaults = default_agent_specs(repo, args.codex_skills_root)
    path = local_config_path(repo, args.local_config)
    existing = load_local_config(repo, args.local_config)
    requested = [item.strip() for item in args.agents.split(",") if item.strip()] if args.agents else None

    agents_map = {}
    for name, spec in defaults.items():
        skills_root = resolve(repo, spec["skillsRoot"])
        detect_root = resolve(repo, spec["detectRoot"])
        installed = detect_root.exists() or skills_root.exists()
        if requested is not None:
            if name not in requested:
                continue
            enabled = True
        else:
            if not installed and name != "codex":
                continue
            enabled = True
        agent_entry = {
            "enabled": enabled,
            "skillsRoot": spec["skillsRoot"],
            "detectRoot": spec["detectRoot"],
        }
        if spec.get("ruleFile"):
            agent_entry["ruleFile"] = spec["ruleFile"]
        if spec.get("ruleMode"):
            agent_entry["ruleMode"] = spec["ruleMode"]
        if spec.get("hooksFile"):
            agent_entry["hooksFile"] = spec["hooksFile"]
        if spec.get("hooksFormat"):
            agent_entry["hooksFormat"] = spec["hooksFormat"]
        agents_map[name] = agent_entry

    if requested is not None:
        unknown = [name for name in requested if name not in defaults]
        if unknown:
            raise RuntimeError(f"未知 Agent：{', '.join(unknown)}（已知：{', '.join(sorted(defaults))}）")

    # Preserve custom agents already written by the user in nacos.local.json
    if isinstance(existing.get("agents"), dict):
        for name, item in existing["agents"].items():
            if name not in agents_map and isinstance(item, dict) and item.get("skillsRoot"):
                agents_map[name] = item

    payload = {
        "schemaVersion": 1,
        "agents": agents_map,
        "localOnlySkills": existing.get("localOnlySkills", {}) if isinstance(existing.get("localOnlySkills"), dict) else {},
        "extraSkills": existing.get("extraSkills", []) if isinstance(existing.get("extraSkills"), list) else [],
        "sharedRules": existing.get("sharedRules", []) if isinstance(existing.get("sharedRules"), list) else [],
        "managedHooks": existing.get("managedHooks", []) if isinstance(existing.get("managedHooks"), list) else [],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"written": str(path), "agents": sorted(agents_map)}, ensure_ascii=False, indent=2))
    return 0


def resolve_extra_skills(
    repo: Path,
    local_data: dict,
    agent_name: str,
    *,
    skills: list[str] | None = None,
    excludes: list[str] | None = None,
) -> list[dict]:
    raw_items = local_data.get("extraSkills")
    if not isinstance(raw_items, list):
        return []
    wanted = set(skills or [])
    excluded = set(excludes or [])
    result = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        src_raw = str(item.get("source") or "").strip()
        if not name or not src_raw:
            continue
        if wanted and name not in wanted:
            continue
        if name in excluded:
            continue
        allowed_agents = item.get("agents")
        if isinstance(allowed_agents, list) and allowed_agents and agent_name not in allowed_agents:
            continue
        src = resolve(repo, src_raw)
        result.append({"name": name, "source": src})
    return result


def link_extra_skills_for_agent(extras: list[dict], discovery: Path, *, apply: bool = False) -> dict:
    created = []
    planned = []
    already_linked = []
    skipped_self = []
    conflicts = []
    errors = []

    for item in extras:
        name = item["name"]
        src = item["source"]
        if not src.is_dir() or not (src / "SKILL.md").is_file():
            errors.append({"name": name, "source": str(src), "reason": "extraSkill source missing or has no SKILL.md"})
            continue
        src_resolved = src.resolve()
        entry = discovery / name
        if same_path(entry, src_resolved):
            skipped_self.append(name)
            continue
        if is_link(entry):
            if entry.exists() and same_path(entry.resolve(), src_resolved):
                already_linked.append(name)
            else:
                conflicts.append({
                    "name": name,
                    "entry": str(entry),
                    "target": str(read_link_target(entry)),
                    "expected": str(src_resolved),
                    "reason": "existing link points to a different target",
                })
            continue
        if os.path.lexists(entry):
            conflicts.append({
                "name": name,
                "entry": str(entry),
                "expected": str(src_resolved),
                "reason": "ordinary file or directory collides with extraSkill",
            })
            continue
        if apply:
            discovery.mkdir(parents=True, exist_ok=True)
            junction(entry, src_resolved)
            created.append({"name": name, "entry": str(entry), "target": str(src_resolved)})
        else:
            planned.append({"name": name, "entry": str(entry), "target": str(src_resolved)})

    return {
        "created": created,
        "planned": planned,
        "alreadyLinked": already_linked,
        "skippedSelf": skipped_self,
        "conflicts": conflicts,
        "errors": errors,
    }


def inspect_extra_skills_for_agent(extras: list[dict], discovery: Path) -> dict:
    linked = []
    missing = []
    conflicts = []
    broken = []
    skipped_self = []
    for item in extras:
        name = item["name"]
        src = item["source"]
        if not src.is_dir() or not (src / "SKILL.md").is_file():
            broken.append({"name": name, "source": str(src), "reason": "extraSkill source missing or has no SKILL.md"})
            continue
        src_resolved = src.resolve()
        entry = discovery / name
        if same_path(entry, src_resolved):
            skipped_self.append(name)
            continue
        if is_link(entry):
            if not entry.exists():
                broken.append({"name": name, "entry": str(entry), "target": str(read_link_target(entry))})
            elif same_path(entry.resolve(), src_resolved):
                linked.append(name)
            else:
                conflicts.append({"name": name, "entry": str(entry), "target": str(entry.resolve()), "expected": str(src_resolved)})
        elif os.path.lexists(entry):
            conflicts.append({"name": name, "entry": str(entry), "reason": "ordinary directory collides with extraSkill"})
        else:
            missing.append(name)
    return {
        "count": len(extras),
        "linked": linked,
        "missing": missing,
        "conflicts": conflicts,
        "broken": broken,
        "skippedSelf": skipped_self,
    }


def agents_link(args):
    repo = args.repo.resolve(strict=True)
    source, _, _ = paths(repo)
    local_data = load_local_config(repo, args.local_config)
    selected = args.agent or None
    targets = resolve_agents(
        repo,
        local_override=args.local_config,
        codex_skills_root=args.codex_skills_root,
        selected=selected,
    )
    results = {}
    has_errors = False
    has_conflicts = False
    for name, info in sorted(targets.items()):
        data = run_migrate_for_agent(
            source,
            info["skillsRoot"],
            agent_id=name,
            skills=args.skill,
            excludes=args.exclude,
            apply=args.apply,
        )
        extras = resolve_extra_skills(repo, local_data, name, skills=args.skill, excludes=args.exclude)
        extra_report = link_extra_skills_for_agent(extras, info["skillsRoot"], apply=args.apply) if extras else None
        results[name] = {
            "skillsRoot": str(info["skillsRoot"]),
            **data,
        }
        if extra_report is not None:
            results[name]["extraSkills"] = extra_report
            if extra_report["errors"]:
                has_errors = True
            if extra_report["conflicts"]:
                has_conflicts = True
        if data.get("errors"):
            has_errors = True
        if data.get("conflicts"):
            has_conflicts = True
    print(json.dumps({"apply": args.apply, "results": results}, ensure_ascii=False, indent=2))
    if has_errors:
        return 1
    if has_conflicts:
        return 2
    return 0


def strip_managed_rules_block(text: str) -> str:
    pattern = re.compile(
        r"\r?\n?" + re.escape(RULES_START) + r".*?" + re.escape(RULES_END) + r"\r?\n?",
        re.DOTALL,
    )
    return pattern.sub("\n", text)


def normalize_path_variants(path: Path) -> set[str]:
    candidates = [path]
    try:
        candidates.append(path.resolve())
    except OSError:
        pass
    variants = set()
    home = Path.home().resolve()
    for p in candidates:
        raw_posix = p.as_posix()
        raw_win = str(p)
        variants.add(raw_posix.lower())
        variants.add(raw_win.lower())
        try:
            rel_home = p.relative_to(home).as_posix()
            variants.add(f"~/{rel_home}".lower())
            variants.add(f"~\\{rel_home.replace('/', '\\')}".lower())
        except ValueError:
            pass
    return variants


def text_references_rule(text: str, rule_path: Path, *, base_dir: Path, depth: int = 1) -> bool:
    lowered = text.lower()
    if any(v in lowered for v in normalize_path_variants(rule_path)):
        return True
    if depth <= 0:
        return False
    for match in AT_INCLUDE_RE.finditer(text):
        inc_raw = match.group(1).strip()
        inc_path = Path(inc_raw.replace("%USERPROFILE%", str(Path.home()))).expanduser()
        if not inc_path.is_absolute():
            inc_path = (base_dir / inc_path).resolve()
        if inc_path.is_file():
            try:
                inc_text = inc_path.read_text(encoding="utf-8-sig")
            except OSError:
                continue
            if text_references_rule(inc_text, rule_path, base_dir=inc_path.parent, depth=depth - 1):
                return True
    return False


def render_rules_block(rules: list[dict]) -> str:
    lines = [
        RULES_START,
        "## 共享个人规则指针（由 nacos-skill-in-one 维护）",
        "",
    ]
    for rule in rules:
        title = rule["title"]
        when = rule["when"]
        note = rule["note"]
        path_str = rule["resolvedPath"].as_posix()
        prefix = f"{when}，" if when else ""
        suffix = f"；{note}" if note else "。"
        lines.append(f"- **{title}**：{prefix}先读取 `{path_str}`{suffix}")
    lines.append(RULES_END)
    return "\n".join(lines)


def compute_rule_file_update(existing_text: str, needed_rules: list[dict], rule_mode: str) -> str:
    if rule_mode == "dedicated-file":
        if not needed_rules:
            return existing_text
        block = render_rules_block(needed_rules)
        return "# 共享个人规则\n\n" + block + "\n"

    # marker-block mode: preserve everything outside managed markers
    has_block = RULES_START in existing_text and RULES_END in existing_text
    if not needed_rules:
        if not has_block:
            return existing_text
        cleaned = strip_managed_rules_block(existing_text).strip()
        return (cleaned + "\n") if cleaned else ""

    block = render_rules_block(needed_rules)
    if has_block:
        pattern = re.compile(re.escape(RULES_START) + r".*?" + re.escape(RULES_END), re.DOTALL)
        updated = pattern.sub(block, existing_text, count=1)
        return updated if updated.endswith("\n") else updated + "\n"
    if not existing_text.strip():
        return block + "\n"
    return existing_text.rstrip() + "\n\n" + block + "\n"


def resolve_shared_rules(repo: Path, local_data: dict) -> list[dict]:
    raw_rules = local_data.get("sharedRules")
    if not isinstance(raw_rules, list):
        return []
    items = []
    for idx, item in enumerate(raw_rules):
        if not isinstance(item, dict):
            continue
        path_raw = str(item.get("path") or "").strip()
        if not path_raw:
            continue
        rule_path = resolve(repo, path_raw)
        items.append({
            "id": str(item.get("id") or f"rule-{idx + 1}"),
            "title": str(item.get("title") or rule_path.stem),
            "path": path_raw,
            "resolvedPath": rule_path,
            "exists": rule_path.is_file(),
            "when": str(item.get("when") or "").strip(),
            "note": str(item.get("note") or "").strip(),
            "agents": item.get("agents") if isinstance(item.get("agents"), list) else None,
        })
    return items


def _normalized_text_sha256(path: Path) -> tuple[str, int, str]:
    text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    return digest, len(text.splitlines()), text


def _iso_mtime(path: Path) -> str:
    return datetime.datetime.fromtimestamp(path.stat().st_mtime, tz=datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def inspect_rule_drift(repo: Path, shared_rules: list[dict]) -> tuple[list[dict], list[str], list[str]]:
    """Compare configured sharedRules against <repo>/prompts/rules/*.md (read-only)."""
    repo_rules_dir = repo / "prompts" / "rules"
    repo_rules = (
        {p.name: p.resolve() for p in sorted(repo_rules_dir.glob("*.md")) if p.is_file()}
        if repo_rules_dir.is_dir()
        else {}
    )
    drift_items: list[dict] = []
    warnings: list[str] = []
    matched_names: set[str] = set()

    for rule in shared_rules:
        resolved: Path = rule["resolvedPath"]
        name = resolved.name
        repo_path = repo_rules.get(name)
        item: dict = {
            "id": rule["id"],
            "path": resolved.as_posix(),
            "repoPath": repo_path.as_posix() if repo_path else None,
        }
        if not rule["exists"]:
            item["status"] = "missing-source"
            drift_items.append(item)
            continue
        if repo_path is None:
            item["status"] = "local-only"
            drift_items.append(item)
            continue
        matched_names.add(name)
        if same_path(resolved.resolve(), repo_path):
            item["status"] = "same-file"
            drift_items.append(item)
            continue
        local_hash, local_lines, _ = _normalized_text_sha256(resolved)
        repo_hash, repo_lines, _ = _normalized_text_sha256(repo_path)
        item.update({
            "localSha256": local_hash,
            "repoSha256": repo_hash,
            "localLines": local_lines,
            "repoLines": repo_lines,
            "localMtime": _iso_mtime(resolved),
            "repoMtime": _iso_mtime(repo_path),
        })
        if local_hash == repo_hash:
            item["status"] = "in-sync"
        else:
            item["status"] = "drifted"
            warnings.append(
                f"规则 {rule['id']} 与仓库同名文件不一致：{resolved.as_posix()} ({local_lines} 行, {local_hash}) "
                f"vs {repo_path.as_posix()} ({repo_lines} 行, {repo_hash})；"
                f"先运行 rules diff --id {rule['id']} 确认保留哪边"
            )
        drift_items.append(item)

    untracked_repo_rules = sorted(
        repo_rules[name].as_posix() for name in repo_rules if name not in matched_names
    )
    return drift_items, warnings, untracked_repo_rules


def find_alternate_rule_refs(text: str, rule_path: Path, *, base_dir: Path, depth: int = 1, _seen: set[str] | None = None) -> list[str]:
    """Detect references to another copy sharing the same filename (e.g. stale local copy)."""
    if _seen is None:
        _seen = set()
    target_name = re.escape(rule_path.name)
    try:
        canonical = rule_path.resolve()
    except OSError:
        canonical = rule_path
    ref_re = re.compile(rf"(?i)(?:[A-Za-z]:[\\/]|~[\\/]|\.?\.?[\\/])[^\s`'\"<>|()\[\]{{}};,]*?{target_name}(?=$|[\s`'\"<>|()\[\]{{}};,:])")
    found: list[str] = []
    for match in ref_re.finditer(text):
        raw = match.group(0)
        cand = Path(raw.replace("%USERPROFILE%", str(Path.home()))).expanduser()
        if not cand.is_absolute():
            cand = base_dir / cand
        try:
            cand = cand.resolve()
        except OSError:
            cand = Path(os.path.normpath(str(cand)))
        if not same_path(cand, canonical):
            key = os.path.normcase(cand.as_posix())
            if key not in _seen:
                _seen.add(key)
                found.append(cand.as_posix())
    if depth <= 0:
        return found
    for match in AT_INCLUDE_RE.finditer(text):
        inc_raw = match.group(1).strip()
        inc_path = Path(inc_raw.replace("%USERPROFILE%", str(Path.home()))).expanduser()
        if not inc_path.is_absolute():
            inc_path = (base_dir / inc_path).resolve()
        if inc_path.is_file():
            try:
                inc_text = inc_path.read_text(encoding="utf-8-sig")
            except OSError:
                continue
            found.extend(find_alternate_rule_refs(inc_text, rule_path, base_dir=inc_path.parent, depth=depth - 1, _seen=_seen))
    return found


def rules_sync(args):
    repo = args.repo.resolve(strict=True)
    local_data = load_local_config(repo, args.local_config)
    shared_rules = resolve_shared_rules(repo, local_data)
    targets = resolve_agents(
        repo,
        local_override=args.local_config,
        codex_skills_root=args.codex_skills_root,
        selected=args.agent or None,
    )

    missing_sources = [r["path"] for r in shared_rules if not r["exists"]]
    rule_drift, warnings, untracked_repo_rules = inspect_rule_drift(repo, shared_rules)
    report = {}
    has_errors = bool(missing_sources)
    for name, info in sorted(targets.items()):
        rule_file: Path | None = info.get("ruleFile")
        rule_mode = info.get("ruleMode") or "marker-block"
        if not rule_file:
            continue
        applicable = [r for r in shared_rules if r["exists"] and (not r["agents"] or name in r["agents"])]
        existing_text = rule_file.read_text(encoding="utf-8-sig") if rule_file.is_file() else ""
        unmanaged_text = strip_managed_rules_block(existing_text)

        already_referenced = []
        needed = []
        alternate_refs = {}
        for rule in applicable:
            if text_references_rule(unmanaged_text, rule["resolvedPath"], base_dir=rule_file.parent):
                already_referenced.append(rule["id"])
            else:
                needed.append(rule)
            alt = find_alternate_rule_refs(unmanaged_text, rule["resolvedPath"], base_dir=rule_file.parent)
            if alt:
                alternate_refs[rule["id"]] = alt
                warnings.append(
                    f"[{name}] {rule_file.as_posix()} 仍引用了另一份同名规则副本 {rule['id']}：{', '.join(alt)}"
                    f"（当前配置信源为 {rule['resolvedPath'].as_posix()}）"
                )

        new_text = compute_rule_file_update(existing_text, needed, rule_mode)
        changed = new_text != existing_text
        if args.apply and changed:
            rule_file.parent.mkdir(parents=True, exist_ok=True)
            rule_file.write_text(new_text, encoding="utf-8")

        report[name] = {
            "ruleFile": str(rule_file),
            "ruleMode": rule_mode,
            "exists": rule_file.is_file(),
            "alreadyReferenced": already_referenced,
            "managedRules": [r["id"] for r in needed],
            "alternateRefs": alternate_refs,
            "status": "updated" if (args.apply and changed) else ("would-update" if changed else "up-to-date"),
        }

    print(json.dumps({
        "apply": args.apply,
        "missingRuleSources": missing_sources,
        "ruleDrift": rule_drift,
        "untrackedRepoRules": untracked_repo_rules,
        "warnings": warnings,
        "agents": report,
    }, ensure_ascii=False, indent=2))
    return 1 if has_errors else 0


def rules_validate(args):
    repo = args.repo.resolve(strict=True)
    local_data = load_local_config(repo, args.local_config)
    shared_rules = resolve_shared_rules(repo, local_data)
    targets = resolve_agents(
        repo,
        local_override=args.local_config,
        codex_skills_root=args.codex_skills_root,
        selected=args.agent or None,
    )

    issues = []
    for r in shared_rules:
        if not r["exists"]:
            issues.append(f"共享规则源文件不存在：{r['resolvedPath']}")

    rule_drift, warnings, untracked_repo_rules = inspect_rule_drift(repo, shared_rules)
    if args.strict:
        for item in rule_drift:
            if item["status"] == "drifted":
                issues.append(f"共享规则与仓库同名文件漂移：{item['id']} ({item['path']} vs {item['repoPath']})")

    agent_reports = {}
    for name, info in sorted(targets.items()):
        rule_file: Path | None = info.get("ruleFile")
        if not rule_file:
            continue
        applicable = [r for r in shared_rules if r["exists"] and (not r["agents"] or name in r["agents"])]
        existing_text = rule_file.read_text(encoding="utf-8-sig") if rule_file.is_file() else ""
        unmanaged_text = strip_managed_rules_block(existing_text)
        covered = []
        missing = []
        alternate_refs = {}
        for rule in applicable:
            if rule_file.is_file() and text_references_rule(existing_text, rule["resolvedPath"], base_dir=rule_file.parent):
                covered.append(rule["id"])
            else:
                missing.append(rule["id"])
                issues.append(f"[{name}] 全局规则入口缺少指针 {rule['id']}：{rule_file}")
            if rule_file.is_file():
                alt = find_alternate_rule_refs(unmanaged_text, rule["resolvedPath"], base_dir=rule_file.parent)
                if alt:
                    alternate_refs[rule["id"]] = alt
                    warnings.append(
                        f"[{name}] {rule_file.as_posix()} 仍引用了另一份同名规则副本 {rule['id']}：{', '.join(alt)}"
                        f"（当前配置信源为 {rule['resolvedPath'].as_posix()}）"
                    )
        agent_reports[name] = {
            "ruleFile": str(rule_file),
            "covered": covered,
            "missing": missing,
            "alternateRefs": alternate_refs,
        }

    print(json.dumps({
        "status": "failed" if issues else "ok",
        "issues": issues,
        "warnings": warnings,
        "ruleDrift": rule_drift,
        "untrackedRepoRules": untracked_repo_rules,
        "agents": agent_reports,
    }, ensure_ascii=False, indent=2))
    return 1 if issues else 0


def rules_diff(args):
    repo = args.repo.resolve(strict=True)
    local_data = load_local_config(repo, args.local_config)
    shared_rules = resolve_shared_rules(repo, local_data)
    wanted = set(args.id or [])
    drift_items, _, _ = inspect_rule_drift(repo, shared_rules)
    diffs = []
    for item in drift_items:
        if wanted and item["id"] not in wanted:
            continue
        if item["status"] != "drifted":
            continue
        local_path = Path(item["path"])
        repo_path = Path(item["repoPath"])
        _, _, local_text = _normalized_text_sha256(local_path)
        _, _, repo_text = _normalized_text_sha256(repo_path)
        unified = "".join(
            difflib.unified_diff(
                local_text.splitlines(keepends=True),
                repo_text.splitlines(keepends=True),
                fromfile=item["path"],
                tofile=item["repoPath"],
            )
        )
        diffs.append({**item, "diff": unified})
    print(json.dumps({"count": len(diffs), "diffs": diffs}, ensure_ascii=False, indent=2))
    return 0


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

    linked_report = None
    if not args.no_link:
        local_cfg = local_config_path(root, args.local_config)
        if not local_cfg.is_file():
            agents_init(argparse.Namespace(
                repo=root,
                agents=args.agents,
                local_config=args.local_config,
                codex_skills_root=args.codex_skills_root,
            ))
        source, _, _ = paths(root)
        selected = [item.strip() for item in args.agents.split(",") if item.strip()] if args.agents else None
        targets = resolve_agents(root, local_override=args.local_config, codex_skills_root=args.codex_skills_root, selected=selected)
        linked_report = {}
        for name, info in sorted(targets.items()):
            linked_report[name] = run_migrate_for_agent(source, info["skillsRoot"], agent_id=name, apply=True)

    print(json.dumps({"status": "ok", "repo": str(root), "linked": linked_report}, ensure_ascii=False, indent=2))
    return 0


def validate(args):
    repo = args.repo.resolve(strict=True)
    source, discovery, _ = paths(repo)
    if args.codex_skills_root:
        discovery = args.codex_skills_root / "personal"

    if not args.all_agents and not args.agent:
        manifest = json.loads((repo / "skill-links.json").read_text(encoding="utf-8-sig"))
        issues = []
        for item in source.iterdir():
            if item.is_dir():
                entry = discovery / item.name
                if not is_link(entry) or not entry.exists() or entry.resolve() != item.resolve():
                    issues.append(f"缺失或不匹配的链接：{entry}")
        if discovery.exists():
            for item in discovery.iterdir():
                if item.is_dir() and not (source / item.name).is_dir() and item.name not in manifest.get("localOnlySkills", []):
                    issues.append(f"未登记的本地 Skill：{item}")
        for value in manifest.get("legacyPaths", []):
            old = resolve(repo, value)
            if os.path.lexists(old):
                issues.append(f"旧入口仍存在：{old}")
        print(json.dumps({"status": "failed" if issues else "ok", "issues": issues}, ensure_ascii=False, indent=2))
        return 1 if issues else 0

    targets = resolve_agents(
        repo,
        local_override=args.local_config,
        codex_skills_root=args.codex_skills_root,
        selected=args.agent or None,
    )
    local_data = load_local_config(repo, args.local_config)
    agent_reports = {}
    issues = []
    for name, info in sorted(targets.items()):
        detail = inspect_agent_directory(source, info["skillsRoot"])
        extras = resolve_extra_skills(repo, local_data, name)
        if extras:
            extra_detail = inspect_extra_skills_for_agent(extras, info["skillsRoot"])
            detail["extraSkills"] = extra_detail
            for missing_name in extra_detail["missing"]:
                issues.append(f"[{name}] 缺失 extraSkill 链接：{info['skillsRoot'] / missing_name}")
            for conflict in extra_detail["conflicts"]:
                issues.append(f"[{name}] extraSkill 链接冲突：{conflict['entry']}")
            for broken in extra_detail["broken"]:
                issues.append(f"[{name}] extraSkill 异常或悬空：{broken.get('entry') or broken.get('source')}")
        agent_reports[name] = detail
        for missing_name in detail["missing"]:
            issues.append(f"[{name}] 缺失链接：{info['skillsRoot'] / missing_name}")
        for conflict in detail["conflicts"]:
            issues.append(f"[{name}] 链接冲突：{conflict['entry']}")
        for broken in detail["brokenRepoLinks"]:
            issues.append(f"[{name}] 悬空死链：{broken['entry']} -> {broken['target']}")
    print(json.dumps({
        "status": "failed" if issues else "ok",
        "issues": issues,
        "agents": agent_reports,
    }, ensure_ascii=False, indent=2))
    return 1 if issues else 0


def reconcile(args):
    repo = args.repo.resolve(strict=True)
    source, discovery, _ = paths(repo)
    if args.codex_skills_root:
        discovery = args.codex_skills_root / "personal"
    manifest_path = repo / "skill-links.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    existing = {p.name for p in source.iterdir() if p.is_dir()}
    legacy = {resolve(repo, p).absolute() for p in manifest.get("legacyPaths", [])}
    local_only = sorted(p.name for p in discovery.iterdir() if p.is_dir() and p.name not in existing and p.absolute() not in legacy) if discovery.exists() else []
    if local_only != manifest.get("localOnlySkills", []):
        status = run(git(), "-C", str(repo), "status", "--porcelain", "--", "skill-links.json").stdout
        if status.strip():
            raise RuntimeError("skill-links.json 有本地改动，不自动覆盖")
        manifest["localOnlySkills"] = local_only
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已更新本地清单：{manifest_path}")
    return validate(argparse.Namespace(
        repo=repo,
        codex_skills_root=args.codex_skills_root,
        all_agents=False,
        agent=[],
        local_config=getattr(args, "local_config", None),
    ))


def rename(args):
    valid_name(args.old)
    valid_name(args.new)
    if args.old == args.new:
        raise RuntimeError("新旧名称相同")
    repo = args.repo.resolve(strict=True)
    source, discovery, backup = paths(repo)
    old, new = source / args.old, source / args.new
    old_resolved = old.resolve()
    if not old.is_dir() or is_link(old) or os.path.lexists(new):
        raise RuntimeError("源不存在、源为链接或新名称冲突")

    agent_roots = all_known_agent_roots(repo, local_override=args.local_config, codex_skills_root=args.codex_skills_root)
    to_migrate: list[tuple[str, Path, Path]] = []
    for agent_name, root in sorted(agent_roots.items()):
        old_link = root / args.old
        new_link = root / args.new
        if os.path.lexists(new_link):
            raise RuntimeError(f"[{agent_name}] 新名称入口已存在冲突：{new_link}")
        if os.path.lexists(old_link):
            if not is_link(old_link) or not same_path(read_link_target(old_link), old_resolved):
                raise RuntimeError(f"[{agent_name}] 旧发现入口不匹配，保留原状：{old_link}")
            to_migrate.append((agent_name, old_link, new_link))

    skill = old / "SKILL.md"
    text = skill.read_bytes().decode("utf-8")
    replaced, count = re.subn(r"(?m)^name:[ \t]*['\"]?" + re.escape(args.old) + r"['\"]?[ \t]*\r?$", "name: " + args.new, text, count=1)
    if count != 1:
        raise RuntimeError("Skill 名称与目录不一致")

    migrated_links = []
    backups = []
    for agent_name, old_link, _ in to_migrate:
        if agent_name == "codex":
            backup.mkdir(parents=True, exist_ok=True)
            backup_link = backup / f"{args.old}-{time.time_ns()}"
            try:
                old_link.rename(backup_link)
                backups.append(str(backup_link))
            except OSError:
                remove_link(old_link)
        else:
            remove_link(old_link)

    old.rename(new)
    (new / "SKILL.md").write_bytes(replaced.encode("utf-8"))

    # Recreate links in every agent that had the old link (and ensure codex has it)
    recreate_targets = list(to_migrate)
    if not any(name == "codex" for name, _, _ in recreate_targets):
        recreate_targets.append(("codex", discovery / args.old, discovery / args.new))

    for agent_name, _, new_link in recreate_targets:
        new_link.parent.mkdir(parents=True, exist_ok=True)
        junction(new_link, new)
        if not same_path(new_link.resolve(strict=True), new.resolve(strict=True)):
            raise RuntimeError(f"[{agent_name}] 新链接目标校验失败：{new_link}")
        migrated_links.append({"agent": agent_name, "destination": str(new_link), "source": str(new)})

    print(json.dumps({
        "status": "renamed",
        "old": str(old),
        "new": str(new),
        "backups": backups,
        "migratedLinks": migrated_links,
    }, ensure_ascii=False, indent=2))
    return 0


def delete(args):
    valid_name(args.name)
    repo = args.repo.resolve(strict=True)
    source, discovery, backup = paths(repo)
    root = source / args.name
    local_only = False
    if not root.is_dir() and args.allow_local_only:
        root = discovery / args.name
        local_only = True
    if not root.is_dir() or is_link(root):
        raise RuntimeError("未找到普通 Skill 源目录；不处理链接")
    root_resolved = root.resolve()

    agent_roots = all_known_agent_roots(repo, local_override=args.local_config, codex_skills_root=args.codex_skills_root)
    links: list[tuple[str, Path]] = []
    preserved: list[dict] = []
    seen_entries: set[str] = set()
    for agent_name, directory in sorted(agent_roots.items()):
        entry = directory / args.name
        key = os.path.normcase(os.path.normpath(str(entry)))
        if key in seen_entries or same_path(entry, root):
            continue
        seen_entries.add(key)
        if not os.path.lexists(entry):
            continue
        if is_link(entry) and same_path(read_link_target(entry), root_resolved):
            links.append((agent_name, entry))
        else:
            preserved.append({"agent": agent_name, "entry": str(entry), "reason": "mismatched target or ordinary directory"})

    backup_path = backup / f"{args.name}-{time.time_ns()}"
    print(json.dumps({
        "source": str(root),
        "backup": str(backup_path),
        "links": [{"agent": a, "path": str(p)} for a, p in links],
        "preserved": preserved,
        "apply": args.apply,
    }, ensure_ascii=False, indent=2))
    if not args.apply:
        return 0

    manifest_path = repo / "skill-links.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig")) if manifest_path.is_file() else {}
    if not local_only and not args.allow_dirty:
        status = run(git(), "-C", str(repo), "status", "--porcelain", "--", str(root)).stdout
        if status.strip():
            raise RuntimeError("目标 Skill 有本地改动，停止删除（如确认清理未提交测试 Skill，请显式加 --allow-dirty）")
    if any(is_link(item) for item in root.rglob("*")):
        raise RuntimeError("源包含链接，停止删除以避免跨目录操作")

    backup.mkdir(parents=True, exist_ok=True)
    shutil.copytree(root, backup_path)

    def hashes(folder: Path):
        return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*") if p.is_file()}

    if not (backup_path / "SKILL.md").is_file() or hashes(root) != hashes(backup_path):
        raise RuntimeError("备份校验失败；未删除源")

    for _, entry in links:
        if not is_link(entry) or not same_path(read_link_target(entry), root_resolved):
            raise RuntimeError(f"入口发生变化：{entry}")
        remove_link(entry)
    shutil.rmtree(root)
    if args.name in manifest.get("localOnlySkills", []):
        manifest["localOnlySkills"].remove(args.name)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("删除完成")
    return 0


def github_slug(url: str) -> str | None:
    match = re.fullmatch(r"(?:https?://github\.com/|ssh://git@github\.com/|git@github\.com:)([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?", url.strip(), re.IGNORECASE)
    return f"{match.group(1)}/{match.group(2)}" if match else None


def repository_slug(repo: Path) -> str | None:
    try:
        url = config(repo).get("repository", {}).get("url", "")
    except FileNotFoundError:
        url = ""
    if not url:
        url = run(git(), "-C", str(repo), "remote", "get-url", "origin").stdout.strip()
    return github_slug(url)


def github_description(repo: Path, offline: bool = False, description: str | None = None) -> dict:
    if description is not None:
        if not description.strip() or len(description) > 350 or SECRET_SCAN_RE.search(description):
            raise ValueError("Description must be nonempty, at most 350 characters, and contain no secrets")
    slug = repository_slug(repo)
    result = {"repoSlug": slug, "isGitHub": bool(slug), "description": None, "status": "skipped"}
    if offline or not slug:
        return result
    gh = shutil.which("gh")
    if not gh:
        raise RuntimeError("gh is unavailable; use an authenticated browser to manage the GitHub description")
    def read_description():
        return json.loads(run(gh, "repo", "view", slug, "--json", "description,url", timeout=15).stdout)["description"]
    previous = read_description()
    result.update(description=previous, status="ok")
    if description is not None:
        run(gh, "repo", "edit", slug, "--description", description, timeout=15)
        current = read_description()
        result.update(previousDescription=previous, description=current, updated=current == description)
        if current != description:
            raise RuntimeError("GitHub description verification failed")
    return result


def repo_description(args):
    result = github_description(args.repo.resolve(strict=True), args.offline, args.set)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def upload_check(args):
    repo = args.repo.resolve(strict=True)
    cfg = config(repo)
    source = resolve(repo, cfg["paths"]["sourceRoot"])
    branch = cfg["repository"]["branch"]
    issues = []
    warnings = []

    current_branch = run(git(), "-C", str(repo), "branch", "--show-current").stdout.strip()
    if current_branch != branch:
        issues.append(f"当前分支为 {current_branch}，与配置分支 {branch} 不一致")

    diff_paths = [str(Path(cfg["paths"]["sourceRoot"]) / name) for name in args.skill]
    diff_check = subprocess.run([git(), "-C", str(repo), "diff", "--check", "--", *diff_paths], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if diff_check.returncode != 0:
        issues.append(f"git diff --check 存在空白问题：{diff_check.stdout.strip()}")

    remote_state = "skipped"
    if not args.offline:
        try:
            ls_out = run(git(), "-C", str(repo), "ls-remote", "origin", f"refs/heads/{branch}", timeout=10).stdout.strip()
            if ls_out:
                remote_sha = ls_out.split()[0]
                anc = subprocess.run([git(), "-C", str(repo), "merge-base", "--is-ancestor", remote_sha, "HEAD"], capture_output=True)
                if anc.returncode != 0:
                    issues.append(f"远端分支 origin/{branch} ({remote_sha[:7]}) 已前进或分叉，请先同步")
                    remote_state = "diverged_or_behind"
                else:
                    remote_state = "ok"
            else:
                remote_state = "unborn_remote"
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            warnings.append(f"无法检查远端提交：{exc}")
            remote_state = "unreachable"

    github_repo = None
    github_description_value = None
    try:
        github_repo = repository_slug(repo)
        if github_repo and not args.offline and shutil.which("gh"):
            github_description_value = github_description(repo)["description"]
            warnings.append("Review the GitHub repository description against the current skill inventory.")
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        warnings.append(f"Could not read GitHub repository description: {exc}")

    target_skills = list(args.skill) if args.skill else []
    if not target_skills:
        porcelain = run(git(), "-C", str(repo), "status", "--porcelain", "--", cfg["paths"]["sourceRoot"]).stdout
        src_prefix = cfg["paths"]["sourceRoot"].replace("\\", "/").rstrip("/") + "/"
        found = set()
        for line in porcelain.splitlines():
            rel = line[3:].strip().strip('"')
            if " -> " in rel:
                rel = rel.split(" -> ", 1)[1].strip('"')
            if rel.startswith(src_prefix):
                found.add(rel[len(src_prefix):].split("/", 1)[0])
        target_skills = sorted(found)

    migration = load_migration_module()
    checked_skills = []
    for skill_name in target_skills:
        skill_dir = source / skill_name
        if not skill_dir.is_dir():
            issues.append(f"待检查 Skill 不存在：{skill_dir}")
            continue
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.is_file():
            issues.append(f"缺少 SKILL.md：{skill_dir}")
            continue
        parsed_name, _ = migration.parse_frontmatter(skill_md.read_text(encoding="utf-8-sig"))
        if parsed_name != skill_name:
            issues.append(f"SKILL.md frontmatter name ({parsed_name!r}) 与目录名 {skill_name!r} 不一致")
        for f in skill_dir.rglob("*"):
            if not f.is_file() or "__pycache__" in f.parts:
                continue
            try:
                content = f.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for m in SECRET_SCAN_RE.finditer(content):
                issues.append(f"疑似敏感信息命中：{f.relative_to(repo).as_posix()} ({m.group(0)[:24]}...)")
        checked_skills.append(skill_name)

    print(json.dumps({
        "status": "failed" if issues else "ok",
        "branch": current_branch,
        "remote": remote_state,
        "githubRepo": github_repo,
        "githubDescription": github_description_value,
        "skills": checked_skills,
        "issues": issues,
        "warnings": warnings,
    }, ensure_ascii=False, indent=2))
    return 1 if issues else 0


def hooks_list_cmd(args):
    repo = args.repo.resolve(strict=True)
    local_data = load_local_config(repo, args.local_config)
    report = load_hooks_module().hooks_list(repo, local_data)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def hooks_sync_cmd(args):
    repo = args.repo.resolve(strict=True)
    _, _, backup_root = paths(repo)
    local_data = load_local_config(repo, args.local_config)
    targets = resolve_agents(
        repo,
        local_override=args.local_config,
        codex_skills_root=args.codex_skills_root,
        selected=args.agent or None,
    )
    report, code = load_hooks_module().hooks_sync(
        repo,
        local_data,
        targets,
        backup_root,
        selected_hooks=args.hook or None,
        apply=args.apply,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


def hooks_validate_cmd(args):
    repo = args.repo.resolve(strict=True)
    local_data = load_local_config(repo, args.local_config)
    targets = resolve_agents(
        repo,
        local_override=args.local_config,
        codex_skills_root=args.codex_skills_root,
        selected=args.agent or None,
    )
    report, code = load_hooks_module().hooks_validate(
        repo,
        local_data,
        targets,
        selected_hooks=args.hook or None,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


def hooks_remove_cmd(args):
    repo = args.repo.resolve(strict=True)
    _, _, backup_root = paths(repo)
    targets = resolve_agents(
        repo,
        local_override=args.local_config,
        codex_skills_root=args.codex_skills_root,
        selected=args.agent or None,
    )
    report, code = load_hooks_module().hooks_remove(
        repo,
        args.id,
        targets,
        backup_root,
        apply=args.apply,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


PROFILE_SENSITIVE_KEYWORDS = ("bbk", "company", "secret", "token", "credential", "password", "private", "internal")
PROFILE_DRIVE_PATH_RE = re.compile(r"^[a-zA-Z]:[\\/]")


def _portable_path(repo: Path, raw_path: str, *, include_home: bool = False) -> tuple[str | None, str | None]:
    """Convert a local path to a repo-relative POSIX path (or ~/ path when opted in)."""
    resolved = resolve(repo, raw_path)
    repo_root = repo.resolve()
    try:
        rel = resolved.resolve().relative_to(repo_root)
        return rel.as_posix(), None
    except ValueError:
        pass
    if not include_home:
        return None, "external-local-path"
    home_root = Path.home().resolve()
    try:
        rel_home = resolved.resolve().relative_to(home_root)
    except ValueError:
        return None, "outside-repo-and-home"
    candidate = "~/" + rel_home.as_posix()
    lower = candidate.lower()
    if any(kw in lower for kw in PROFILE_SENSITIVE_KEYWORDS):
        return None, "sensitive-keyword"
    return candidate, None


def _profile_path(repo: Path, override: Path | None = None) -> Path:
    return override.expanduser().resolve() if override else (repo / "nacos.profile.json")


def _is_machine_local_option(repo: Path, value: object) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text:
        return False
    if PROFILE_DRIVE_PATH_RE.match(text) or text.startswith(("\\\\", "/")):
        try:
            resolve(repo, text).resolve().relative_to(repo.resolve())
            return False
        except ValueError:
            return True
    return False


def profile_export(args):
    repo = args.repo.resolve(strict=True)
    local_data = load_local_config(repo, args.local_config)
    if not local_data:
        raise RuntimeError(f"未找到本机配置文件：{local_config_path(repo, args.local_config)}")

    exported_extras = []
    exported_rules = []
    exported_hooks = []
    skipped = []
    stripped_options = []

    for item in local_data.get("extraSkills") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        src_raw = str(item.get("source") or "").strip()
        if not name or not src_raw:
            continue
        portable, reason = _portable_path(repo, src_raw, include_home=args.include_home)
        if not portable:
            skipped.append({"kind": "extraSkill", "name": name, "source": src_raw, "reason": reason})
            continue
        resolved = resolve(repo, src_raw)
        if not (resolved / "SKILL.md").is_file():
            skipped.append({"kind": "extraSkill", "name": name, "source": src_raw, "reason": "missing-skill-md"})
            continue
        entry = {"name": name, "source": portable}
        if isinstance(item.get("agents"), list) and item["agents"]:
            entry["agents"] = item["agents"]
        exported_extras.append(entry)

    for item in local_data.get("sharedRules") or []:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("id") or "").strip()
        path_raw = str(item.get("path") or "").strip()
        if not rid or not path_raw:
            continue
        portable, reason = _portable_path(repo, path_raw, include_home=args.include_home)
        if not portable:
            skipped.append({"kind": "sharedRule", "id": rid, "path": path_raw, "reason": reason})
            continue
        if not resolve(repo, path_raw).is_file():
            skipped.append({"kind": "sharedRule", "id": rid, "path": path_raw, "reason": "missing-file"})
            continue
        entry = {
            "id": rid,
            "title": str(item.get("title") or rid).strip(),
            "path": portable,
        }
        if item.get("when"):
            entry["when"] = str(item["when"]).strip()
        if item.get("note"):
            note = str(item["note"]).strip()
            repo_posix = repo.resolve().as_posix().rstrip("/")
            note = note.replace(repo_posix + "/", "").replace(str(repo.resolve()).rstrip("\\/") + "\\", "")
            entry["note"] = note
        if isinstance(item.get("agents"), list) and item["agents"]:
            entry["agents"] = item["agents"]
        exported_rules.append(entry)

    for item in local_data.get("managedHooks") or []:
        if not isinstance(item, dict):
            continue
        hid = str(item.get("id") or "").strip()
        if not hid:
            continue
        entry = {"id": hid, "enabled": bool(item.get("enabled", True))}
        if isinstance(item.get("agents"), list) and item["agents"]:
            entry["agents"] = item["agents"]
        raw_opts = item.get("options")
        if isinstance(raw_opts, dict):
            clean_opts = {}
            for k, v in raw_opts.items():
                if _is_machine_local_option(repo, v):
                    stripped_options.append({"hook": hid, "option": k, "reason": "machine-local-path"})
                    continue
                clean_opts[k] = v
            if clean_opts:
                entry["options"] = clean_opts
        exported_hooks.append(entry)

    payload = {
        "schemaVersion": 1,
        "extraSkills": exported_extras,
        "sharedRules": exported_rules,
        "managedHooks": exported_hooks,
    }
    out_path = _profile_path(repo, args.profile)
    if args.apply:
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    print(json.dumps({
        "profilePath": str(out_path),
        "apply": args.apply,
        "exported": payload,
        "skipped": skipped,
        "strippedOptions": stripped_options,
    }, ensure_ascii=False, indent=2))
    return 0


def profile_apply(args):
    repo = args.repo.resolve(strict=True)
    in_path = _profile_path(repo, args.profile)
    if not in_path.is_file():
        raise RuntimeError(f"未找到共享配置文件：{in_path}")
    profile = json.loads(in_path.read_text(encoding="utf-8-sig"))
    if not isinstance(profile, dict):
        raise RuntimeError(f"共享配置文件不是 JSON 对象：{in_path}")

    local_path = local_config_path(repo, args.local_config)
    local_data = load_local_config(repo, args.local_config)
    if not local_data and args.apply:
        agents_init(argparse.Namespace(
            repo=repo,
            agents="",
            local_config=args.local_config,
            codex_skills_root=args.codex_skills_root,
        ))
        local_data = load_local_config(repo, args.local_config)

    added = {"extraSkills": [], "sharedRules": [], "managedHooks": []}
    updated = {"managedHooks": []}
    preserved = {"extraSkills": [], "sharedRules": [], "managedHooks": []}

    extras = list(local_data.get("extraSkills") or []) if isinstance(local_data.get("extraSkills"), list) else []
    extra_by_name = {str(x.get("name")): x for x in extras if isinstance(x, dict) and x.get("name")}
    for item in profile.get("extraSkills") or []:
        if not isinstance(item, dict) or not item.get("name") or not item.get("source"):
            continue
        name = str(item["name"])
        if name in extra_by_name:
            preserved["extraSkills"].append(name)
            continue
        extras.append(dict(item))
        extra_by_name[name] = item
        added["extraSkills"].append(name)

    rules = list(local_data.get("sharedRules") or []) if isinstance(local_data.get("sharedRules"), list) else []
    rule_by_id = {str(x.get("id")): x for x in rules if isinstance(x, dict) and x.get("id")}
    for item in profile.get("sharedRules") or []:
        if not isinstance(item, dict) or not item.get("id") or not item.get("path"):
            continue
        rid = str(item["id"])
        if rid in rule_by_id:
            preserved["sharedRules"].append(rid)
            continue
        rules.append(dict(item))
        rule_by_id[rid] = item
        added["sharedRules"].append(rid)

    hooks = list(local_data.get("managedHooks") or []) if isinstance(local_data.get("managedHooks"), list) else []
    hook_by_id = {str(x.get("id")): x for x in hooks if isinstance(x, dict) and x.get("id")}
    for item in profile.get("managedHooks") or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        hid = str(item["id"])
        if hid in hook_by_id:
            existing = hook_by_id[hid]
            existing_opts = existing.get("options") if isinstance(existing.get("options"), dict) else {}
            merged_missing = False
            if isinstance(item.get("options"), dict):
                for k, v in item["options"].items():
                    if k not in existing_opts:
                        existing_opts[k] = v
                        merged_missing = True
                if merged_missing:
                    existing["options"] = existing_opts
            if merged_missing:
                updated["managedHooks"].append(hid)
            else:
                preserved["managedHooks"].append(hid)
            continue
        hooks.append(dict(item))
        hook_by_id[hid] = item
        added["managedHooks"].append(hid)

    if args.apply:
        local_data.setdefault("schemaVersion", 1)
        local_data.setdefault("agents", {})
        local_data.setdefault("localOnlySkills", {})
        local_data["extraSkills"] = extras
        local_data["sharedRules"] = rules
        local_data["managedHooks"] = hooks
        local_path.parent.mkdir(parents=True, exist_ok=True)
        local_path.write_text(json.dumps(local_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    sync_exit = 0
    if args.apply and args.sync:
        rc1 = agents_link(argparse.Namespace(
            repo=repo, agent=[], skill=[], exclude=[], apply=True,
            local_config=args.local_config, codex_skills_root=args.codex_skills_root,
        ))
        rc2 = rules_sync(argparse.Namespace(
            repo=repo, agent=[], apply=True,
            local_config=args.local_config, codex_skills_root=args.codex_skills_root,
        ))
        rc3 = hooks_sync_cmd(argparse.Namespace(
            repo=repo, agent=[], hook=[], apply=True,
            local_config=args.local_config, codex_skills_root=args.codex_skills_root,
        ))
        sync_exit = 1 if any(rc != 0 for rc in (rc1, rc2, rc3)) else 0

    print(json.dumps({
        "profilePath": str(in_path),
        "localConfigPath": str(local_path),
        "apply": args.apply,
        "synced": bool(args.apply and args.sync),
        "added": added,
        "updated": updated,
        "preserved": preserved,
    }, ensure_ascii=False, indent=2))
    return sync_exit


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("probe")
    p.add_argument("--url", required=True)
    p.add_argument("--timeout", type=int, default=8)
    p.set_defaults(fn=probe)

    p = sub.add_parser("bootstrap")
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--url", default="")
    p.add_argument("--branch", default="main")
    p.add_argument("--visibility", choices=["private", "public"], default="private")
    p.add_argument("--offline", action="store_true")
    p.add_argument("--create", action="store_true")
    p.add_argument("--github-name")
    p.add_argument("--timeout", type=int, default=8)
    p.add_argument("--agents", default="", help="Comma-separated agent IDs to initialize and link")
    p.add_argument("--no-link", action="store_true", help="Clone/init repo without creating agent links")
    p.add_argument("--local-config", type=Path)
    p.add_argument("--codex-skills-root", type=Path)
    p.set_defaults(fn=bootstrap)

    p_agents = sub.add_parser("agents")
    agents_sub = p_agents.add_subparsers(dest="agents_command", required=True)

    pa = agents_sub.add_parser("detect")
    pa.add_argument("--repo", type=Path, required=True)
    pa.add_argument("--local-config", type=Path)
    pa.add_argument("--codex-skills-root", type=Path)
    pa.set_defaults(fn=agents_detect)

    pa = agents_sub.add_parser("init")
    pa.add_argument("--repo", type=Path, required=True)
    pa.add_argument("--agents", default="", help="Comma-separated agent IDs (default: auto-detected installed agents)")
    pa.add_argument("--local-config", type=Path)
    pa.add_argument("--codex-skills-root", type=Path)
    pa.set_defaults(fn=agents_init)

    pa = agents_sub.add_parser("link")
    pa.add_argument("--repo", type=Path, required=True)
    pa.add_argument("--agent", action="append", default=[], help="Target agent ID; repeat or omit for all enabled agents")
    pa.add_argument("--skill", action="append", default=[], help="Only link specified skill name(s)")
    pa.add_argument("--exclude", action="append", default=[], help="Skip specified skill name(s)")
    pa.add_argument("--apply", action="store_true")
    pa.add_argument("--local-config", type=Path)
    pa.add_argument("--codex-skills-root", type=Path)
    pa.set_defaults(fn=agents_link)

    p_rules = sub.add_parser("rules")
    rules_sub = p_rules.add_subparsers(dest="rules_command", required=True)

    pr = rules_sub.add_parser("sync")
    pr.add_argument("--repo", type=Path, required=True)
    pr.add_argument("--agent", action="append", default=[], help="Target agent ID; repeat or omit for all enabled agents")
    pr.add_argument("--apply", action="store_true")
    pr.add_argument("--local-config", type=Path)
    pr.add_argument("--codex-skills-root", type=Path)
    pr.set_defaults(fn=rules_sync)

    pr = rules_sub.add_parser("validate")
    pr.add_argument("--repo", type=Path, required=True)
    pr.add_argument("--agent", action="append", default=[], help="Target agent ID; repeat or omit for all enabled agents")
    pr.add_argument("--strict", action="store_true", help="Fail if a sharedRule diverges from <repo>/prompts/rules/<name>")
    pr.add_argument("--local-config", type=Path)
    pr.add_argument("--codex-skills-root", type=Path)
    pr.set_defaults(fn=rules_validate)

    pr = rules_sub.add_parser("diff")
    pr.add_argument("--repo", type=Path, required=True)
    pr.add_argument("--id", action="append", default=[], help="Filter by sharedRule id")
    pr.add_argument("--local-config", type=Path)
    pr.set_defaults(fn=rules_diff)

    p_hooks = sub.add_parser("hooks")
    hooks_sub = p_hooks.add_subparsers(dest="hooks_command", required=True)

    ph = hooks_sub.add_parser("list")
    ph.add_argument("--repo", type=Path, required=True)
    ph.add_argument("--local-config", type=Path)
    ph.set_defaults(fn=hooks_list_cmd)

    ph = hooks_sub.add_parser("sync")
    ph.add_argument("--repo", type=Path, required=True)
    ph.add_argument("--agent", action="append", default=[], help="Target agent ID; repeat or omit for all enabled agents")
    ph.add_argument("--hook", action="append", default=[], help="Target hook ID; repeat or omit for all enabled managedHooks")
    ph.add_argument("--apply", action="store_true")
    ph.add_argument("--local-config", type=Path)
    ph.add_argument("--codex-skills-root", type=Path)
    ph.set_defaults(fn=hooks_sync_cmd)

    ph = hooks_sub.add_parser("validate")
    ph.add_argument("--repo", type=Path, required=True)
    ph.add_argument("--agent", action="append", default=[], help="Target agent ID; repeat or omit for all enabled agents")
    ph.add_argument("--hook", action="append", default=[], help="Target hook ID; repeat or omit for all enabled managedHooks")
    ph.add_argument("--local-config", type=Path)
    ph.add_argument("--codex-skills-root", type=Path)
    ph.set_defaults(fn=hooks_validate_cmd)

    ph = hooks_sub.add_parser("remove")
    ph.add_argument("id")
    ph.add_argument("--repo", type=Path, required=True)
    ph.add_argument("--agent", action="append", default=[], help="Target agent ID; repeat or omit for all enabled agents")
    ph.add_argument("--apply", action="store_true")
    ph.add_argument("--local-config", type=Path)
    ph.add_argument("--codex-skills-root", type=Path)
    ph.set_defaults(fn=hooks_remove_cmd)

    p_profile = sub.add_parser("profile")
    profile_sub = p_profile.add_subparsers(dest="profile_command", required=True)

    pp = profile_sub.add_parser("export")
    pp.add_argument("--repo", type=Path, required=True)
    pp.add_argument("--profile", type=Path)
    pp.add_argument("--local-config", type=Path)
    pp.add_argument("--include-home", action="store_true", help="Also export non-sensitive paths under user home as ~/...")
    pp.add_argument("--apply", action="store_true")
    pp.set_defaults(fn=profile_export)

    pp = profile_sub.add_parser("apply")
    pp.add_argument("--repo", type=Path, required=True)
    pp.add_argument("--profile", type=Path)
    pp.add_argument("--local-config", type=Path)
    pp.add_argument("--codex-skills-root", type=Path)
    pp.add_argument("--apply", action="store_true")
    pp.add_argument("--sync", action="store_true", help="Also run agents link, rules sync, and hooks sync with --apply")
    pp.set_defaults(fn=profile_apply)

    p = sub.add_parser("validate")
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--codex-skills-root", type=Path)
    p.add_argument("--all-agents", action="store_true")
    p.add_argument("--agent", action="append", default=[])
    p.add_argument("--local-config", type=Path)
    p.set_defaults(fn=validate)

    p = sub.add_parser("reconcile")
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--codex-skills-root", type=Path)
    p.add_argument("--local-config", type=Path)
    p.set_defaults(fn=reconcile)

    p = sub.add_parser("rename")
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--local-config", type=Path)
    p.add_argument("--codex-skills-root", type=Path)
    p.set_defaults(fn=rename)

    p = sub.add_parser("delete")
    p.add_argument("name")
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--allow-local-only", action="store_true")
    p.add_argument("--allow-dirty", action="store_true")
    p.add_argument("--local-config", type=Path)
    p.add_argument("--codex-skills-root", type=Path)
    p.set_defaults(fn=delete)

    p = sub.add_parser("repo-description")
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--set")
    p.add_argument("--offline", action="store_true")
    p.set_defaults(fn=repo_description)

    p = sub.add_parser("upload-check")
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--skill", action="append", default=[])
    p.add_argument("--offline", action="store_true")
    p.set_defaults(fn=upload_check)

    args = parser.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        print(f"操作停止：{exc}", file=sys.stderr)
        sys.exit(1)
