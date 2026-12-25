"""Thin CLI helper for the save-memory skill: writes agent-authored summary via memorylog_hook.py ManualSave."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def _find_repo_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "hooks" / "memorylog" / "memorylog_hook.py").is_file():
            return parent
    raise FileNotFoundError("Could not locate hooks/memorylog/memorylog_hook.py relative to save_memory.py")


def _load_memorylog_defaults(repo_root: Path) -> tuple[str, int]:
    memory_root = os.environ.get("MEMORYLOG_ROOT") or "~/.agent-memory"
    max_lines = int(os.environ.get("MEMORYLOG_MAX_LINES") or 280)
    local_cfg = repo_root / "nacos.local.json"
    if local_cfg.is_file():
        try:
            data = json.loads(local_cfg.read_text(encoding="utf-8-sig"))
            opts: dict[str, object] = {}
            for entry in data.get("managedHooks") or []:
                if isinstance(entry, dict) and entry.get("id") == "memorylog":
                    raw_opts = entry.get("options")
                    if isinstance(raw_opts, dict):
                        opts = raw_opts
                    break
            if not os.environ.get("MEMORYLOG_ROOT") and opts.get("memoryRoot"):
                memory_root = str(opts["memoryRoot"])
            if not os.environ.get("MEMORYLOG_MAX_LINES") and opts.get("maxLines"):
                max_lines = int(opts["maxLines"])
        except Exception:
            pass
    return memory_root, max_lines


def _detect_context(args: argparse.Namespace) -> tuple[str, str, str, str | None]:
    agent = args.agent
    session_id = args.session_id
    cwd = args.cwd or os.getcwd()
    transcript = args.transcript_path

    if not agent:
        if os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or os.environ.get("ANTIGRAVITY_AGENT"):
            agent = "antigravity"
        elif os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID"):
            agent = "codex"
        elif os.environ.get("CLAUDE_SESSION_ID"):
            agent = "claude-code"
        else:
            raise SystemExit("Unable to auto-detect --agent; pass --agent antigravity|codex|claude-code|cursor.")

    if not session_id:
        if agent == "antigravity":
            session_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or os.environ.get("ANTIGRAVITY_ROOT_CONVERSATION_ID")
        elif agent == "codex":
            session_id = os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID")
        elif agent == "claude-code":
            session_id = os.environ.get("CLAUDE_SESSION_ID")

    if not session_id:
        raise SystemExit(f"Unable to auto-detect --session-id for agent={agent}; pass --session-id explicitly.")

    if not transcript and agent == "antigravity":
        app_data = os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
        if app_data:
            cand = Path(app_data) / "brain" / session_id / ".system_generated" / "logs" / "transcript_full.jsonl"
            if cand.is_file():
                transcript = str(cand)

    return agent, session_id, cwd, transcript


def main() -> int:
    parser = argparse.ArgumentParser(description="Save agent-authored memory stage into MemoryLog.")
    parser.add_argument("--agent", choices=("antigravity", "codex", "claude-code", "cursor"), default=None)
    parser.add_argument("--session-id", default=None)
    parser.add_argument("--cwd", default=None)
    parser.add_argument("--transcript-path", default=None)
    parser.add_argument("--memory-root", default=None)
    parser.add_argument("--max-lines", type=int, default=None)
    parser.add_argument("--milestone", default=None)
    parser.add_argument("--milestone-file", default=None)
    parser.add_argument("--truth", default=None)
    parser.add_argument("--truth-file", default=None)
    args = parser.parse_args()

    milestone = Path(args.milestone_file).read_text(encoding="utf-8-sig").strip() if args.milestone_file else (args.milestone or "").strip()
    truth = Path(args.truth_file).read_text(encoding="utf-8-sig").strip() if args.truth_file else (args.truth or "").strip()
    if not milestone and not truth:
        raise SystemExit("Provide at least --milestone/--milestone-file or --truth/--truth-file.")

    repo_root = _find_repo_root()
    default_root, default_max = _load_memorylog_defaults(repo_root)
    memory_root = args.memory_root or default_root
    max_lines = args.max_lines or default_max
    agent, session_id, cwd, transcript = _detect_context(args)

    payload: dict[str, object] = {
        "session_id": session_id,
        "conversationId": session_id,
        "cwd": cwd,
        "workspacePaths": [cwd],
        "milestone_markdown": milestone,
        "truth_markdown": truth,
    }
    if transcript:
        payload["transcript_path"] = transcript
        payload["transcriptPath"] = transcript

    hook_script = repo_root / "hooks" / "memorylog" / "memorylog_hook.py"
    env = os.environ.copy()
    env.pop("MEMORYLOG_INTERNAL", None)
    proc = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(hook_script),
            "--agent",
            agent,
            "--event",
            "ManualSave",
            "--memory-root",
            str(memory_root),
            "--max-lines",
            str(max_lines),
        ],
        input=json.dumps(payload, ensure_ascii=False),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr or proc.stdout)
        return proc.returncode
    sys.stdout.write(proc.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
