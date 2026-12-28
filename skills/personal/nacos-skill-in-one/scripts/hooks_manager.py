"""Non-invasive cross-agent lifecycle hooks manager for nacos-skill-in-one."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Any


def normalize_posix(value: str | Path) -> str:
    return str(value).replace("\\", "/")


def expand_option_path(repo: Path, raw: str) -> Path:
    value = raw.replace("%USERPROFILE%", str(Path.home()))
    value = os.path.expandvars(value)
    path = Path(value).expanduser()
    return path if path.is_absolute() else (repo / path)


def discover_repo_hooks(repo: Path) -> dict[str, dict[str, Any]]:
    hooks_root = repo / "hooks"
    result: dict[str, dict[str, Any]] = {}
    if not hooks_root.is_dir():
        return result
    for entry in sorted(hooks_root.iterdir()):
        manifest_path = entry / "hook.json"
        if not entry.is_dir() or not manifest_path.is_file():
            continue
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            continue
        hook_id = str(data.get("id") or entry.name)
        entry_script = str(data.get("entryScript") or "")
        script_path = (entry / entry_script).resolve() if entry_script else None
        result[hook_id] = {
            "id": hook_id,
            "name": str(data.get("name") or hook_id),
            "description": str(data.get("description") or ""),
            "dir": entry.resolve(),
            "manifestPath": manifest_path.resolve(),
            "entryScript": entry_script,
            "scriptPath": script_path,
            "marker": f"hooks/{entry.name}/{entry_script}".lower() if entry_script else f"hooks/{entry.name}/".lower(),
            "defaults": data.get("defaults") if isinstance(data.get("defaults"), dict) else {},
            "agents": data.get("agents") if isinstance(data.get("agents"), dict) else {},
        }
    return result


def resolve_managed_hooks(local_data: dict[str, Any], repo_hooks: dict[str, dict[str, Any]], *, selected_ids: list[str] | None = None) -> list[dict[str, Any]]:
    raw_items = local_data.get("managedHooks")
    if not isinstance(raw_items, list):
        return []
    wanted = set(selected_ids or [])
    items: list[dict[str, Any]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        hook_id = str(raw.get("id") or "").strip()
        if not hook_id:
            continue
        if wanted and hook_id not in wanted:
            continue
        items.append({
            "id": hook_id,
            "enabled": bool(raw.get("enabled", True)),
            "agents": [str(a) for a in raw.get("agents", [])] if isinstance(raw.get("agents"), list) else None,
            "options": raw.get("options") if isinstance(raw.get("options"), dict) else {},
            "manifest": repo_hooks.get(hook_id),
        })
    return items


def _render_value(val: Any, ctx: dict[str, str]) -> Any:
    if isinstance(val, str):
        rendered = val.format(**ctx)
        if val.startswith("{") and val.endswith("}") and rendered.isdigit():
            return int(rendered)
        return rendered
    if isinstance(val, list):
        return [_render_value(v, ctx) for v in val]
    if isinstance(val, dict):
        return {k: _render_value(v, ctx) for k, v in val.items()}
    return val


def build_render_context(repo: Path, manifest: dict[str, Any], options: dict[str, Any]) -> dict[str, str]:
    merged = dict(manifest.get("defaults") or {})
    merged.update(options or {})
    python_bin = str(merged.get("python") or sys.executable)
    ctx: dict[str, str] = {
        "python": normalize_posix(python_bin),
        "script": normalize_posix(manifest["scriptPath"]) if manifest.get("scriptPath") else "",
        "hookDir": normalize_posix(manifest["dir"]),
        "repo": normalize_posix(repo.resolve()),
    }
    for key, val in merged.items():
        if key == "python":
            continue
        if key == "memoryRoot" and isinstance(val, str):
            ctx[key] = normalize_posix(expand_option_path(repo, val).resolve())
        else:
            ctx[key] = str(val)
    return ctx


def _handler_matches_marker(handler: Any, marker: str) -> bool:
    if not isinstance(handler, dict):
        return False
    cmd = str(handler.get("command") or "")
    if marker in normalize_posix(cmd).lower():
        return True
    args = handler.get("args")
    if isinstance(args, list):
        joined = " ".join(str(a) for a in args)
        if marker in normalize_posix(joined).lower():
            return True
    return False


def _upsert_grouped_events(
    hooks_obj: dict[str, Any],
    rendered_events: dict[str, Any],
    marker: str,
    *,
    wrap_flat_handlers: bool,
) -> dict[str, Any]:
    out = copy.deepcopy(hooks_obj) if isinstance(hooks_obj, dict) else {}
    for event_name, raw_entries in rendered_events.items():
        existing_list = out.get(event_name)
        groups = copy.deepcopy(existing_list) if isinstance(existing_list, list) else []

        cleaned_groups: list[dict[str, Any]] = []
        for group in groups:
            if not isinstance(group, dict):
                cleaned_groups.append(group)
                continue
            inner = group.get("hooks")
            if isinstance(inner, list):
                kept = [h for h in inner if not _handler_matches_marker(h, marker)]
                if kept:
                    new_group = copy.deepcopy(group)
                    new_group["hooks"] = kept
                    cleaned_groups.append(new_group)
            elif not _handler_matches_marker(group, marker):
                cleaned_groups.append(group)

        for item in raw_entries:
            if wrap_flat_handlers and isinstance(item, dict) and "hooks" not in item:
                cleaned_groups.append({"hooks": [item]})
            else:
                cleaned_groups.append(item)

        out[event_name] = cleaned_groups
    return out


def _remove_from_grouped_events(hooks_obj: dict[str, Any], marker: str) -> tuple[dict[str, Any], int]:
    if not isinstance(hooks_obj, dict):
        return {}, 0
    out: dict[str, Any] = {}
    removed = 0
    for event_name, existing_list in hooks_obj.items():
        if not isinstance(existing_list, list):
            out[event_name] = existing_list
            continue
        cleaned_groups: list[Any] = []
        for group in existing_list:
            if not isinstance(group, dict):
                cleaned_groups.append(group)
                continue
            inner = group.get("hooks")
            if isinstance(inner, list):
                kept = [h for h in inner if not _handler_matches_marker(h, marker)]
                removed += len(inner) - len(kept)
                if kept:
                    new_group = copy.deepcopy(group)
                    new_group["hooks"] = kept
                    cleaned_groups.append(new_group)
            else:
                if _handler_matches_marker(group, marker):
                    removed += 1
                else:
                    cleaned_groups.append(group)
        if cleaned_groups:
            out[event_name] = cleaned_groups
    return out, removed


def _upsert_cursor_events(hooks_obj: dict[str, Any], rendered_events: dict[str, Any], marker: str) -> dict[str, Any]:
    out = copy.deepcopy(hooks_obj) if isinstance(hooks_obj, dict) else {}
    for event_name, raw_entries in rendered_events.items():
        existing_list = out.get(event_name)
        kept = [h for h in existing_list if not _handler_matches_marker(h, marker)] if isinstance(existing_list, list) else []
        kept.extend(raw_entries)
        out[event_name] = kept
    return out


def _remove_from_cursor_events(hooks_obj: dict[str, Any], marker: str) -> tuple[dict[str, Any], int]:
    if not isinstance(hooks_obj, dict):
        return {}, 0
    out: dict[str, Any] = {}
    removed = 0
    for event_name, existing_list in hooks_obj.items():
        if not isinstance(existing_list, list):
            out[event_name] = existing_list
            continue
        kept = [h for h in existing_list if not _handler_matches_marker(h, marker)]
        removed += len(existing_list) - len(kept)
        if kept:
            out[event_name] = kept
    return out, removed


def compute_agent_hooks_update(
    existing_data: dict[str, Any],
    hooks_format: str,
    manifest: dict[str, Any],
    agent_spec: dict[str, Any],
    ctx: dict[str, str],
) -> dict[str, Any]:
    updated = copy.deepcopy(existing_data) if isinstance(existing_data, dict) else {}
    rendered_events = _render_value(agent_spec.get("events") or {}, ctx)
    marker = manifest["marker"]

    if hooks_format == "antigravity-hooks":
        hook_key = str(agent_spec.get("hookKey") or f"nacos-{manifest['id']}")
        updated[hook_key] = rendered_events
        return updated

    if hooks_format == "codex-hooks":
        if os.name == "nt" and manifest["id"] == "memorylog":
            # PowerShell treats a quoted executable as a string unless invoked with &.
            python = ctx["python"]
            quoted = f'"{python}" '
            launcher = python if re.fullmatch(r"[\w./:-]+", python) else "& '" + python.replace("'", "''") + "'"
            for handlers in rendered_events.values():
                for handler in handlers:
                    command = handler["command"]
                    if command.startswith(quoted):
                        handler["command"] = launcher + " " + command[len(quoted):]
        updated["hooks"] = _upsert_grouped_events(
            updated.get("hooks") or {},
            rendered_events,
            marker,
            wrap_flat_handlers=True,
        )
        return updated

    if hooks_format == "claude-settings":
        updated["hooks"] = _upsert_grouped_events(
            updated.get("hooks") or {},
            rendered_events,
            marker,
            wrap_flat_handlers=False,
        )
        return updated

    if hooks_format == "cursor-hooks":
        updated.setdefault("version", 1)
        updated["hooks"] = _upsert_cursor_events(updated.get("hooks") or {}, rendered_events, marker)
        return updated

    raise RuntimeError(f"不支持的 hooksFormat：{hooks_format}")


def compute_agent_hooks_removal(
    existing_data: dict[str, Any],
    hooks_format: str,
    manifest: dict[str, Any],
    agent_spec: dict[str, Any],
) -> tuple[dict[str, Any], int]:
    updated = copy.deepcopy(existing_data) if isinstance(existing_data, dict) else {}
    marker = manifest["marker"]

    if hooks_format == "antigravity-hooks":
        hook_key = str(agent_spec.get("hookKey") or f"nacos-{manifest['id']}")
        if hook_key in updated:
            updated.pop(hook_key, None)
            return updated, 1
        return updated, 0

    if hooks_format in ("codex-hooks", "claude-settings"):
        new_hooks, removed = _remove_from_grouped_events(updated.get("hooks") or {}, marker)
        if removed:
            updated["hooks"] = new_hooks
        return updated, removed

    if hooks_format == "cursor-hooks":
        new_hooks, removed = _remove_from_cursor_events(updated.get("hooks") or {}, marker)
        if removed:
            updated["hooks"] = new_hooks
        return updated, removed

    raise RuntimeError(f"不支持的 hooksFormat：{hooks_format}")


def _load_json_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise RuntimeError(f"Hook 配置文件不是 JSON 对象：{path}")
    return data


def _backup_file(target: Path, backup_root: Path, agent_name: str) -> str | None:
    if not target.is_file():
        return None
    dest_dir = backup_root / "hooks"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{agent_name}-{target.name}-{time.time_ns()}.bak"
    shutil.copy2(target, dest)
    return str(dest)


def _count_installed_events(data: dict[str, Any], hooks_format: str, manifest: dict[str, Any], agent_spec: dict[str, Any]) -> tuple[list[str], list[str]]:
    expected_events = list((agent_spec.get("events") or {}).keys())
    marker = manifest["marker"]
    present: list[str] = []
    missing: list[str] = []

    if hooks_format == "antigravity-hooks":
        hook_key = str(agent_spec.get("hookKey") or f"nacos-{manifest['id']}")
        block = data.get(hook_key)
        for ev in expected_events:
            handlers = block.get(ev) if isinstance(block, dict) else None
            if isinstance(handlers, list) and any(_handler_matches_marker(h, marker) for h in handlers):
                present.append(ev)
            else:
                missing.append(ev)
        return present, missing

    hooks_obj = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    for ev in expected_events:
        entries = hooks_obj.get(ev)
        found = False
        if isinstance(entries, list):
            for item in entries:
                if isinstance(item, dict) and isinstance(item.get("hooks"), list):
                    if any(_handler_matches_marker(h, marker) for h in item["hooks"]):
                        found = True
                        break
                elif _handler_matches_marker(item, marker):
                    found = True
                    break
        if found:
            present.append(ev)
        else:
            missing.append(ev)
    return present, missing


def hooks_list(repo: Path, local_data: dict[str, Any]) -> dict[str, Any]:
    repo_hooks = discover_repo_hooks(repo)
    configured = {item["id"]: item for item in resolve_managed_hooks(local_data, repo_hooks)}
    items = []
    for hook_id, manifest in sorted(repo_hooks.items()):
        local_item = configured.get(hook_id)
        items.append({
            "id": hook_id,
            "name": manifest["name"],
            "description": manifest["description"],
            "script": str(manifest["scriptPath"]) if manifest["scriptPath"] else "",
            "supportedAgents": sorted(manifest["agents"].keys()),
            "configured": local_item is not None,
            "enabled": bool(local_item["enabled"]) if local_item else False,
            "targetAgents": local_item["agents"] if local_item else [],
            "options": local_item["options"] if local_item else {},
        })
    return {"repo": str(repo), "hooks": items}


def hooks_sync(
    repo: Path,
    local_data: dict[str, Any],
    targets: dict[str, dict[str, Any]],
    backup_root: Path,
    *,
    selected_hooks: list[str] | None = None,
    apply: bool = False,
) -> tuple[dict[str, Any], int]:
    repo_hooks = discover_repo_hooks(repo)
    managed = resolve_managed_hooks(local_data, repo_hooks, selected_ids=selected_hooks)

    missing_manifests = [m["id"] for m in managed if m["manifest"] is None]
    missing_scripts = [
        m["id"]
        for m in managed
        if m["manifest"] is not None and (not m["manifest"]["scriptPath"] or not m["manifest"]["scriptPath"].is_file())
    ]

    agent_reports: dict[str, Any] = {}
    has_errors = bool(missing_manifests or missing_scripts)

    for agent_name, info in sorted(targets.items()):
        hooks_file: Path | None = info.get("hooksFile")
        hooks_format: str | None = info.get("hooksFormat")
        if not hooks_file or not hooks_format:
            continue

        applicable = [
            m
            for m in managed
            if m["enabled"]
            and m["manifest"] is not None
            and m["manifest"]["scriptPath"]
            and m["manifest"]["scriptPath"].is_file()
            and (not m["agents"] or agent_name in m["agents"])
            and agent_name in m["manifest"]["agents"]
        ]
        if not applicable:
            continue

        existing = _load_json_file(hooks_file)
        working = copy.deepcopy(existing)
        applied_ids: list[str] = []
        for item in applicable:
            manifest = item["manifest"]
            agent_spec = manifest["agents"][agent_name]
            ctx = build_render_context(repo, manifest, item["options"])
            working = compute_agent_hooks_update(working, hooks_format, manifest, agent_spec, ctx)
            applied_ids.append(item["id"])

        changed = working != existing
        backup_path = None
        if apply and changed:
            backup_path = _backup_file(hooks_file, backup_root, agent_name)
            hooks_file.parent.mkdir(parents=True, exist_ok=True)
            hooks_file.write_text(json.dumps(working, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        agent_reports[agent_name] = {
            "hooksFile": str(hooks_file),
            "hooksFormat": hooks_format,
            "managedHooks": applied_ids,
            "backup": backup_path,
            "status": "updated" if (apply and changed) else ("would-update" if changed else "up-to-date"),
        }

    report = {
        "apply": apply,
        "missingManifests": missing_manifests,
        "missingScripts": missing_scripts,
        "agents": agent_reports,
    }
    return report, (1 if has_errors else 0)


def hooks_validate(
    repo: Path,
    local_data: dict[str, Any],
    targets: dict[str, dict[str, Any]],
    *,
    selected_hooks: list[str] | None = None,
) -> tuple[dict[str, Any], int]:
    repo_hooks = discover_repo_hooks(repo)
    managed = resolve_managed_hooks(local_data, repo_hooks, selected_ids=selected_hooks)

    issues: list[str] = []
    warnings: list[str] = []
    agent_reports: dict[str, Any] = {}

    for m in managed:
        if not m["enabled"]:
            continue
        if m["manifest"] is None:
            issues.append(f"受管 Hook 清单缺失：{m['id']}")
            continue
        script_path = m["manifest"]["scriptPath"]
        if not script_path or not script_path.is_file():
            issues.append(f"受管 Hook 入口脚本缺失：{m['id']} -> {script_path}")
        mem_root_raw = m["options"].get("memoryRoot")
        if isinstance(mem_root_raw, str) and mem_root_raw.strip():
            mem_root = expand_option_path(repo, mem_root_raw)
            probe = mem_root if mem_root.exists() else mem_root.parent
            while not probe.exists() and probe != probe.parent:
                probe = probe.parent
            if not probe.exists():
                issues.append(f"memoryRoot 所在磁盘/父目录不存在：{mem_root}")

    for agent_name, info in sorted(targets.items()):
        hooks_file: Path | None = info.get("hooksFile")
        hooks_format: str | None = info.get("hooksFormat")
        if not hooks_file or not hooks_format:
            continue

        applicable = [
            m
            for m in managed
            if m["enabled"]
            and m["manifest"] is not None
            and (not m["agents"] or agent_name in m["agents"])
            and agent_name in m["manifest"]["agents"]
        ]
        if not applicable:
            continue

        exists = hooks_file.is_file()
        data = _load_json_file(hooks_file) if exists else {}
        hook_checks: dict[str, Any] = {}
        agent_ok = exists
        for m in applicable:
            manifest = m["manifest"]
            agent_spec = manifest["agents"][agent_name]
            present, missing = _count_installed_events(data, hooks_format, manifest, agent_spec)
            if missing:
                agent_ok = False
                issues.append(f"[{agent_name}] Hook '{m['id']}' 缺失事件：{', '.join(missing)}")
            hook_checks[m["id"]] = {"present": present, "missing": missing}

        if agent_name == "codex" and agent_ok:
            cfg_toml = hooks_file.parent / "config.toml"
            if cfg_toml.is_file():
                txt = cfg_toml.read_text(encoding="utf-8-sig", errors="replace")
                if "pre_compact" not in txt.lower() and "post_compact" not in txt.lower():
                    warnings.append("Codex config.toml 中尚未记录 pre_compact/post_compact 信任状态；首次启用请在 Codex CLI 执行 /hooks 确认信任。")

        agent_reports[agent_name] = {
            "hooksFile": str(hooks_file),
            "exists": exists,
            "status": "ok" if agent_ok else "incomplete",
            "hooks": hook_checks,
        }

    report = {
        "status": "failed" if issues else "ok",
        "agents": agent_reports,
        "issues": issues,
        "warnings": warnings,
    }
    return report, (1 if issues else 0)


def hooks_remove(
    repo: Path,
    hook_id: str,
    targets: dict[str, dict[str, Any]],
    backup_root: Path,
    *,
    apply: bool = False,
) -> tuple[dict[str, Any], int]:
    repo_hooks = discover_repo_hooks(repo)
    manifest = repo_hooks.get(hook_id)
    if manifest is None:
        raise RuntimeError(f"仓库中未找到 Hook 套件：{hook_id}")

    agent_reports: dict[str, Any] = {}
    for agent_name, info in sorted(targets.items()):
        hooks_file: Path | None = info.get("hooksFile")
        hooks_format: str | None = info.get("hooksFormat")
        if not hooks_file or not hooks_format or not hooks_file.is_file():
            continue
        if agent_name not in manifest["agents"]:
            continue

        existing = _load_json_file(hooks_file)
        updated, removed_count = compute_agent_hooks_removal(existing, hooks_format, manifest, manifest["agents"][agent_name])
        changed = updated != existing
        backup_path = None
        if apply and changed:
            backup_path = _backup_file(hooks_file, backup_root, agent_name)
            hooks_file.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        agent_reports[agent_name] = {
            "hooksFile": str(hooks_file),
            "removedEntries": removed_count,
            "backup": backup_path,
            "status": "removed" if (apply and changed) else ("would-remove" if changed else "absent"),
        }

    return {"apply": apply, "hookId": hook_id, "agents": agent_reports}, 0
