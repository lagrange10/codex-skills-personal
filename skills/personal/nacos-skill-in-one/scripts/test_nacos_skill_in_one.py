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
    def test_scripts_compile_cleanly(self) -> None:
        for name in ("manage.py", "migrate-agent-skills.py", "safe-sync.py", "update-personal-skills.py"):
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


if __name__ == "__main__":
    unittest.main()
