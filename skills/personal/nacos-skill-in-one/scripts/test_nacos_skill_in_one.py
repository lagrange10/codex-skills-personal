"""Isolated end-to-end tests for nacos-skill-in-one cross-device & multi-agent migration.

Uses a temporary local bare Git repo and temporary Agent directories; never touches
real user Agent directories or remote repositories.
"""

from __future__ import annotations

import json
import importlib.util
from unittest import mock
import os
from pathlib import Path
import py_compile
import subprocess
import sys
import tempfile
import unittest


SCRIPTS_DIR = Path(__file__).resolve().parent


def run_cmd(args: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def run_py(script: str, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return run_cmd([sys.executable, "-X", "utf8", str(SCRIPTS_DIR / script), *args], check=check)


def init_bare_and_device_a(base: Path) -> tuple[Path, Path]:
    bare = base / "remote.git"
    run_cmd(["git", "init", "--bare", "-b", "main", str(bare)])

    repo_a = base / "device-a"
    run_cmd(["git", "clone", str(bare), str(repo_a)])
    run_cmd(["git", "config", "user.name", "Test User"], cwd=repo_a)
    run_cmd(["git", "config", "user.email", "test@example.invalid"], cwd=repo_a)
    run_cmd(["git", "checkout", "-b", "main"], cwd=repo_a, check=False)

    (repo_a / ".gitignore").write_text("nacos.local.json\n__pycache__/\n", encoding="utf-8")
    (repo_a / "nacos.config.json").write_text(
        json.dumps(
            {
                "repository": {"url": str(bare), "branch": "main", "visibility": "private", "status": "verified"},
                "paths": {
                    "sourceRoot": "skills/personal",
                    "codexSkillsRoot": str(base / "device-a-codex"),
                    "backupRoot": str(base / "device-a-backups"),
                },
                "linkType": "junction",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (repo_a / "skill-links.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "sourceRoot": "skills/personal",
                "destinationRoot": "%USERPROFILE%/.codex/skills/personal",
                "linkType": "junction",
                "localOnlySkills": [],
                "legacyPaths": [],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    skill_dir = repo_a / "skills" / "personal" / "alpha-skill"
    (skill_dir / "scripts").mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: alpha-skill\ndescription: Alpha test skill.\n---\n\n# Alpha\n",
        encoding="utf-8",
    )
    (skill_dir / "scripts" / "run.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    run_cmd(["git", "add", "."], cwd=repo_a)
    # Mark script executable (100755) in Git index to test cross-platform sync!
    run_cmd(["git", "update-index", "--chmod=+x", "skills/personal/alpha-skill/scripts/run.sh"], cwd=repo_a)
    run_cmd(["git", "commit", "-m", "init alpha skill"], cwd=repo_a)
    run_cmd(["git", "push", "-u", "origin", "main"], cwd=repo_a)
    return bare, repo_a


def make_local_config(base: Path, name: str = "b") -> tuple[Path, dict[str, Path]]:
    roots = {
        "codex": base / f"{name}-codex" / "personal",
        "claude-code": base / f"{name}-claude" / "skills",
        "antigravity": base / f"{name}-gemini" / "config" / "skills",
        "workbuddy": base / f"{name}-workbuddy" / "skills",
    }
    for path in roots.values():
        path.mkdir(parents=True, exist_ok=True)
    local_cfg = base / f"nacos.local.{name}.json"
    local_cfg.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "agents": {
                    agent: {
                        "enabled": True,
                        "skillsRoot": str(path),
                        "detectRoot": str(path.parent),
                    }
                    for agent, path in roots.items()
                },
                "localOnlySkills": {},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return local_cfg, roots


class GitHubDescriptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("nacos_manage", SCRIPTS_DIR / "manage.py")
        cls.manage = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.manage)

    def test_url_parsing(self):
        parse = self.manage.github_slug
        for url in ("https://github.com/owner/name.git", "git@github.com:owner/name.git", "ssh://git@github.com/owner/name"):
            self.assertEqual(parse(url), "owner/name")
        for url in ("https://example.com/owner/name", "https://github.com.evil/owner/name", "https://github.com/owner/name/extra"):
            self.assertIsNone(parse(url))

    def test_skips_and_validation_never_invoke_gh(self):
        with mock.patch.object(self.manage, "repository_slug", return_value="owner/name"), mock.patch.object(self.manage, "run") as run:
            self.assertEqual(self.manage.github_description(Path("."), offline=True)["status"], "skipped")
            for value in (" ", "x" * 351, "ghp_" + "x" * 25):
                with self.assertRaises(ValueError):
                    self.manage.github_description(Path("."), description=value)
            run.assert_not_called()
        with mock.patch.object(self.manage, "repository_slug", return_value=None), mock.patch.object(self.manage, "run") as run:
            self.assertFalse(self.manage.github_description(Path("."))["isGitHub"])
            run.assert_not_called()

    def test_read_update_and_verify_mocked_gh(self):
        old = subprocess.CompletedProcess([], 0, stdout=json.dumps({"description": "old", "url": "https://github.com/owner/name"}))
        new = subprocess.CompletedProcess([], 0, stdout=json.dumps({"description": "new", "url": "https://github.com/owner/name"}))
        with mock.patch.object(self.manage, "repository_slug", return_value="owner/name"), mock.patch.object(self.manage.shutil, "which", return_value="mock-gh"), mock.patch.object(self.manage, "run", side_effect=[old, subprocess.CompletedProcess([], 0), new]) as run:
            result = self.manage.github_description(Path("."), description="new")
            self.assertEqual((result["previousDescription"], result["description"], result["updated"]), ("old", "new", True))
            self.assertEqual(run.call_args_list[1].args, ("mock-gh", "repo", "edit", "owner/name", "--description", "new"))
        with mock.patch.object(self.manage, "repository_slug", return_value="owner/name"), mock.patch.object(self.manage.shutil, "which", return_value="mock-gh"), mock.patch.object(self.manage, "run", side_effect=[old, subprocess.CompletedProcess([], 0), old]):
            with self.assertRaises(RuntimeError):
                self.manage.github_description(Path("."), description="new")

    def test_remote_fallback(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(self.manage, "run", return_value=subprocess.CompletedProcess([], 0, stdout="git@github.com:owner/name.git")), mock.patch.object(self.manage, "git", return_value="mock-git"):
            self.assertEqual(self.manage.repository_slug(Path(tmp)), "owner/name")


class NacosSkillInOneTests(unittest.TestCase):
    def test_memorylog_python_launcher(self) -> None:
        import hooks_manager

        repo = SCRIPTS_DIR.parents[3]
        manifest = hooks_manager.discover_repo_hooks(repo)["memorylog"]
        for python, powershell in (
            ("C:/Python/python.exe", "C:/Python/python.exe"),
            ("C:/O'Brien Tools/python.exe", "& 'C:/O''Brien Tools/python.exe'"),
        ):
            ctx = hooks_manager.build_render_context(repo, manifest, {"python": python})
            for agent in ("codex", "antigravity"):
                spec = manifest["agents"][agent]
                data = hooks_manager.compute_agent_hooks_update({}, spec["format"], manifest, spec, ctx)
                expected = powershell if agent == "codex" and os.name == "nt" else f'"{python}"'
                for event in spec["events"]:
                    handlers = data["hooks"][event][0]["hooks"] if agent == "codex" else data[spec["hookKey"]][event]
                    self.assertEqual(handlers[0]["command"].split(" -X utf8 ")[0], expected)

    def test_scripts_compile_cleanly(self) -> None:
        for name in ("manage.py", "hooks_manager.py", "migrate-agent-skills.py", "safe-sync.py", "update-personal-skills.py"):
            py_compile.compile(str(SCRIPTS_DIR / name), doraise=True)

    def test_cross_device_bootstrap_sync_100755_rename_delete_across_four_agents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bare, repo_a = init_bare_and_device_a(base)
            repo_b = base / "device-b"
            local_b, roots_b = make_local_config(base, "b")

            # Pre-create an unrelated local skill in Claude Code to ensure it is never touched
            unrelated_claude = roots_b["claude-code"] / "env-setup"
            unrelated_claude.mkdir()
            (unrelated_claude / "SKILL.md").write_text("---\nname: env-setup\ndescription: local\n---\n", encoding="utf-8")

            # 1. Device B bootstrap clones and auto-links all 4 configured agents
            boot = run_py(
                "manage.py",
                "bootstrap",
                "--url",
                str(bare),
                "--repo",
                str(repo_b),
                "--local-config",
                str(local_b),
                "--codex-skills-root",
                str(roots_b["codex"].parent),
            )
            self.assertEqual(boot.returncode, 0, boot.stderr + boot.stdout)
            for agent, root in roots_b.items():
                entry = root / "alpha-skill"
                self.assertTrue((entry / "SKILL.md").is_file(), f"{agent} missing alpha-skill")
                self.assertEqual(entry.resolve(), (repo_b / "skills" / "personal" / "alpha-skill").resolve())

            val = run_py(
                "manage.py",
                "validate",
                "--repo",
                str(repo_b),
                "--all-agents",
                "--local-config",
                str(local_b),
                "--codex-skills-root",
                str(roots_b["codex"].parent),
            )
            self.assertEqual(val.returncode, 0, val.stdout + val.stderr)
            self.assertEqual(json.loads(val.stdout)["status"], "ok")

            # 2. Device A adds beta-skill with an executable 100755 script and pushes
            beta = repo_a / "skills" / "personal" / "beta-skill"
            (beta / "scripts").mkdir(parents=True, exist_ok=True)
            (beta / "SKILL.md").write_text("---\nname: beta-skill\ndescription: Beta\n---\n", encoding="utf-8")
            (beta / "scripts" / "exec.sh").write_text("#!/bin/sh\necho beta\n", encoding="utf-8")
            run_cmd(["git", "add", "."], cwd=repo_a)
            run_cmd(["git", "update-index", "--chmod=+x", "skills/personal/beta-skill/scripts/exec.sh"], cwd=repo_a)
            run_cmd(["git", "commit", "-m", "add beta executable skill"], cwd=repo_a)
            run_cmd(["git", "push", "origin", "main"], cwd=repo_a)

            # Device B runs multi-agent sync (must accept 100755 blob and link all 4 agents)
            sync = run_py(
                "update-personal-skills.py",
                "--repo",
                str(repo_b),
                "--all-agents",
                "--local-config",
                str(local_b),
                "--codex-skills-root",
                str(roots_b["codex"].parent),
            )
            self.assertEqual(sync.returncode, 0, sync.stdout + sync.stderr)
            for agent, root in roots_b.items():
                self.assertTrue((root / "beta-skill" / "SKILL.md").is_file(), f"{agent} missing beta-skill after sync")

            # 3. Rename beta-skill -> gamma-skill across ALL 4 agents without broken links
            ren = run_py(
                "manage.py",
                "rename",
                "beta-skill",
                "gamma-skill",
                "--repo",
                str(repo_b),
                "--local-config",
                str(local_b),
                "--codex-skills-root",
                str(roots_b["codex"].parent),
            )
            self.assertEqual(ren.returncode, 0, ren.stdout + ren.stderr)
            ren_data = json.loads(ren.stdout)
            self.assertEqual({item["agent"] for item in ren_data["migratedLinks"]}, set(roots_b.keys()))
            for agent, root in roots_b.items():
                self.assertFalse(os.path.lexists(root / "beta-skill"), f"{agent} still has old beta-skill link")
                self.assertTrue((root / "gamma-skill" / "SKILL.md").is_file(), f"{agent} missing gamma-skill link")

            val_after_rename = run_py(
                "manage.py",
                "validate",
                "--repo",
                str(repo_b),
                "--all-agents",
                "--local-config",
                str(local_b),
                "--codex-skills-root",
                str(roots_b["codex"].parent),
            )
            self.assertEqual(val_after_rename.returncode, 0, val_after_rename.stdout + val_after_rename.stderr)

            # 4. Delete gamma-skill across ALL 4 agents (with --allow-dirty since rename wasn't committed)
            dele = run_py(
                "manage.py",
                "delete",
                "gamma-skill",
                "--repo",
                str(repo_b),
                "--local-config",
                str(local_b),
                "--codex-skills-root",
                str(roots_b["codex"].parent),
                "--apply",
                "--allow-dirty",
            )
            self.assertEqual(dele.returncode, 0, dele.stdout + dele.stderr)
            self.assertFalse((repo_b / "skills" / "personal" / "gamma-skill").exists())
            for agent, root in roots_b.items():
                self.assertFalse(os.path.lexists(root / "gamma-skill"), f"{agent} retained deleted gamma-skill link")
            # Unrelated Claude directory must still be untouched
            self.assertTrue((unrelated_claude / "SKILL.md").is_file())

    def test_compatibility_filtering_and_subdoc_relative_link_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / "repo" / "skills" / "personal"
            (base / "repo" / "deployments").mkdir(parents=True, exist_ok=True)
            (base / "repo" / "deployments" / "doc.md").write_text("# Doc\n", encoding="utf-8")

            win_codex = source / "win-codex-only"
            (win_codex / "docs").mkdir(parents=True, exist_ok=True)
            (win_codex / "SKILL.md").write_text(
                "---\nname: win-codex-only\ndescription: Restricted\nmetadata:\n  os: [windows]\n  agents: [codex]\n---\n",
                encoding="utf-8",
            )
            (win_codex / "docs" / "guide.md").write_text(
                "See [deployment](../../../../deployments/doc.md).\n",
                encoding="utf-8",
            )

            dest_claude = base / "claude-skills"
            res_claude = run_py(
                "migrate-agent-skills.py",
                "--source",
                str(source),
                "--canonical-root",
                str(source),
                "--destination",
                str(dest_claude),
                "--max-depth",
                "1",
                "--agent-id",
                "claude-code",
                "--platform",
                "windows",
                "--apply",
            )
            self.assertEqual(res_claude.returncode, 0, res_claude.stderr)
            data_claude = json.loads(res_claude.stdout)
            self.assertEqual(len(data_claude["linked"]), 0)
            self.assertEqual(len(data_claude["skipped"]), 1)
            self.assertIn("incompatible agent", data_claude["skipped"][0]["reason"])

            dest_linux = base / "linux-codex"
            res_linux = run_py(
                "migrate-agent-skills.py",
                "--source",
                str(source),
                "--canonical-root",
                str(source),
                "--destination",
                str(dest_linux),
                "--max-depth",
                "1",
                "--agent-id",
                "codex",
                "--platform",
                "linux",
                "--apply",
            )
            data_linux = json.loads(res_linux.stdout)
            self.assertEqual(len(data_linux["skipped"]), 1)
            self.assertIn("incompatible os", data_linux["skipped"][0]["reason"])

            dest_codex = base / "codex-skills"
            res_codex = run_py(
                "migrate-agent-skills.py",
                "--source",
                str(source),
                "--canonical-root",
                str(source),
                "--destination",
                str(dest_codex),
                "--max-depth",
                "1",
                "--agent-id",
                "codex",
                "--platform",
                "windows",
                "--apply",
            )
            data_codex = json.loads(res_codex.stdout)
            self.assertEqual(len(data_codex["linked"]), 1)
            self.assertTrue(
                any(w.get("file") == "docs/guide.md" for w in data_codex["warnings"]),
                f"Expected sub-document broken relative link warning, got {data_codex['warnings']}",
            )

    def test_validate_detects_broken_repo_link_and_upload_check_catches_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bare, repo_a = init_bare_and_device_a(base)
            local_a, roots_a = make_local_config(base, "a")

            # Link alpha-skill into all 4 agents
            link = run_py(
                "manage.py",
                "agents",
                "link",
                "--repo",
                str(repo_a),
                "--local-config",
                str(local_a),
                "--apply",
            )
            self.assertEqual(link.returncode, 0, link.stdout + link.stderr)

            # Simulate someone manually deleting a repo skill directory without cleaning links
            ghost = repo_a / "skills" / "personal" / "ghost-skill"
            ghost.mkdir()
            (ghost / "SKILL.md").write_text("---\nname: ghost-skill\ndescription: Ghost\n---\n", encoding="utf-8")
            run_py(
                "manage.py",
                "agents",
                "link",
                "--repo",
                str(repo_a),
                "--local-config",
                str(local_a),
                "--skill",
                "ghost-skill",
                "--apply",
            )
            # Remove the source directory directly -> leaves broken junctions in all 4 agents
            (ghost / "SKILL.md").unlink()
            ghost.rmdir()

            val = run_py(
                "manage.py",
                "validate",
                "--repo",
                str(repo_a),
                "--all-agents",
                "--local-config",
                str(local_a),
            )
            self.assertEqual(val.returncode, 1)
            val_data = json.loads(val.stdout)
            self.assertEqual(val_data["status"], "failed")
            for agent in roots_a:
                self.assertEqual(len(val_data["agents"][agent]["brokenRepoLinks"]), 1, f"{agent} should report broken link")

            # Upload-check detects secret pattern
            fake_secret = "ts" + "key-auth-1234567890abcdef"
            (repo_a / "skills" / "personal" / "alpha-skill" / "leak.txt").write_text(
                f"token={fake_secret}\n",
                encoding="utf-8",
            )
            uc_bad = run_py("manage.py", "upload-check", "--repo", str(repo_a), "--skill", "alpha-skill", "--offline")
            self.assertEqual(uc_bad.returncode, 1)
            self.assertIn("疑似敏感信息", uc_bad.stdout)

            (repo_a / "skills" / "personal" / "alpha-skill" / "leak.txt").unlink()
            uc_ok = run_py("manage.py", "upload-check", "--repo", str(repo_a), "--skill", "alpha-skill", "--offline")
            self.assertEqual(uc_ok.returncode, 0, uc_ok.stdout + uc_ok.stderr)
            self.assertEqual(json.loads(uc_ok.stdout)["status"], "ok")

    def test_extra_skills_and_shared_rules_across_agents(self):
        with tempfile.TemporaryDirectory(prefix="nacos-rules-extras-") as tmp:
            base = Path(tmp)
            _, repo_a = init_bare_and_device_a(base)

            # Create a local private skill outside the public git repo
            private_skill = base / "local-private" / "private-review"
            private_skill.mkdir(parents=True)
            (private_skill / "SKILL.md").write_text("---\nname: private-review\ndescription: Private\n---\n", encoding="utf-8")

            # Create a canonical shared rule file
            rule_src = base / "rules" / "coding-style.md"
            rule_src.parent.mkdir(parents=True)
            rule_src.write_text("# Coding Style\n- Keep it clean.\n", encoding="utf-8")

            # Prepare agent roots and global rule files
            codex_skills = base / "a-codex" / "personal"
            claude_skills = base / "a-claude" / "skills"
            agy_skills = base / "a-gemini" / "config" / "skills"
            cursor_skills = base / "a-cursor" / "skills"
            for p in (codex_skills, claude_skills, agy_skills, cursor_skills):
                p.mkdir(parents=True)

            codex_rule = base / "a-codex" / "AGENTS.md"
            codex_rule.write_text(f"# Codex\nRead `{rule_src.as_posix()}` before coding.\n", encoding="utf-8")
            claude_rule = base / "a-claude" / "CLAUDE.md"
            claude_rule.write_text(f"@{codex_rule.as_posix()}\n\n# Claude notes\n", encoding="utf-8")
            agy_rule = base / "a-gemini" / "config" / "GEMINI.md"
            agy_rule.write_text("# My existing Gemini rule\nKeep writing vivid.\n", encoding="utf-8")
            cursor_rule = base / "a-cursor" / "rules" / "nacos-shared-rules.md"

            local_cfg = base / "nacos.local.json"
            local_cfg.write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "agents": {
                            "codex": {
                                "enabled": True,
                                "skillsRoot": str(codex_skills),
                                "detectRoot": str(codex_skills.parent),
                                "ruleFile": str(codex_rule),
                                "ruleMode": "marker-block",
                            },
                            "claude-code": {
                                "enabled": True,
                                "skillsRoot": str(claude_skills),
                                "detectRoot": str(claude_skills.parent),
                                "ruleFile": str(claude_rule),
                                "ruleMode": "marker-block",
                            },
                            "antigravity": {
                                "enabled": True,
                                "skillsRoot": str(agy_skills),
                                "detectRoot": str(agy_skills.parent),
                                "ruleFile": str(agy_rule),
                                "ruleMode": "marker-block",
                            },
                            "cursor": {
                                "enabled": True,
                                "skillsRoot": str(cursor_skills),
                                "detectRoot": str(cursor_skills.parent),
                                "ruleFile": str(cursor_rule),
                                "ruleMode": "dedicated-file",
                            },
                        },
                        "extraSkills": [
                            {"name": "private-review", "source": str(private_skill)},
                        ],
                        "sharedRules": [
                            {
                                "id": "coding-style",
                                "title": "Personal Coding Style",
                                "path": str(rule_src),
                                "when": "Before coding or reviewing",
                                "note": "Follow personal style unless overridden by project rules.",
                            }
                        ],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            # 1. Link repo + extraSkills across all 4 agents
            link_res = run_py("manage.py", "agents", "link", "--repo", str(repo_a), "--local-config", str(local_cfg), "--apply")
            self.assertEqual(link_res.returncode, 0, link_res.stdout + link_res.stderr)
            val_res = run_py("manage.py", "validate", "--repo", str(repo_a), "--all-agents", "--local-config", str(local_cfg))
            self.assertEqual(val_res.returncode, 0, val_res.stdout + val_res.stderr)
            for root in (codex_skills, claude_skills, agy_skills, cursor_skills):
                self.assertTrue((root / "private-review" / "SKILL.md").is_file())

            # 2. Rules validate fails before sync (antigravity & cursor missing)
            rv_before = run_py("manage.py", "rules", "validate", "--repo", str(repo_a), "--local-config", str(local_cfg))
            self.assertEqual(rv_before.returncode, 1)
            rv_before_data = json.loads(rv_before.stdout)
            self.assertEqual(rv_before_data["agents"]["codex"]["missing"], [])
            self.assertEqual(rv_before_data["agents"]["claude-code"]["missing"], [])
            self.assertEqual(rv_before_data["agents"]["antigravity"]["missing"], ["coding-style"])
            self.assertEqual(rv_before_data["agents"]["cursor"]["missing"], ["coding-style"])

            # 3. Preview rules sync does not write disk
            rs_preview = run_py("manage.py", "rules", "sync", "--repo", str(repo_a), "--local-config", str(local_cfg))
            self.assertEqual(rs_preview.returncode, 0, rs_preview.stdout + rs_preview.stderr)
            self.assertFalse(cursor_rule.exists())
            self.assertNotIn("nacos-skill-in-one:rules:start", agy_rule.read_text(encoding="utf-8"))

            # 4. Apply rules sync: skips codex & claude-code (already referenced / @-included), updates antigravity & cursor
            rs_apply = run_py("manage.py", "rules", "sync", "--repo", str(repo_a), "--local-config", str(local_cfg), "--apply")
            self.assertEqual(rs_apply.returncode, 0, rs_apply.stdout + rs_apply.stderr)
            rs_data = json.loads(rs_apply.stdout)
            self.assertEqual(rs_data["agents"]["codex"]["status"], "up-to-date")
            self.assertEqual(rs_data["agents"]["claude-code"]["status"], "up-to-date")
            self.assertEqual(rs_data["agents"]["antigravity"]["status"], "updated")
            self.assertEqual(rs_data["agents"]["cursor"]["status"], "updated")
            # Preserves existing Antigravity rule content
            agy_text = agy_rule.read_text(encoding="utf-8")
            self.assertIn("Keep writing vivid.", agy_text)
            self.assertIn(rule_src.as_posix(), agy_text)
            self.assertTrue(cursor_rule.is_file())

            # 5. Idempotent second run & validate passes
            rs_again = run_py("manage.py", "rules", "sync", "--repo", str(repo_a), "--local-config", str(local_cfg), "--apply")
            self.assertEqual(json.loads(rs_again.stdout)["agents"]["antigravity"]["status"], "up-to-date")
            rv_after = run_py("manage.py", "rules", "validate", "--repo", str(repo_a), "--local-config", str(local_cfg))
            self.assertEqual(rv_after.returncode, 0, rv_after.stdout + rv_after.stderr)

    def test_rules_drift_detection_alternate_refs_and_diff(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nacos-rules-drift-") as tmp:
            base = Path(tmp)
            _, repo_a = init_bare_and_device_a(base)
            repo_rules = repo_a / "prompts" / "rules"
            repo_rules.mkdir(parents=True)
            expr_repo = repo_rules / "expression-style.md"
            expr_repo.write_text("# Expression\n- Lively line 1.\n- Lively line 2.\n", encoding="utf-8")
            code_repo = repo_rules / "coding-style.md"
            code_repo.write_text("# Coding\n- Repo old.\n", encoding="utf-8")
            sync_repo = repo_rules / "search-unity.md"
            sync_repo.write_text("# Search\n- Same.\n", encoding="utf-8")
            (repo_rules / "p4-workflow.md").write_text("# P4\n- Untracked.\n", encoding="utf-8")

            local_rules = base / "local-rules"
            local_rules.mkdir()
            expr_stale = local_rules / "expression-style.md"
            expr_stale.write_text("# Expression\n- Old copy.\n", encoding="utf-8")
            code_local = local_rules / "coding-style.md"
            code_local.write_text("# Coding\n- Local newer.\n", encoding="utf-8")
            sync_local = local_rules / "search-unity.md"
            sync_local.write_bytes(b"# Search\n- Same.\r\n")
            bbk_local = local_rules / "bbk-personal.md"
            bbk_local.write_text("# BBK\n- Local only.\n", encoding="utf-8")

            codex_skills = base / "codex" / "skills" / "personal"
            agy_skills = base / "gemini" / "config" / "skills"
            codex_skills.mkdir(parents=True)
            agy_skills.mkdir(parents=True)
            codex_agents = base / "codex" / "AGENTS.md"
            codex_agents.write_text(f"Read `{expr_stale.as_posix()}` before writing.\n", encoding="utf-8")
            agy_gemini = base / "gemini" / "config" / "GEMINI.md"
            agy_gemini.write_text("# Gemini\n", encoding="utf-8")

            local_cfg = base / "nacos.local.json"
            local_cfg.write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "agents": {
                            "codex": {
                                "enabled": True,
                                "skillsRoot": str(codex_skills),
                                "detectRoot": str(base / "codex"),
                                "ruleFile": str(codex_agents),
                                "ruleMode": "marker-block",
                            },
                            "antigravity": {
                                "enabled": True,
                                "skillsRoot": str(agy_skills),
                                "detectRoot": str(base / "gemini"),
                                "ruleFile": str(agy_gemini),
                                "ruleMode": "marker-block",
                            },
                        },
                        "sharedRules": [
                            {"id": "expression-style", "title": "Expr", "path": str(expr_repo)},
                            {"id": "coding-style", "title": "Code", "path": str(code_local)},
                            {"id": "search-unity", "title": "Search", "path": str(sync_local)},
                            {"id": "bbk-personal", "title": "BBK", "path": str(bbk_local)},
                        ],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            sync_res = run_py("manage.py", "rules", "sync", "--repo", str(repo_a), "--local-config", str(local_cfg), "--apply")
            self.assertEqual(sync_res.returncode, 0, sync_res.stdout + sync_res.stderr)
            sync_data = json.loads(sync_res.stdout)
            statuses = {item["id"]: item["status"] for item in sync_data["ruleDrift"]}
            self.assertEqual(
                statuses,
                {
                    "expression-style": "same-file",
                    "coding-style": "drifted",
                    "search-unity": "in-sync",
                    "bbk-personal": "local-only",
                },
            )
            self.assertEqual(sync_data["untrackedRepoRules"], [((repo_rules / "p4-workflow.md").resolve()).as_posix()])
            self.assertEqual(sync_data["agents"]["codex"]["alternateRefs"], {"expression-style": [expr_stale.resolve().as_posix()]})
            self.assertTrue(any("coding-style" in w for w in sync_data["warnings"]))
            self.assertTrue(any("expression-style" in w and "同名规则副本" in w for w in sync_data["warnings"]))

            val_soft = run_py("manage.py", "rules", "validate", "--repo", str(repo_a), "--local-config", str(local_cfg))
            self.assertEqual(val_soft.returncode, 0, val_soft.stdout + val_soft.stderr)
            val_soft_data = json.loads(val_soft.stdout)
            self.assertEqual(val_soft_data["status"], "ok")
            self.assertTrue(val_soft_data["warnings"])

            val_strict = run_py("manage.py", "rules", "validate", "--repo", str(repo_a), "--local-config", str(local_cfg), "--strict")
            self.assertEqual(val_strict.returncode, 1)
            val_strict_data = json.loads(val_strict.stdout)
            self.assertEqual(val_strict_data["status"], "failed")
            self.assertTrue(any("coding-style" in i for i in val_strict_data["issues"]))

            diff_res = run_py("manage.py", "rules", "diff", "--repo", str(repo_a), "--local-config", str(local_cfg), "--id", "coding-style")
            self.assertEqual(diff_res.returncode, 0, diff_res.stdout + diff_res.stderr)
            diff_data = json.loads(diff_res.stdout)
            self.assertEqual(diff_data["count"], 1)
            self.assertIn("- Local newer.", diff_data["diffs"][0]["diff"])
            self.assertIn("- Repo old.", diff_data["diffs"][0]["diff"])

            # Ensure rules diff never overwrites the local file
            self.assertIn("Local newer.", code_local.read_text(encoding="utf-8"))

            # update-personal-skills.py surfaces rulesWarnings on read-only drift check
            run_py("manage.py", "agents", "link", "--repo", str(repo_a), "--local-config", str(local_cfg), "--apply", check=True)
            upd = run_py(
                "update-personal-skills.py",
                "--repo",
                str(repo_a),
                "--local-config",
                str(local_cfg),
                "--codex-skills-root",
                str(codex_skills.parent),
            )
            self.assertEqual(upd.returncode, 0, upd.stdout + upd.stderr)
            self.assertIn("rulesWarnings", upd.stdout)
            self.assertIn("coding-style", upd.stdout)

    def test_managed_hooks_sync_validate_remove_preserves_external_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _, repo_a = init_bare_and_device_a(base)

            # Copy minimal memorylog hook manifest + script into test repo
            hook_dir = repo_a / "hooks" / "memorylog"
            hook_dir.mkdir(parents=True, exist_ok=True)
            real_hook_dir = SCRIPTS_DIR.parents[3] / "hooks" / "memorylog"
            for fname in ("hook.json", "memorylog_hook.py", "memorylog_core.py", "schema.json"):
                (hook_dir / fname).write_text((real_hook_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")

            # Prepare pre-existing agent configs with external orca/persona hooks
            codex_hooks = base / "codex" / "hooks.json"
            codex_hooks.parent.mkdir(parents=True, exist_ok=True)
            codex_hooks.write_text(
                json.dumps(
                    {
                        "hooks": {
                            "SessionStart": [{"hooks": [{"type": "command", "command": "orca-codex-hook.cmd"}]}],
                            "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "personad.exe codex-hook"}]}],
                        }
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            agy_hooks = base / "gemini" / "config" / "hooks.json"
            agy_hooks.parent.mkdir(parents=True, exist_ok=True)
            agy_hooks.write_text(
                json.dumps({"orca-status": {"Stop": [{"type": "command", "command": "orca-stop.cmd"}]}}, indent=2),
                encoding="utf-8",
            )
            claude_settings = base / "claude" / "settings.json"
            claude_settings.parent.mkdir(parents=True, exist_ok=True)
            claude_settings.write_text(
                json.dumps(
                    {
                        "theme": "dark",
                        "hooks": {"PostCompact": [{"hooks": [{"type": "command", "command": "orca-claude.exe"}]}]},
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            cursor_hooks = base / "cursor" / "hooks.json"
            cursor_hooks.parent.mkdir(parents=True, exist_ok=True)
            cursor_hooks.write_text(
                json.dumps({"version": 1, "hooks": {"sessionStart": [{"command": "existing-cursor-hook"}]}}, indent=2),
                encoding="utf-8",
            )

            mem_root = base / "E_Memory"
            local_cfg = base / "nacos.local.json"
            local_cfg.write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "agents": {
                            "codex": {
                                "enabled": True,
                                "skillsRoot": str(base / "codex" / "skills" / "personal"),
                                "detectRoot": str(base / "codex"),
                                "hooksFile": str(codex_hooks),
                                "hooksFormat": "codex-hooks",
                            },
                            "antigravity": {
                                "enabled": True,
                                "skillsRoot": str(base / "gemini" / "config" / "skills"),
                                "detectRoot": str(base / "gemini"),
                                "hooksFile": str(agy_hooks),
                                "hooksFormat": "antigravity-hooks",
                            },
                            "claude-code": {
                                "enabled": True,
                                "skillsRoot": str(base / "claude" / "skills"),
                                "detectRoot": str(base / "claude"),
                                "hooksFile": str(claude_settings),
                                "hooksFormat": "claude-settings",
                            },
                            "cursor": {
                                "enabled": True,
                                "skillsRoot": str(base / "cursor" / "skills"),
                                "detectRoot": str(base / "cursor"),
                                "hooksFile": str(cursor_hooks),
                                "hooksFormat": "cursor-hooks",
                            },
                        },
                        "managedHooks": [
                            {
                                "id": "memorylog",
                                "enabled": True,
                                "agents": ["codex", "antigravity", "claude-code", "cursor"],
                                "options": {"memoryRoot": str(mem_root)},
                            }
                        ],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            # 1. hooks list
            ls = run_py("manage.py", "hooks", "list", "--repo", str(repo_a), "--local-config", str(local_cfg))
            self.assertEqual(ls.returncode, 0, ls.stdout + ls.stderr)
            self.assertEqual(json.loads(ls.stdout)["hooks"][0]["id"], "memorylog")

            # 2. preview does not mutate files
            prev = run_py("manage.py", "hooks", "sync", "--repo", str(repo_a), "--local-config", str(local_cfg))
            self.assertEqual(prev.returncode, 0, prev.stdout + prev.stderr)
            self.assertNotIn("nacos-memorylog", json.loads(agy_hooks.read_text(encoding="utf-8")))

            # 3. apply sync updates all 4 agents, creates backups, preserves external hooks
            applied = run_py("manage.py", "hooks", "sync", "--repo", str(repo_a), "--local-config", str(local_cfg), "--apply")
            self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
            applied_data = json.loads(applied.stdout)
            for agent_name in ("codex", "antigravity", "claude-code", "cursor"):
                self.assertEqual(applied_data["agents"][agent_name]["status"], "updated")
                self.assertTrue(Path(applied_data["agents"][agent_name]["backup"]).is_file())

            codex_after = json.loads(codex_hooks.read_text(encoding="utf-8"))
            self.assertEqual(codex_after["hooks"]["SessionStart"][0]["hooks"][0]["command"], "orca-codex-hook.cmd")
            self.assertEqual(codex_after["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"], "personad.exe codex-hook")
            self.assertIn("PreCompact", codex_after["hooks"])
            self.assertIn("PostCompact", codex_after["hooks"])

            agy_after = json.loads(agy_hooks.read_text(encoding="utf-8"))
            self.assertIn("orca-status", agy_after)
            self.assertIn("nacos-memorylog", agy_after)

            claude_after = json.loads(claude_settings.read_text(encoding="utf-8"))
            self.assertEqual(claude_after["theme"], "dark")
            self.assertEqual(claude_after["hooks"]["PostCompact"][0]["hooks"][0]["command"], "orca-claude.exe")

            cursor_after = json.loads(cursor_hooks.read_text(encoding="utf-8"))
            self.assertEqual(cursor_after["version"], 1)
            self.assertEqual(cursor_after["hooks"]["sessionStart"][0]["command"], "existing-cursor-hook")

            # 4. idempotent second sync & validate passes
            again = run_py("manage.py", "hooks", "sync", "--repo", str(repo_a), "--local-config", str(local_cfg), "--apply")
            for agent_name in ("codex", "antigravity", "claude-code", "cursor"):
                self.assertEqual(json.loads(again.stdout)["agents"][agent_name]["status"], "up-to-date")

            val = run_py("manage.py", "hooks", "validate", "--repo", str(repo_a), "--local-config", str(local_cfg))
            self.assertEqual(val.returncode, 0, val.stdout + val.stderr)
            self.assertEqual(json.loads(val.stdout)["status"], "ok")

            # 5. remove only strips managed entries and keeps external hooks intact
            rem = run_py("manage.py", "hooks", "remove", "memorylog", "--repo", str(repo_a), "--local-config", str(local_cfg), "--apply")
            self.assertEqual(rem.returncode, 0, rem.stdout + rem.stderr)
            codex_rem = json.loads(codex_hooks.read_text(encoding="utf-8"))
            self.assertEqual(codex_rem["hooks"]["SessionStart"][0]["hooks"][0]["command"], "orca-codex-hook.cmd")
            self.assertNotIn("PreCompact", codex_rem["hooks"])
            agy_rem = json.loads(agy_hooks.read_text(encoding="utf-8"))
            self.assertIn("orca-status", agy_rem)
            self.assertNotIn("nacos-memorylog", agy_rem)
            claude_rem = json.loads(claude_settings.read_text(encoding="utf-8"))
            self.assertEqual(claude_rem["theme"], "dark")
            self.assertEqual(len(claude_rem["hooks"]["PostCompact"]), 1)

    def test_profile_export_and_apply_portable_only(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nacos-profile-") as tmp:
            base = Path(tmp)
            _, repo_a = init_bare_and_device_a(base)
            # In-repo setup skill & rule
            setup_skill = repo_a / "setup" / "demo-setup"
            setup_skill.mkdir(parents=True)
            (setup_skill / "SKILL.md").write_text("---\nname: demo-setup\ndescription: Demo\n---\n", encoding="utf-8")
            repo_rule = repo_a / "prompts" / "rules" / "expr.md"
            repo_rule.parent.mkdir(parents=True)
            repo_rule.write_text("# Expr\n", encoding="utf-8")
            # External local files (must be skipped by default)
            ext_skill = base / "ext" / "private-skill"
            ext_skill.mkdir(parents=True)
            (ext_skill / "SKILL.md").write_text("---\nname: private-skill\ndescription: Private\n---\n", encoding="utf-8")
            ext_rule = base / "ext" / "bbk-personal.md"
            ext_rule.write_text("# BBK\n", encoding="utf-8")

            local_a = base / "local-a.json"
            local_a.write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "agents": {},
                        "extraSkills": [
                            {"name": "demo-setup", "source": str(setup_skill), "agents": ["codex"]},
                            {"name": "private-skill", "source": str(ext_skill)},
                        ],
                        "sharedRules": [
                            {"id": "expr", "title": "Expr", "path": str(repo_rule), "agents": ["codex"]},
                            {"id": "bbk", "title": "BBK", "path": str(ext_rule)},
                        ],
                        "managedHooks": [
                            {
                                "id": "memorylog",
                                "enabled": True,
                                "agents": ["codex"],
                                "options": {"memoryRoot": "E:/AgentMemory", "maxLines": 280, "summarizer": "auto"},
                            }
                        ],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            # 1. Export portable profile
            profile_path = repo_a / "nacos.profile.json"
            exp = run_py(
                "manage.py", "profile", "export",
                "--repo", str(repo_a),
                "--local-config", str(local_a),
                "--apply",
            )
            self.assertEqual(exp.returncode, 0, exp.stdout + exp.stderr)
            exp_data = json.loads(exp.stdout)
            self.assertTrue(profile_path.is_file())
            profile = json.loads(profile_path.read_text(encoding="utf-8"))
            self.assertEqual(profile["extraSkills"], [{"name": "demo-setup", "source": "setup/demo-setup", "agents": ["codex"]}])
            self.assertEqual(profile["sharedRules"][0]["path"], "prompts/rules/expr.md")
            self.assertEqual(len(profile["sharedRules"]), 1)
            self.assertEqual(profile["managedHooks"][0]["options"], {"maxLines": 280, "summarizer": "auto"})
            self.assertEqual(len(exp_data["skipped"]), 2)
            self.assertEqual(len(exp_data["strippedOptions"]), 1)

            # 2. Apply onto device B with existing local extraSkill & memoryRoot
            local_b = base / "local-b.json"
            codex_skills_b = base / "device-b" / ".codex" / "skills" / "personal"
            codex_skills_b.mkdir(parents=True)
            local_b.write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "agents": {
                            "codex": {
                                "enabled": True,
                                "skillsRoot": str(codex_skills_b),
                                "detectRoot": str(codex_skills_b.parent),
                            }
                        },
                        "extraSkills": [{"name": "local-only-ext", "source": str(ext_skill)}],
                        "sharedRules": [],
                        "managedHooks": [
                            {"id": "memorylog", "enabled": True, "agents": ["codex"], "options": {"memoryRoot": "D:/MyMem"}}
                        ],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            app = run_py(
                "manage.py", "profile", "apply",
                "--repo", str(repo_a),
                "--local-config", str(local_b),
                "--apply",
            )
            self.assertEqual(app.returncode, 0, app.stdout + app.stderr)
            merged = json.loads(local_b.read_text(encoding="utf-8"))
            self.assertEqual([x["name"] for x in merged["extraSkills"]], ["local-only-ext", "demo-setup"])
            self.assertEqual(merged["sharedRules"][0]["path"], "prompts/rules/expr.md")
            self.assertEqual(
                merged["managedHooks"][0]["options"],
                {"memoryRoot": "D:/MyMem", "maxLines": 280, "summarizer": "auto"},
            )


if __name__ == "__main__":
    unittest.main()
