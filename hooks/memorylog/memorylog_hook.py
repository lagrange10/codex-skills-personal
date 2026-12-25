"""Cross-agent lifecycle hook entrypoint for MemoryLog (Codex, Antigravity, Claude Code, Cursor)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from memorylog_core import (  # noqa: E402
    DEFAULT_TRUTH_BODY,
    assemble_memory_log,
    atomic_write_json,
    atomic_write_text,
    ensure_session_files,
    extract_truth_panel,
    file_lock,
    format_reinject_payload,
    load_user_config,
    local_stamp,
    log_hook_error,
    read_incremental_transcript,
    resolve_memory_root,
    scan_antigravity_checkpoint,
    session_paths,
    soft_prune_if_needed,
    utc_now_iso,
)

INTERNAL_ENV_KEY = "MEMORYLOG_INTERNAL"
SCHEMA_PATH = HERE / "schema.json"
FILE_PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/][^\s`\"'()<>]+|[\w.-]+/[\w./-]+\.[A-Za-z0-9]+)")
REJECT_WORDS = ("放弃", "否决", "不采用", "行不通", "失败", "报错", "回退", "冲突", "unsupported", "failed", "error")
ADOPT_WORDS = ("确定", "采用", "改为", "决定", "拍板", "完成", "通过", "已修", "fixed", "done", "adopted")


def read_stdin_payload() -> dict[str, Any]:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    try:
        raw = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace").strip()
        if not raw:
            return {}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def emit_json(obj: dict[str, Any]) -> None:
    sys.stdout.buffer.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def extract_session_context(agent: str, payload: dict[str, Any]) -> tuple[str, str | None, Path | None]:
    session_id = (
        payload.get("session_id")
        or payload.get("sessionId")
        or payload.get("conversationId")
        or payload.get("conversation_id")
        or payload.get("thread_id")
        or f"{agent}-{os.getpid()}"
    )
    cwd = payload.get("cwd") or payload.get("workspace_cwd")
    if not cwd:
        ws = payload.get("workspacePaths") or payload.get("workspace_roots")
        if isinstance(ws, list) and ws:
            cwd = ws[0]
    transcript_raw = payload.get("transcript_path") or payload.get("transcriptPath")
    transcript_path = Path(str(transcript_raw)) if transcript_raw else None

    if transcript_path is None and agent == "codex" and session_id:
        sessions_root = Path.home() / ".codex" / "sessions"
        if sessions_root.is_dir():
            matches = sorted(sessions_root.rglob(f"*{session_id}*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
            if matches:
                transcript_path = matches[0]
    return str(session_id), (str(cwd) if cwd else None), transcript_path


def build_distill_prompt(current_truth: str, events: list[dict[str, str]]) -> str:
    transcript_lines = []
    for item in events:
        role = item["role"].upper()
        transcript_lines.append(f"[{role}] {item['text']}")
    transcript_block = "\n".join(transcript_lines)
    return (
        "你是会话记忆整理助手。只输出严格符合 JSON Schema 的 JSON 对象，不要输出额外解释或 Markdown 代码围栏。\n"
        "请像靠谱同事交接上下文一样用自然、精炼、直白的人话概括，不要硬套固定标签模板或凑空项：\n"
        "1. new_milestone_markdown：仅概括【本次新增对话】里的关键进展、试错踩坑、否决了什么思路及原因（不要包含 ### [阶段 N] 标题，有几条写几条）。\n"
        "2. updated_truth_panel_markdown：结合【现有最新状态】和【本次新增对话】，删掉已被推翻的旧计划，用清晰自然的人话写出当前仍生效的目标、已拍板约束/排雷、关键文件或单号锚点、以及下一步待办（不要包含 ## 标题，没有的内容不硬凑）。\n\n"
        f"【现有最新状态】\n{current_truth}\n\n"
        f"【本次新增对话】\n{transcript_block}\n"
    )


def _parse_json_object(raw_text: str) -> dict[str, Any] | None:
    text = (raw_text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    candidates = [text]
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidates.append(text[first_brace : last_brace + 1])
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict) and obj.get("new_milestone_markdown") and obj.get("updated_truth_panel_markdown"):
                return {
                    "new_milestone_markdown": str(obj["new_milestone_markdown"]).strip(),
                    "updated_truth_panel_markdown": str(obj["updated_truth_panel_markdown"]).strip(),
                }
        except Exception:
            continue
    return None


def _summarize_via_openai_api(prompt: str, cfg: dict[str, Any], timeout: int) -> dict[str, Any]:
    api_base = str(os.environ.get("MEMORYLOG_API_BASE") or cfg.get("apiBase") or "").rstrip("/")
    api_key_env = str(cfg.get("apiKeyEnv") or "MEMORYLOG_API_KEY")
    api_key = os.environ.get("MEMORYLOG_API_KEY") or os.environ.get(api_key_env) or ""
    model = str(os.environ.get("MEMORYLOG_MODEL") or cfg.get("model") or "")
    if not api_base or not api_key or not model:
        raise RuntimeError("OpenAI-compatible endpoint not configured (MEMORYLOG_API_BASE/MEMORYLOG_API_KEY/MEMORYLOG_MODEL)")

    url = api_base if api_base.endswith("/chat/completions") else f"{api_base}/chat/completions"
    body = json.dumps(
        {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "Return strict JSON with keys new_milestone_markdown and updated_truth_panel_markdown."},
                {"role": "user", "content": prompt},
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    content = data["choices"][0]["message"]["content"]
    parsed = _parse_json_object(content)
    if not parsed:
        raise RuntimeError("OpenAI-compatible response did not contain valid MemoryLog JSON")
    return parsed


def _summarize_via_self_cli(agent: str, prompt: str, cfg: dict[str, Any], timeout: int) -> dict[str, Any]:
    env = os.environ.copy()
    env[INTERNAL_ENV_KEY] = "1"
    cli_model = str(os.environ.get("MEMORYLOG_CLI_MODEL") or cfg.get("cliModel") or "").strip()

    if agent == "codex":
        exe = shutil.which("codex")
        if not exe:
            raise RuntimeError("codex executable not found in PATH")
        with tempfile.TemporaryDirectory(prefix="mlog_codex_") as tmp:
            out_file = Path(tmp) / "out.json"
            cmd = [
                exe,
                "exec",
                "--ephemeral",
                "--skip-git-repo-check",
                "--sandbox",
                "read-only",
                "--output-schema",
                str(SCHEMA_PATH),
                "-o",
                str(out_file),
            ]
            if cli_model:
                cmd.extend(["-m", cli_model])
            cmd.append("-")
            proc = subprocess.run(
                cmd,
                input=prompt,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=timeout,
                env=env,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"codex exec failed (rc={proc.returncode}): {(proc.stderr or proc.stdout)[:240]}")
            raw = out_file.read_text(encoding="utf-8", errors="replace") if out_file.is_file() else proc.stdout
            parsed = _parse_json_object(raw)
            if not parsed:
                raise RuntimeError("codex exec output is not valid MemoryLog JSON")
            return parsed

    if agent == "antigravity":
        exe = shutil.which("agy")
        if not exe:
            raise RuntimeError("agy executable not found in PATH")
        cmd = [exe, "--output-format", "text", "--print-timeout", f"{max(5, timeout - 2)}s"]
        if cli_model:
            cmd.extend(["--model", cli_model])
        cmd.extend(["--print", prompt])
        proc = subprocess.run(
            cmd,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout,
            env=env,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"agy --print failed (rc={proc.returncode}): {(proc.stderr or proc.stdout)[:240]}")
        parsed = _parse_json_object(proc.stdout)
        if not parsed:
            raise RuntimeError("agy --print output is not valid MemoryLog JSON")
        return parsed

    if agent == "claude-code":
        exe = shutil.which("claude")
        if not exe:
            raise RuntimeError("claude executable not found in PATH")
        cmd = [exe, "-p", "--output-format", "text"]
        if cli_model:
            cmd.extend(["--model", cli_model])
        proc = subprocess.run(
            cmd,
            input=prompt,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout,
            env=env,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"claude -p failed (rc={proc.returncode}): {(proc.stderr or proc.stdout)[:240]}")
        parsed = _parse_json_object(proc.stdout)
        if not parsed:
            raise RuntimeError("claude -p output is not valid MemoryLog JSON")
        return parsed

    raise RuntimeError(f"self-cli summarizer not supported for agent={agent}")


def _one_line(text: str, limit: int = 120) -> str:
    compact = re.sub(r"\s+", " ", text or "").strip()
    return (compact[: limit - 1] + "…") if len(compact) > limit else compact


def _parse_truth_fields(current_truth: str) -> dict[str, str]:
    fields = {
        "当前目标": "待补充",
        "已锁定决策与硬约束": "无",
        "已排雷/禁止回退事项": "无",
        "关键文件/上下文锚点": "无",
        "下一步待办": "待补充",
    }
    for line in (current_truth or "").splitlines():
        m = re.match(r"^\s*-\s*\*\*([^*]+)\*\*[：:]\s*(.+)$", line)
        if m and m.group(1) in fields:
            fields[m.group(1)] = m.group(2).strip()
    return fields


def summarize_with_rules(current_truth: str, events: list[dict[str, str]]) -> dict[str, str]:
    """Deterministic sub-millisecond fallback summarizer that never loses progress."""
    users = [e["text"] for e in events if e["role"] == "user"]
    assistants = [e["text"] for e in events if e["role"] == "assistant"]
    errors = [e["text"] for e in events if e["role"] == "tool_error"]

    bullets: list[str] = []
    for text in users[-2:]:
        line = _one_line(text, 100)
        tag = "已采纳" if any(w in text.lower() for w in ADOPT_WORDS) else "待验证"
        bullets.append(f"- [{tag}] 需求/指令：{line} -> 已纳入当前阶段执行 -> 保留上下文约束")
    for err in errors[-2:]:
        bullets.append(f"- [已证伪] 执行遇到异常 -> {_one_line(err, 110)} -> 需避开该失败路径")
    if assistants:
        last_reply = _one_line(assistants[-1], 120)
        tag = "已证伪" if any(w in assistants[-1].lower() for w in REJECT_WORDS) else "已采纳"
        bullets.append(f"- [{tag}] 阶段输出 -> {last_reply} -> 见底部最新真相面板")

    if not bullets:
        bullets.append("- [待验证] 本阶段记录到增量交互 -> 已推进游标 -> 暂无额外结构化结论")

    fields = _parse_truth_fields(current_truth)
    if users:
        latest_goal = _one_line(users[-1], 120)
        if fields["当前目标"] in ("待补充", "无"):
            fields["当前目标"] = latest_goal
        else:
            fields["下一步待办"] = latest_goal

    all_text = "\n".join(e["text"] for e in events)
    found_paths: list[str] = []
    for match in FILE_PATH_RE.findall(all_text):
        cleaned = match.rstrip(".,;:)]}`")
        if cleaned not in found_paths and len(cleaned) <= 100:
            found_paths.append(cleaned)
        if len(found_paths) >= 5:
            break
    if found_paths:
        fields["关键文件/上下文锚点"] = "、".join(f"`{p}`" for p in found_paths)

    if errors:
        err_summary = _one_line(errors[-1], 100)
        prev_pitfall = fields["已排雷/禁止回退事项"]
        if prev_pitfall in ("无", "待补充"):
            fields["已排雷/禁止回退事项"] = err_summary
        elif err_summary not in prev_pitfall:
            fields["已排雷/禁止回退事项"] = _one_line(f"{prev_pitfall}；{err_summary}", 220)

    if assistants:
        fields["已锁定决策与硬约束"] = _one_line(assistants[-1], 150)

    truth_md = "\n".join(f"- **{k}**：{v}" for k, v in fields.items())
    return {
        "new_milestone_markdown": "\n".join(bullets),
        "updated_truth_panel_markdown": truth_md,
    }


def distill_events(
    agent: str,
    event: str,
    session_id: str,
    current_truth: str,
    events: list[dict[str, str]],
    *,
    mode: str,
    cfg: dict[str, Any],
    error_log: Path,
) -> dict[str, str]:
    timeout = int(os.environ.get("MEMORYLOG_MODEL_TIMEOUT") or cfg.get("modelTimeout") or 22)
    prompt = build_distill_prompt(current_truth, events)

    if mode == "rules":
        return summarize_with_rules(current_truth, events)

    if mode == "openai":
        try:
            return _summarize_via_openai_api(prompt, cfg, timeout)
        except Exception as exc:
            log_hook_error(error_log, agent, event, session_id, f"openai summarizer fallback: {exc}")
            return summarize_with_rules(current_truth, events)

    if mode == "self-cli":
        try:
            return _summarize_via_self_cli(agent, prompt, cfg, timeout)
        except Exception as exc:
            log_hook_error(error_log, agent, event, session_id, f"self-cli summarizer fallback: {exc}")
            return summarize_with_rules(current_truth, events)

    # mode == "auto": prefer OpenAI endpoint if explicitly configured, else self-cli, else rules
    has_openai = bool(os.environ.get("MEMORYLOG_API_BASE") or cfg.get("apiBase")) and bool(
        os.environ.get("MEMORYLOG_API_KEY") or os.environ.get(str(cfg.get("apiKeyEnv") or "MEMORYLOG_API_KEY"))
    )
    if has_openai:
        try:
            return _summarize_via_openai_api(prompt, cfg, timeout)
        except Exception as exc:
            log_hook_error(error_log, agent, event, session_id, f"auto(openai) fallback: {exc}")

    try:
        return _summarize_via_self_cli(agent, prompt, cfg, timeout)
    except Exception as exc:
        log_hook_error(error_log, agent, event, session_id, f"auto(self-cli) fallback: {exc}")
        return summarize_with_rules(current_truth, events)


def run_distill_cycle(
    paths: dict[str, Path],
    state: dict[str, Any],
    agent: str,
    event: str,
    session_id: str,
    transcript_path: Path | None,
    *,
    max_lines: int,
    summarizer_mode: str,
    cfg: dict[str, Any],
    stop_before_step: int | None = None,
) -> bool:
    events, new_offset = read_incremental_transcript(
        transcript_path,
        agent,
        int(state.get("cursor_offset") or 0),
        stop_before_step=stop_before_step,
    )
    if not events:
        if new_offset != state.get("cursor_offset"):
            state["cursor_offset"] = new_offset
            state["updated_at"] = utc_now_iso()
            atomic_write_json(paths["state"], state)
        return False

    log_text = paths["log"].read_text(encoding="utf-8", errors="replace")
    current_truth = extract_truth_panel(log_text)
    result = distill_events(
        agent,
        event,
        session_id,
        current_truth,
        events,
        mode=summarizer_mode,
        cfg=cfg,
        error_log=paths["error_log"],
    )

    next_stage = int(state.get("stage") or 0) + 1
    assembled = assemble_memory_log(
        log_text,
        next_stage,
        result["new_milestone_markdown"],
        result["updated_truth_panel_markdown"],
        stamp=local_stamp(),
    )
    pruned_text, archived_count = soft_prune_if_needed(assembled, paths["archive"], max_lines)
    atomic_write_text(paths["log"], pruned_text)

    state["stage"] = next_stage
    state["cursor_offset"] = new_offset
    state["archived_stages"] = int(state.get("archived_stages") or 0) + archived_count
    state["updated_at"] = utc_now_iso()
    atomic_write_json(paths["state"], state)
    return True


def build_inject_output(agent: str, event: str, message: str) -> dict[str, Any]:
    if agent == "antigravity":
        return {"injectSteps": [{"systemMessage": {"systemMessage": message}}]}
    if agent in ("codex", "claude-code"):
        return {
            "hookSpecificOutput": {
                "hookEventName": event,
                "additionalContext": message,
            }
        }
    return {}


def handle_event(args: argparse.Namespace, payload: dict[str, Any]) -> dict[str, Any]:
    memory_root = resolve_memory_root(args.memory_root)
    cfg = load_user_config(memory_root)
    max_lines = int(args.max_lines or os.environ.get("MEMORYLOG_MAX_LINES") or cfg.get("maxLines") or 280)
    summarizer_mode = str(args.summarizer or os.environ.get("MEMORYLOG_SUMMARIZER") or cfg.get("summarizer") or "auto")
    stop_summarizer = str(os.environ.get("MEMORYLOG_STOP_SUMMARIZER") or cfg.get("stopSummarizer") or "rules")

    agent = args.agent
    event = args.event
    session_id, cwd, transcript_path = extract_session_context(agent, payload)
    paths = session_paths(memory_root, agent, cwd, session_id)

    # Fast path for normal hot-loop turns without taking locks
    if agent == "codex" and event == "UserPromptSubmit":
        if not paths["state"].is_file():
            return {}
        try:
            st = json.loads(paths["state"].read_text(encoding="utf-8-sig"))
            if not st.get("pending_reinject"):
                return {}
        except Exception:
            return {}

    if agent == "antigravity" and event == "PreInvocation":
        if not paths["state"].is_file() or not transcript_path or not transcript_path.is_file():
            return {}
        try:
            st = json.loads(paths["state"].read_text(encoding="utf-8-sig"))
            scan_offset = int(st.get("checkpoint_scan_offset") or 0)
            last_cp = int(st.get("last_checkpoint_step") if st.get("last_checkpoint_step") is not None else -1)
            cp_step, new_scan_offset = scan_antigravity_checkpoint(transcript_path, scan_offset, last_cp)
            if cp_step is None:
                if new_scan_offset != scan_offset:
                    st["checkpoint_scan_offset"] = new_scan_offset
                    atomic_write_json(paths["state"], st)
                return {}
        except Exception:
            return {}

    with file_lock(paths["lock"]) as locked:
        if not locked:
            log_hook_error(paths["error_log"], agent, event, session_id, "failed to acquire session lock; fail-open")
            return {}

        _, state = ensure_session_files(paths, agent, session_id, cwd, str(transcript_path) if transcript_path else None)
        t_path = transcript_path or (Path(state["transcript_path"]) if state.get("transcript_path") else None)

        # --- SessionStart / sessionStart ---
        if event in ("SessionStart", "sessionStart"):
            source = str(payload.get("source") or payload.get("trigger") or "").lower()
            should_inject = source == "compact" or bool(state.get("pending_reinject"))
            if should_inject and paths["log"].is_file():
                state["pending_reinject"] = False
                state["updated_at"] = utc_now_iso()
                atomic_write_json(paths["state"], state)
                text = paths["log"].read_text(encoding="utf-8", errors="replace")
                return build_inject_output(agent, "SessionStart", format_reinject_payload(paths["log"], text))
            return {}

        # --- PreCompact / preCompact ---
        if event in ("PreCompact", "preCompact"):
            run_distill_cycle(
                paths,
                state,
                agent,
                event,
                session_id,
                t_path,
                max_lines=max_lines,
                summarizer_mode=summarizer_mode,
                cfg=cfg,
            )
            return {}

        # --- PostCompact ---
        if event == "PostCompact":
            # Backfill if PreCompact didn't run or missed trailing records
            run_distill_cycle(
                paths,
                state,
                agent,
                event,
                session_id,
                t_path,
                max_lines=max_lines,
                summarizer_mode="rules",
                cfg=cfg,
            )
            state["pending_reinject"] = True
            state["updated_at"] = utc_now_iso()
            atomic_write_json(paths["state"], state)
            return {}

        # --- Codex UserPromptSubmit (reinject once after PostCompact) ---
        if agent == "codex" and event == "UserPromptSubmit":
            if state.get("pending_reinject") and paths["log"].is_file():
                state["pending_reinject"] = False
                state["updated_at"] = utc_now_iso()
                atomic_write_json(paths["state"], state)
                text = paths["log"].read_text(encoding="utf-8", errors="replace")
                return build_inject_output(agent, "UserPromptSubmit", format_reinject_payload(paths["log"], text))
            return {}

        # --- Antigravity Stop (incremental safety net before silent compaction) ---
        if agent == "antigravity" and event == "Stop":
            term_reason = str(payload.get("terminationReason") or "")
            mode_for_stop = "rules" if term_reason in ("USER_CANCELED", "ERROR") else stop_summarizer
            run_distill_cycle(
                paths,
                state,
                agent,
                event,
                session_id,
                t_path,
                max_lines=max_lines,
                summarizer_mode=mode_for_stop,
                cfg=cfg,
            )
            return {}

        # --- ManualSave (agent-authored natural summary before /compact) ---
        if event == "ManualSave":
            milestone_md = str(payload.get("milestone_markdown") or "").strip()
            truth_md = str(payload.get("truth_markdown") or "").strip()
            if not milestone_md and not truth_md:
                return {"saved": False, "error": "milestone_markdown and truth_markdown are both empty"}

            log_text = paths["log"].read_text(encoding="utf-8", errors="replace")
            if not truth_md:
                truth_md = extract_truth_panel(log_text)
            if not milestone_md:
                milestone_md = "- 已更新当前最新状态快照。"

            next_stage = int(state.get("stage") or 0) + 1
            assembled = assemble_memory_log(
                log_text,
                next_stage,
                milestone_md,
                truth_md,
                stamp=local_stamp(),
            )
            pruned_text, archived_count = soft_prune_if_needed(assembled, paths["archive"], max_lines)
            atomic_write_text(paths["log"], pruned_text)

            state["stage"] = next_stage
            state["archived_stages"] = int(state.get("archived_stages") or 0) + archived_count
            if t_path and t_path.is_file():
                try:
                    t_size = t_path.stat().st_size
                    state["cursor_offset"] = max(int(state.get("cursor_offset") or 0), t_size)
                except OSError:
                    pass
            state["updated_at"] = utc_now_iso()
            atomic_write_json(paths["state"], state)
            return {
                "saved": True,
                "stage": next_stage,
                "log_path": str(paths["log"]),
                "state_path": str(paths["state"]),
                "archived_stages": archived_count,
            }

        # --- Antigravity PreInvocation (CHECKPOINT detector; reinject only if agent saved memory) ---
        if agent == "antigravity" and event == "PreInvocation":
            scan_offset = int(state.get("checkpoint_scan_offset") or 0)
            last_cp = int(state.get("last_checkpoint_step") if state.get("last_checkpoint_step") is not None else -1)
            cp_step, new_scan_offset = scan_antigravity_checkpoint(t_path, scan_offset, last_cp)
            state["checkpoint_scan_offset"] = new_scan_offset
            if cp_step is None:
                atomic_write_json(paths["state"], state)
                return {}

            prev_cursor = int(state.get("cursor_offset") or 0)
            has_saved_memory = int(state.get("stage") or 0) > 0 and paths["log"].is_file()
            unsaved_user_turns = 0
            if has_saved_memory and t_path and t_path.is_file():
                trailing_events, _ = read_incremental_transcript(
                    t_path,
                    "antigravity",
                    prev_cursor,
                    stop_before_step=cp_step,
                )
                unsaved_user_turns = sum(
                    1
                    for ev in trailing_events
                    if ev["role"] == "user" and ev["text"].strip().lower() != "/compact"
                )

            state["last_checkpoint_step"] = cp_step
            if t_path and t_path.is_file():
                state["cursor_offset"] = max(prev_cursor, new_scan_offset)
            state["updated_at"] = utc_now_iso()
            atomic_write_json(paths["state"], state)

            # Scheme B: never cold-start background LLM on Antigravity compact;
            # reinject only when the live agent explicitly saved memory (stage > 0).
            if not has_saved_memory:
                return {}

            text = paths["log"].read_text(encoding="utf-8", errors="replace")
            return build_inject_output(
                agent,
                "PreInvocation",
                format_reinject_payload(paths["log"], text, unsaved_user_turns=unsaved_user_turns),
            )

    return {}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MemoryLog lifecycle hook entrypoint.")
    parser.add_argument("--agent", required=True, choices=("codex", "antigravity", "claude-code", "cursor"))
    parser.add_argument("--event", required=True)
    parser.add_argument("--memory-root", default=None)
    parser.add_argument("--max-lines", type=int, default=None)
    parser.add_argument("--summarizer", choices=("auto", "self-cli", "openai", "rules"), default=None)
    return parser.parse_args()


def main() -> int:
    # Prevent infinite recursion when self-cli summarizer invokes codex/agy/claude
    if os.environ.get(INTERNAL_ENV_KEY) == "1":
        emit_json({})
        return 0

    args = parse_args()
    payload = read_stdin_payload()
    try:
        output = handle_event(args, payload)
        emit_json(output)
        return 0
    except Exception as exc:
        try:
            root = resolve_memory_root(args.memory_root)
            sid = str(payload.get("session_id") or payload.get("conversationId") or "unknown")
            log_hook_error(root / "hook_error.log", args.agent, args.event, sid, f"unhandled fail-open error: {exc}")
        except Exception:
            pass
        emit_json({})
        return 0


if __name__ == "__main__":
    sys.exit(main())
