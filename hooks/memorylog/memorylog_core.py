"""Core storage, locking, byte-preserving assembly, soft archiving, and transcript parsing for MemoryLog."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Iterator

APPEND_MARKER = "<!-- APPEND_MILESTONE_HERE -->"
MILESTONE_HEADING = "## 【历史探索里程碑】（只追加区 - 禁止改写旧条目）"
TRUTH_HEADING = "## 【当前生效真相面板】（动态修剪区 - 唯一事实基准）"
INJECT_BEGIN = "[MEMORYLOG_INJECT_BEGIN]"
INJECT_END = "[MEMORYLOG_INJECT_END]"
ARCHIVE_INDEX_PREFIX = "> [已归档历史里程碑]"

DEFAULT_TRUTH_BODY = """- **当前目标**：待补充
- **已锁定决策与硬约束**：无
- **已排雷/禁止回退事项**：无
- **关键文件/上下文锚点**：无
- **下一步待办**：待补充"""

INITIAL_LOG_TEMPLATE = f"""> [记忆优先级铁律] 本文档为当前会话的完整外部记忆。若与系统自动压缩摘要冲突，或历史探索与当前状态矛盾，一律以最底部【当前生效真相面板】为唯一事实基准。

{MILESTONE_HEADING}
{APPEND_MARKER}

---

{TRUTH_HEADING}
{DEFAULT_TRUTH_BODY}
"""

STAGE_HEADER_RE = re.compile(r"(?m)^### \[阶段 (\d+)\][^\n]*\n?")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def sanitize_id(raw: str, fallback: str = "session") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (raw or "").strip()).strip("._")
    return cleaned[:96] if cleaned else fallback


def make_project_slug(cwd: str | None) -> str:
    if not cwd:
        return "global"
    normalized = os.path.normpath(cwd.strip())
    base = Path(normalized).name or "root"
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip("-").lower()[:32] or "workspace"
    digest = hashlib.sha1(normalized.lower().encode("utf-8")).hexdigest()[:6]
    return f"{slug}-{digest}"


def expand_path(raw: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(raw.strip()))
    return Path(expanded)


def resolve_memory_root(cli_root: str | None = None) -> Path:
    raw = cli_root or os.environ.get("MEMORYLOG_ROOT") or "~/.agent-memory"
    return expand_path(raw).resolve()


def load_user_config(memory_root: Path) -> dict[str, Any]:
    cfg_path = memory_root / "memorylog.config.json"
    if not cfg_path.is_file():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def session_paths(memory_root: Path, agent: str, cwd: str | None, session_id: str) -> dict[str, Path]:
    sid = sanitize_id(session_id)
    slug = make_project_slug(cwd)
    base_dir = memory_root / sanitize_id(agent, "agent") / slug / sid
    return {
        "root": memory_root,
        "dir": base_dir,
        "log": base_dir / f"log_{sid}.md",
        "archive": base_dir / f"archive_{sid}.md",
        "state": base_dir / f"state_{sid}.json",
        "lock": base_dir / f"state_{sid}.lock",
        "error_log": memory_root / "hook_error.log",
    }


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def log_hook_error(error_log: Path, agent: str, event: str, session_id: str, message: str) -> None:
    try:
        error_log.parent.mkdir(parents=True, exist_ok=True)
        line = f"[{utc_now_iso()}] agent={agent} event={event} session={session_id} {message}\n"
        with error_log.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)
    except Exception:
        pass


@contextmanager
def file_lock(lock_path: Path, timeout: float = 5.0, stale_after: float = 60.0) -> Iterator[bool]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    fd: int | None = None
    while time.monotonic() < deadline:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()} {time.time():.3f}\n".encode("ascii"))
            os.close(fd)
            fd = None
            break
        except FileExistsError:
            try:
                if time.time() - lock_path.stat().st_mtime > stale_after:
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            time.sleep(0.05)
        except OSError:
            yield False
            return
    else:
        yield False
        return
    try:
        yield True
    finally:
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def default_state(agent: str, session_id: str, cwd: str | None, transcript_path: str | None) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "agent": agent,
        "session_id": session_id,
        "cwd": cwd or "",
        "transcript_path": transcript_path or "",
        "cursor_offset": 0,
        "stage": 0,
        "archived_stages": 0,
        "pending_reinject": False,
        "checkpoint_scan_offset": 0,
        "last_checkpoint_step": -1,
        "updated_at": utc_now_iso(),
    }


def ensure_session_files(
    paths: dict[str, Path],
    agent: str,
    session_id: str,
    cwd: str | None,
    transcript_path: str | None,
) -> tuple[bool, dict[str, Any]]:
    created = False
    paths["dir"].mkdir(parents=True, exist_ok=True)
    if not paths["log"].is_file():
        atomic_write_text(paths["log"], INITIAL_LOG_TEMPLATE)
        created = True
    if paths["state"].is_file():
        try:
            state = json.loads(paths["state"].read_text(encoding="utf-8-sig"))
            if not isinstance(state, dict):
                state = default_state(agent, session_id, cwd, transcript_path)
        except Exception:
            state = default_state(agent, session_id, cwd, transcript_path)
    else:
        state = default_state(agent, session_id, cwd, transcript_path)
        created = True

    base = default_state(agent, session_id, cwd, transcript_path)
    for key, value in base.items():
        state.setdefault(key, value)
    if cwd and not state.get("cwd"):
        state["cwd"] = cwd
    if transcript_path:
        state["transcript_path"] = transcript_path
    if created or not paths["state"].is_file():
        atomic_write_json(paths["state"], state)
    return created, state


def extract_truth_panel(log_text: str) -> str:
    idx = log_text.find(TRUTH_HEADING)
    if idx == -1:
        return DEFAULT_TRUTH_BODY
    body = log_text[idx + len(TRUTH_HEADING) :].strip()
    return body or DEFAULT_TRUTH_BODY


def _clean_milestone_body(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return "- [待验证] 本阶段未提取到显式变更 -> 保留空占位 -> 后续继续跟踪"
    lines = text.splitlines()
    if lines and STAGE_HEADER_RE.match(lines[0] + "\n"):
        text = "\n".join(lines[1:]).strip()
    return text or "- [待验证] 本阶段记录已跳过冗余标题"


def _clean_truth_body(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return DEFAULT_TRUTH_BODY
    lines = text.splitlines()
    if lines and lines[0].lstrip().startswith("##") and "真相面板" in lines[0]:
        text = "\n".join(lines[1:]).strip()
    return text or DEFAULT_TRUTH_BODY


def assemble_memory_log(
    current_text: str,
    stage: int,
    new_milestone_markdown: str,
    updated_truth_panel_markdown: str,
    *,
    stamp: str | None = None,
) -> str:
    """Append the new milestone strictly before APPEND_MARKER without modifying prior bytes."""
    if APPEND_MARKER not in current_text or TRUTH_HEADING not in current_text:
        current_text = INITIAL_LOG_TEMPLATE

    prefix_before_marker, _ = current_text.split(APPEND_MARKER, 1)
    milestone_body = _clean_milestone_body(new_milestone_markdown)
    truth_body = _clean_truth_body(updated_truth_panel_markdown)

    stage_header = f"### [阶段 {stage}]"
    if stamp:
        stage_header = f"{stage_header} ({stamp})"

    # Preserve every single byte in prefix_before_marker!
    sep = "" if (not prefix_before_marker or prefix_before_marker.endswith("\n")) else "\n"
    new_block = f"{sep}{stage_header}\n{milestone_body}\n\n"
    return (
        f"{prefix_before_marker}"
        f"{new_block}"
        f"{APPEND_MARKER}\n\n"
        f"---\n\n"
        f"{TRUTH_HEADING}\n"
        f"{truth_body}\n"
    )


def soft_prune_if_needed(
    log_text: str,
    archive_path: Path,
    max_lines: int,
) -> tuple[str, int]:
    """Move earliest stage blocks into archive_{session_id}.md when line count exceeds max_lines."""
    if max_lines <= 0 or len(log_text.splitlines()) <= max_lines:
        return log_text, 0
    m_idx = log_text.find(MILESTONE_HEADING)
    a_idx = log_text.find(APPEND_MARKER)
    if m_idx == -1 or a_idx == -1 or a_idx <= m_idx:
        return log_text, 0

    head = log_text[: m_idx + len(MILESTONE_HEADING)]
    middle = log_text[m_idx + len(MILESTONE_HEADING) : a_idx]
    tail = log_text[a_idx:]

    matches = list(STAGE_HEADER_RE.finditer(middle))
    if len(matches) <= 1:
        return log_text, 0

    blocks: list[tuple[int, str]] = []
    for i, match in enumerate(matches):
        start = match.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(middle)
        blocks.append((int(match.group(1)), middle[start:end].strip()))

    moved: list[tuple[int, str]] = []
    remaining = list(blocks)

    def render(rem: list[tuple[int, str]], last_archived_stage: int, total_archived_note: str) -> str:
        parts = [head, "\n"]
        if total_archived_note:
            parts.append(total_archived_note + "\n\n")
        for _, blk in rem:
            parts.append(blk + "\n\n")
        parts.append(tail)
        return "".join(parts)

    existing_max_archived = 0
    existing_note = re.search(r"阶段\s+1[–-](\d+)", middle)
    if existing_note:
        existing_max_archived = int(existing_note.group(1))

    candidate_text = log_text
    while len(remaining) > 1 and len(candidate_text.splitlines()) > max_lines:
        moved.append(remaining.pop(0))
        highest_archived = max(existing_max_archived, moved[-1][0])
        note = (
            f"{ARCHIVE_INDEX_PREFIX} 阶段 1–{highest_archived} 已迁入 "
            f"`{archive_path.name}`（按需回查冷记忆细节）。"
        )
        candidate_text = render(remaining, highest_archived, note)

    if not moved:
        return log_text, 0

    archive_chunk = "\n\n".join(blk for _, blk in moved) + "\n\n"
    if archive_path.is_file():
        prev = archive_path.read_text(encoding="utf-8", errors="replace")
        if prev and not prev.endswith("\n"):
            prev += "\n"
        atomic_write_text(archive_path, prev + archive_chunk)
    else:
        header = "# MemoryLog 冷记忆归档（历史探索里程碑）\n\n"
        atomic_write_text(archive_path, header + archive_chunk)

    return candidate_text, len(moved)


def _strip_injected_noise(text: str) -> str:
    if not text:
        return ""
    if INJECT_BEGIN in text:
        text = re.sub(
            re.escape(INJECT_BEGIN) + r".*?" + re.escape(INJECT_END),
            "",
            text,
            flags=re.DOTALL,
        )
    if "<ADDITIONAL_METADATA>" in text:
        text = text.split("<ADDITIONAL_METADATA>", 1)[0]
    text = text.replace("<USER_REQUEST>", "").replace("</USER_REQUEST>", "")
    return text.strip()


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                val = item.get("text") or item.get("content") or ""
                if isinstance(val, str) and val.strip():
                    parts.append(val)
        return "\n".join(parts)
    if isinstance(content, dict):
        val = content.get("text") or content.get("content") or ""
        return val if isinstance(val, str) else ""
    return ""


def _parse_codex_record(obj: dict[str, Any]) -> tuple[str, str] | None:
    rtype = obj.get("type")
    pl = obj.get("payload")
    if not isinstance(pl, dict):
        return None
    if rtype == "event_msg":
        pt = pl.get("type")
        if pt == "user_message":
            return "user", str(pl.get("message") or "")
        if pt == "agent_message":
            return "assistant", str(pl.get("message") or "")
    elif rtype == "response_item":
        pt = pl.get("type")
        if pt == "message":
            role = str(pl.get("role") or "")
            if role in ("user", "assistant"):
                text = _extract_content_text(pl.get("content"))
                if role == "user" and text.lstrip().startswith("# AGENTS.md instructions"):
                    return None
                return role, text
        elif pt in ("function_call_output", "custom_tool_call_output"):
            out = str(pl.get("output") or "")
            if any(k in out.lower() for k in ("error", "traceback", "failed", "exception", "exit code 1")):
                return "tool_error", out[:400]
    return None


def _parse_antigravity_record(obj: dict[str, Any]) -> tuple[str, str] | None:
    rtype = obj.get("type")
    if rtype == "USER_INPUT":
        return "user", str(obj.get("content") or "")
    if rtype == "PLANNER_RESPONSE":
        if obj.get("status") == "CANCELED":
            return None
        parts: list[str] = []
        content = str(obj.get("content") or "").strip()
        if content:
            parts.append(content)
        tool_calls = obj.get("tool_calls")
        if isinstance(tool_calls, list) and tool_calls:
            names = [str(tc.get("name")) for tc in tool_calls if isinstance(tc, dict) and tc.get("name")]
            if names:
                parts.append(f"[tools: {', '.join(names[:6])}]")
        return ("assistant", "\n".join(parts)) if parts else None
    if rtype == "ERROR_MESSAGE":
        err = str(obj.get("error") or obj.get("content") or "")
        return ("tool_error", err[:400]) if err else None
    return None


def _parse_claude_record(obj: dict[str, Any]) -> tuple[str, str] | None:
    rtype = obj.get("type")
    msg = obj.get("message")
    if rtype in ("user", "assistant") and isinstance(msg, dict):
        return rtype, _extract_content_text(msg.get("content"))
    if isinstance(obj.get("role"), str) and obj.get("role") in ("user", "assistant"):
        return obj["role"], _extract_content_text(obj.get("content"))
    return None


def read_incremental_transcript(
    transcript_path: Path | None,
    agent: str,
    start_offset: int,
    *,
    stop_before_step: int | None = None,
    max_chars: int = 12000,
) -> tuple[list[dict[str, str]], int]:
    """Incrementally read new conversational turns from JSONL transcript starting at byte offset."""
    if not transcript_path or not transcript_path.is_file():
        return [], start_offset

    size = transcript_path.stat().st_size
    offset = 0 if start_offset < 0 or start_offset > size else start_offset
    events: list[dict[str, str]] = []
    seen_recent: set[tuple[str, str]] = set()
    codex_reply = ""
    new_offset = offset

    with transcript_path.open("rb") as fh:
        fh.seek(offset)
        while True:
            pos_before = fh.tell()
            raw_line = fh.readline()
            if not raw_line:
                break
            if not raw_line.endswith(b"\n"):
                # Incomplete trailing write; keep offset before this line.
                break
            try:
                obj = json.loads(raw_line.decode("utf-8", errors="replace"))
            except Exception:
                codex_reply = ""
                new_offset = fh.tell()
                continue
            if not isinstance(obj, dict):
                codex_reply = ""
                new_offset = fh.tell()
                continue

            if stop_before_step is not None and agent == "antigravity":
                step_idx = obj.get("step_index")
                if isinstance(step_idx, int) and step_idx >= stop_before_step:
                    # Leave offset right before the CHECKPOINT step
                    new_offset = pos_before
                    break

            new_offset = fh.tell()

            parsed: tuple[str, str] | None
            if agent == "codex":
                # Codex also writes its native summary as an assistant reply before compacted.
                # Only token accounting may intervene. Compare the full text before truncation.
                if codex_reply:
                    kind = obj.get("type")
                    payload = obj.get("payload")
                    if kind == "token_usage_record" or (
                        kind == "event_msg" and isinstance(payload, dict) and payload.get("type") == "token_count"
                    ):
                        continue
                    if kind == "compacted" and isinstance(payload, dict):
                        message = payload.get("message")
                        if isinstance(message, str) and message.startswith("Another language model started to solve this problem "):
                            message = message.partition("\n")[2]
                        if message == codex_reply:
                            duplicate = events.pop()
                            seen_recent.remove(("assistant", duplicate["text"][:120]))
                    codex_reply = ""
                parsed = _parse_codex_record(obj)
            elif agent == "antigravity":
                parsed = _parse_antigravity_record(obj)
            else:
                parsed = _parse_claude_record(obj) or _parse_codex_record(obj) or _parse_antigravity_record(obj)

            if not parsed:
                continue
            role, text = parsed
            cleaned = _strip_injected_noise(text)
            if not cleaned:
                continue
            sig = (role, cleaned[:120])
            if sig in seen_recent:
                continue
            seen_recent.add(sig)
            events.append({"role": role, "text": cleaned[:1600]})
            if agent == "codex" and obj.get("type") == "response_item" and role == "assistant":
                codex_reply = text

    # Keep the latest events within max_chars budget
    trimmed: list[dict[str, str]] = []
    budget = 0
    for item in reversed(events):
        cost = len(item["text"]) + 24
        if trimmed and budget + cost > max_chars:
            break
        trimmed.append(item)
        budget += cost
    trimmed.reverse()
    return trimmed, new_offset


def scan_antigravity_checkpoint(
    transcript_path: Path | None,
    scan_offset: int,
    last_checkpoint_step: int,
) -> tuple[int | None, int]:
    """Fast incremental scan for Antigravity CHECKPOINT steps in transcript.jsonl."""
    if not transcript_path or not transcript_path.is_file():
        return None, scan_offset

    size = transcript_path.stat().st_size
    if size <= scan_offset:
        return None, scan_offset

    offset = 0 if scan_offset < 0 or scan_offset > size else scan_offset
    with transcript_path.open("rb") as fh:
        fh.seek(offset)
        chunk = fh.read()
        end_offset = fh.tell()

    if b'"CHECKPOINT"' not in chunk:
        return None, end_offset

    latest_step: int | None = None
    for raw_line in chunk.splitlines():
        if b'"CHECKPOINT"' not in raw_line:
            continue
        try:
            obj = json.loads(raw_line.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("type") == "CHECKPOINT":
            step_idx = obj.get("step_index")
            if isinstance(step_idx, int) and step_idx > last_checkpoint_step:
                latest_step = step_idx if latest_step is None else max(latest_step, step_idx)
    return latest_step, end_offset


def _extract_last_stage_label(log_text: str) -> str:
    matches = list(STAGE_HEADER_RE.finditer(log_text or ""))
    if not matches:
        return ""
    return matches[-1].group(0).strip().lstrip("#").strip()


def format_reinject_payload(
    log_path: Path,
    log_text: str,
    *,
    unsaved_user_turns: int = 0,
) -> str:
    if unsaved_user_turns > 0:
        last_stage = _extract_last_stage_label(log_text)
        stage_hint = f"（最后记录于 {last_stage}）" if last_stage else ""
        header = (
            f"[MemoryLog 自动回读注入 | 来源: {log_path.as_posix()} | 注意：外部记忆存在滞后]\n"
            f"检测到上次保存外部记忆{stage_hint}之后，本会话在压缩前又新增了 {unsaved_user_turns} 轮未执行 /save-memory 的用户对话。\n"
            f"请把以下笔记本作为早期背景与已排雷参考；若系统本次原生压缩摘要中包含更新的决策、改动或指令，一律以较新的系统压缩摘要为准，切勿用下方旧版【当前生效真相面板】覆盖新结论！\n\n"
        )
    else:
        header = (
            f"[MemoryLog 自动回读注入 | 来源: {log_path.as_posix()}]\n"
            f"以下为本会话在压缩前沉淀的完整外部记忆，请严格遵守顶部铁律，以最底部【当前生效真相面板】为唯一事实基准继续推进：\n\n"
        )
    return f"{INJECT_BEGIN}\n{header}{log_text.strip()}\n{INJECT_END}"
