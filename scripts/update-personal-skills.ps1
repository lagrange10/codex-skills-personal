[CmdletBinding()]
param(
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$CodexSkillsRoot = (Join-Path $env:USERPROFILE '.codex\skills'),
    [switch]$Copy
)

if ($Copy) { throw 'Copy mode is not supported; use directory links.' }
. (Join-Path $PSScriptRoot 'skill-config.ps1')
$config = Get-SkillConfig -RepoRoot $RepoRoot
if (-not $PSBoundParameters.ContainsKey('CodexSkillsRoot')) {
    $CodexSkillsRoot = Resolve-SkillPath -PathValue $config.paths.codexSkillsRoot -RepoRoot $RepoRoot
}
$sourceRoot = Resolve-SkillPath -PathValue $config.paths.sourceRoot -RepoRoot $RepoRoot
& python -X utf8 (Join-Path $sourceRoot 'nacos-skill-in-one\scripts\update-personal-skills.py') --repo $RepoRoot --codex-skills-root $CodexSkillsRoot
exit $LASTEXITCODE
