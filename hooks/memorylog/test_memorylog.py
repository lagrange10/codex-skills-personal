"""Unit & end-to-end tests for hooks/memorylog covering all DoD criteria."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HOOK_DIR = Path(__file__).resolve().parent
HOOK_SCRIPT = HOOK_DIR / "memorylog_hook.py"

sys.path.insert(0, str(HOOK_DIR))
import memorylog_core as core  # noqa: E402


def invoke_hook(
    agent: str,
    event: str,
    payload: dict,
    memory_root: Path,
    *,
    summarizer: str = "rules",
    max_lines: int = 280,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, dict, str]:
    env = os.environ.copy()
    env.pop("MEMORYLOG_INTERNAL", None)
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(HOOK_SCRIPT),
            "--agent",
            agent,
            "--event",
            event,
            "--memory-root",
            str(memory_root),
            "--max-lines",
            str(max_lines),
            "--summarizer",
            summarizer,
        ],
        input=json.dumps(payload, ensure_ascii=False),
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=env,
        check=False,
    )
    out = json.loads(proc.stdout.strip()) if proc.stdout.strip() else {}
    return proc.returncode, out, proc.stderr


class MemoryLogTests(unittest.TestCase):
    def test_codex_lifecycle_byte_stable_prefix_and_reinject(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mem_root = base / "AgentMemory"
            transcript = base / "rollout-demo.jsonl"
            sid = "codex-sess-001"
            cwd = str(base / "proj")

            # 1. SessionStart creates log + state
            rc, out, err = invoke_hook("codex", "SessionStart", {"session_id": sid, "cwd": cwd, "transcript_path": str(transcript)}, mem_root)
            self.assertEqual(rc, 0, err)
            self.assertEqual(out, {})
            paths = core.session_paths(mem_root, "codex", cwd, sid)
            self.assertTrue(paths["log"].is_file())
            self.assertTrue(paths["state"].is_file())

            # 2. Write stage 1 transcript and trigger PreCompact #1
            transcript.write_text(
                "\n".join([
                    json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "尝试用 Redis 锁解决并发冲突 src/lock.py"}}),
                    json.dumps({"type": "event_msg", "payload": {"type": "agent_message", "message": "测试发现 Redis 锁在断网重连后超时失败，决定放弃该方案。"}}),
                ]) + "\n",
                encoding="utf-8",
            )
            rc, out, err = invoke_hook("codex", "PreCompact", {"session_id": sid, "cwd": cwd, "transcript_path": str(transcript)}, mem_root)
            self.assertEqual(rc, 0, err)
            log_after_1 = paths["log"].read_text(encoding="utf-8")
            prefix_1 = log_after_1.split(core.APPEND_MARKER, 1)[0]
            self.assertIn("### [阶段 1]", prefix_1)

            # 3. Append stage 2 transcript and trigger PreCompact #2
            with transcript.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "改为数据库乐观锁版本字段 src/order.py"}}) + "\n")
                fh.write(json.dumps({"type": "event_msg", "payload": {"type": "agent_message", "message": "已采纳乐观锁并跑通单测，禁止回退到 Redis 锁。"}}) + "\n")
            rc, out, err = invoke_hook("codex", "PreCompact", {"session_id": sid, "cwd": cwd, "transcript_path": str(transcript)}, mem_root)
            self.assertEqual(rc, 0, err)
            log_after_2 = paths["log"].read_text(encoding="utf-8")
            prefix_2 = log_after_2.split(core.APPEND_MARKER, 1)[0]

            # Byte-exact prefix stability check!
            self.assertTrue(prefix_2.startswith(prefix_1), "Stage 1 bytes must remain 100% unchanged after stage 2!")
            self.assertIn("### [阶段 2]", prefix_2)
            self.assertIn("乐观锁", core.extract_truth_panel(log_after_2))

            # 4. PostCompact marks pending_reinject, UserPromptSubmit injects once then clears
            rc, out, err = invoke_hook("codex", "PostCompact", {"session_id": sid, "cwd": cwd, "transcript_path": str(transcript)}, mem_root)
            self.assertEqual(rc, 0, err)
            self.assertEqual(out, {})

            rc, out, err = invoke_hook("codex", "UserPromptSubmit", {"session_id": sid, "cwd": cwd, "transcript_path": str(transcript)}, mem_root)
            self.assertEqual(rc, 0, err)
            ctx = out.get("hookSpecificOutput", {}).get("additionalContext", "")
            self.assertIn(core.INJECT_BEGIN, ctx)
            self.assertIn("乐观锁", ctx)

            # Second UserPromptSubmit must be a zero-injection fast path
            rc, out2, err = invoke_hook("codex", "UserPromptSubmit", {"session_id": sid, "cwd": cwd, "transcript_path": str(transcript)}, mem_root)
            self.assertEqual(rc, 0, err)
            self.assertEqual(out2, {})

    def test_soft_prune_over_280_lines_archives_oldest_stages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mem_root = base / "AgentMemory"
            paths = core.session_paths(mem_root, "codex", str(base), "prune-sess")
            core.ensure_session_files(paths, "codex", "prune-sess", str(base), None)

            text = paths["log"].read_text(encoding="utf-8")
            big_lines = "\n".join(f"- [已采纳] 探索项 {i} -> 验证现象 {i} -> 结论保留 {i}" for i in range(60))
            for stage in range(1, 7):
                text = core.assemble_memory_log(text, stage, big_lines, core.DEFAULT_TRUTH_BODY)
            self.assertGreater(len(text.splitlines()), 280)

            pruned, moved = core.soft_prune_if_needed(text, paths["archive"], max_lines=280)
            self.assertGreater(moved, 0)
            self.assertLessEqual(len(pruned.splitlines()), 280)
            self.assertTrue(paths["archive"].is_file())
            self.assertIn(core.ARCHIVE_INDEX_PREFIX, pruned)
            self.assertIn("### [阶段 1]", paths["archive"].read_text(encoding="utf-8"))
            self.assertIn("### [阶段 6]", pruned)

    def test_fail_open_on_summarizer_error_logs_and_keeps_progress(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mem_root = base / "AgentMemory"
            transcript = base / "rollout-err.jsonl"
            transcript.write_text(
                json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "排查支付回调超时"}}) + "\n",
                encoding="utf-8",
            )
            # Point openai mode to an unreachable localhost port -> must fail-open, log error, fallback to rules
            rc, out, err = invoke_hook(
                "codex",
                "PreCompact",
                {"session_id": "err-sess", "cwd": str(base), "transcript_path": str(transcript)},
                mem_root,
                summarizer="openai",
                extra_env={
                    "MEMORYLOG_API_BASE": "http://127.0.0.1:9",
                    "MEMORYLOG_API_KEY": "dummy",
                    "MEMORYLOG_MODEL": "dummy-model",
                    "MEMORYLOG_MODEL_TIMEOUT": "1",
                },
            )
            self.assertEqual(rc, 0, err)
            self.assertEqual(out, {})
            self.assertTrue((mem_root / "hook_error.log").is_file())
            self.assertIn("openai summarizer fallback", (mem_root / "hook_error.log").read_text(encoding="utf-8"))
            paths = core.session_paths(mem_root, "codex", str(base), "err-sess")
            self.assertIn("支付回调超时", paths["log"].read_text(encoding="utf-8"))

    def test_antigravity_stop_and_checkpoint_preinvocation_reinject(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mem_root = base / "AgentMemory"
            transcript = base / "transcript.jsonl"
            cid = "agy-conv-001"
            cwd = str(base / "workspace")

            # 1. SessionStart
            rc, out, _ = invoke_hook(
                "antigravity",
                "SessionStart",
                {"conversationId": cid, "workspacePaths": [cwd], "transcriptPath": str(transcript)},
                mem_root,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(out, {})

            # 2. Normal turn written + Stop captures stage 1
            transcript.write_text(
                "\n".join([
                    json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>\n修好登录态刷新 Bug app/auth.ts\n</USER_REQUEST>"}),
                    json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE", "content": "已排除本地缓存问题，确定是 refresh token 竞态。"}),
                ]) + "\n",
                encoding="utf-8",
            )
            rc, out, _ = invoke_hook(
                "antigravity",
                "Stop",
                {"conversationId": cid, "workspacePaths": [cwd], "transcriptPath": str(transcript), "terminationReason": "NO_TOOL_CALL"},
                mem_root,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(out, {})

            # 3. Normal PreInvocation before compaction -> fast no-op
            rc, out, _ = invoke_hook(
                "antigravity",
                "PreInvocation",
                {"conversationId": cid, "workspacePaths": [cwd], "transcriptPath": str(transcript), "invocationNum": 0},
                mem_root,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(out, {})

            # 4. Tail turn + CHECKPOINT written by Antigravity compaction
            with transcript.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"step_index": 2, "type": "USER_INPUT", "content": "千万别改 cookie 域名"}) + "\n")
                fh.write(json.dumps({"step_index": 3, "type": "CHECKPOINT", "content": "# Resuming from a compaction"}) + "\n")

            rc, out, _ = invoke_hook(
                "antigravity",
                "PreInvocation",
                {"conversationId": cid, "workspacePaths": [cwd], "transcriptPath": str(transcript), "invocationNum": 0},
                mem_root,
            )
            self.assertEqual(rc, 0)
            steps = out.get("injectSteps")
            self.assertIsInstance(steps, list)
            msg = steps[0]["systemMessage"]["systemMessage"]
            self.assertIn("千万别改 cookie 域名", msg)
            self.assertIn("refresh token 竞态", msg)

            # 5. Next PreInvocation (tool follow-up invocationNum=1) must NOT reinject!
            rc, out2, _ = invoke_hook(
                "antigravity",
                "PreInvocation",
                {"conversationId": cid, "workspacePaths": [cwd], "transcriptPath": str(transcript), "invocationNum": 1},
                mem_root,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(out2, {})

    def test_internal_recursion_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mem_root = Path(tmp) / "AgentMemory"
            rc, out, _ = invoke_hook(
                "codex",
                "SessionStart",
                {"session_id": "guard-sess", "cwd": tmp},
                mem_root,
                extra_env={"MEMORYLOG_INTERNAL": "1"},
            )
            self.assertEqual(rc, 0)
            self.assertEqual(out, {})
            self.assertFalse(mem_root.exists())


if __name__ == "__main__":
    unittest.main()
