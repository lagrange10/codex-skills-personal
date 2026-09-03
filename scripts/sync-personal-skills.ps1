[CmdletBinding()]
param(
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$CodexSkillsRoot = (Join-Path $env:USERPROFILE '.codex\skills'),
    [switch]$UseJunction
)

$sourceRoot = Join-Path $RepoRoot 'skills\personal'
$destinationRoot = Join-Path $CodexSkillsRoot 'personal'

if (-not (Test-Path -LiteralPath $sourceRoot)) {
    throw "Personal skill source was not found: $sourceRoot"
}

New-Item -ItemType Directory -Force -Path $destinationRoot | Out-Null

Get-ChildItem -LiteralPath $sourceRoot -Directory | ForEach-Object {
    $sourcePath = $_.FullName
    $destinationPath = Join-Path $destinationRoot $_.Name

    if ($UseJunction) {
        if (Test-Path -LiteralPath $destinationPath) {
            $existing = Get-Item -LiteralPath $destinationPath -Force
            if ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                Remove-Item -LiteralPath $destinationPath -Force
            }
            else {
                $backupPath = "$destinationPath.local-backup"
                if (Test-Path -LiteralPath $backupPath) {
                    throw "Backup path already exists: $backupPath"
                }
                Move-Item -LiteralPath $destinationPath -Destination $backupPath
            }
        }
        New-Item -ItemType Junction -Path $destinationPath -Target $sourcePath | Out-Null
        Write-Output "Linked $destinationPath -> $sourcePath"
    }
    else {
        Copy-Item -LiteralPath $sourcePath -Destination $destinationPath -Recurse -Force
        Write-Output "Copied $sourcePath -> $destinationPath"
    }
}

