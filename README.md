# Personal Codex Skills

This private repository is the single source of truth for personal, cross-project Codex skills.

## Scope

- `skills/personal/` contains generic skills only.
- Company-specific adapters stay in the company workspace and reference the synced personal skill by path.
- Do not copy company code, credentials, tokens, or internal documents into this repository.

## Local layout

Clone this repository to `E:\Codex\skills-governance` on each computer. The sync script maps the repository skill into `%USERPROFILE%\.codex\skills`.

```powershell
.\scripts\sync-personal-skills.ps1
```

The junction keeps the repository file as the only editable source. Edit the file in the clone, commit, and push. On another computer, pull and run the sync script again.

To update an existing clone in one step:

```powershell
.\scripts\update-personal-skills.ps1
```

## Current skills

- `unity-code-flow-core`: generic Unity/C# investigation and evidence workflow.
- `personal-computer-control-guide`: generic Windows application, browser, and emulator control workflow.
- `nacos`: GitHub-mediated Registry-style synchronization workflow for personal Codex skills.

The repository-level `skill-links.json` is the link contract. Skills under `skills/personal/` are linked into the local Codex discovery directory by default; `scripts/validate-skill-links.ps1 -Strict` checks that each managed skill is a Junction to this repository and reports unregistered local skills or legacy paths.
