[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidatePattern('^[a-z0-9]+(?:-[a-z0-9]+)*$')]
    [string]$Name,

    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$CodexSkillsRoot,
    [string[]]$DiscoveryRoot,
    [switch]$AllowLocalOnly,
    [switch]$Apply,
    [string]$ConfigPath
)

$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'skill-config.ps1')
$config = Get-SkillConfig -RepoRoot $RepoRoot -ConfigPath $ConfigPath
if (-not $PSBoundParameters.ContainsKey('CodexSkillsRoot')) {
    $CodexSkillsRoot = Resolve-SkillPath -PathValue $config.paths.codexSkillsRoot -RepoRoot $RepoRoot
}
if (-not $PSBoundParameters.ContainsKey('DiscoveryRoot')) {
    $DiscoveryRoot = @(
        (Join-Path $env:USERPROFILE '.agents\skills'),
        (Join-Path $env:USERPROFILE '.claude\skills'),
        (Join-Path $env:USERPROFILE '.cursor\skills')
    )
}

$sourceRoot = Resolve-SkillPath -PathValue $config.paths.sourceRoot -RepoRoot $RepoRoot
$destinationRoot = Join-Path $CodexSkillsRoot 'personal'
$backupRoot = Resolve-SkillPath -PathValue $config.paths.backupRoot -RepoRoot $RepoRoot
$manifestPath = Join-Path $RepoRoot 'skill-links.json'

$sourcePath = Join-Path $sourceRoot $Name
$codexEntryPath = Join-Path $destinationRoot $Name

function Get-FullPath([string]$Path) {
    return [IO.Path]::GetFullPath($Path).TrimEnd('\')
}

function Get-Entry([string]$Path) {
    return Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
}

function Test-ReparsePoint($Item) {
    return [bool]($Item.Attributes -band [IO.FileAttributes]::ReparsePoint)
}

function Get-LinkTarget([string]$Path, $Item) {
    $target = $null
    try {
        $target = $Item.Target
    } catch {
        $target = $null
    }
    if (-not $target) {
        try {
            $target = (Get-Item -LiteralPath $Path -Force -ErrorAction Stop).Target
        } catch {
            $target = $null
        }
    }
    if (-not $target) {
        return $null
    }
    $first = @($target)[0]
    if ([string]::IsNullOrWhiteSpace([string]$first)) {
        return $null
    }
    try {
        return Get-FullPath ([string]$first)
    } catch {
        return $null
    }
}

$expectedSource = Get-FullPath $sourcePath
$expectedLocal = Get-FullPath $codexEntryPath

$sourceItem = Get-Entry $sourcePath
$codexItem = Get-Entry $codexEntryPath
$codexIsLink = ($null -ne $codexItem) -and (Test-ReparsePoint $codexItem)
$codexTarget = if ($codexIsLink) { Get-LinkTarget $codexEntryPath $codexItem } else { $null }

$mode = $null
if ($sourceItem) {
    if (Test-ReparsePoint $sourceItem) {
        throw "仓库信源不能是链接，停止: $sourcePath"
    }
    if (-not $sourceItem.PSIsContainer) {
        throw "仓库路径不是目录，停止: $sourcePath"
    }
    $mode = 'managed'
} elseif ($codexIsLink -and $codexTarget -eq $expectedSource) {
    $mode = 'stale'
} elseif ($codexItem) {
    if (-not $AllowLocalOnly) {
        throw "未找到纳管 Skill: $sourcePath。若确认删除本机未纳管 Skill，请加 -AllowLocalOnly。"
    }
    if (Test-ReparsePoint $codexItem) {
        throw "本机入口指向其他源，拒绝删除: $codexEntryPath -> $codexTarget"
    }
    if (-not $codexItem.PSIsContainer) {
        throw "本机入口不是目录，停止: $codexEntryPath"
    }
    $mode = 'local'
} else {
    throw "未找到 Skill: 仓库 $sourcePath 和本机入口 $codexEntryPath 均不存在。"
}

$rootPath = if ($mode -eq 'local') { $codexEntryPath } else { $sourcePath }
$expectedLinkTarget = if ($mode -eq 'local') { $expectedLocal } else { $expectedSource }

if ($mode -ne 'stale') {
    $rootParent = Get-FullPath (Split-Path -Parent $rootPath)
    $allowedParents = @((Get-FullPath $sourceRoot), (Get-FullPath $destinationRoot))
    if ($allowedParents -notcontains $rootParent) {
        throw "拒绝删除不在 Skill 根目录下的路径: $rootPath"
    }
}

$timestamp = Get-Date -Format 'yyyyMMddHHmmss'
$backupPath = Join-Path $backupRoot ("$Name-" + $timestamp)
$suffix = 1
while (Test-Path -LiteralPath $backupPath) {
    $backupPath = Join-Path $backupRoot ("$Name-" + $timestamp + '-' + $suffix)
    $suffix++
}

$linkCandidates = [System.Collections.Generic.List[string]]::new()
$seenLinks = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)

function Add-LinkCandidate([string]$Path) {
    $full = Get-FullPath $Path
    if (-not $seenLinks.Add($full)) {
        return
    }
    $item = Get-Entry $Path
    if (-not $item) {
        return
    }
    if (-not (Test-ReparsePoint $item)) {
        Write-Warning "保留普通目录（不是链接）: $Path"
        return
    }
    $target = Get-LinkTarget $Path $item
    if ($target -and $target -eq $expectedLinkTarget) {
        $linkCandidates.Add($Path)
    } else {
        Write-Warning "保留目标不匹配的链接: $Path -> $target"
    }
}

if ($mode -ne 'local') {
    Add-LinkCandidate $codexEntryPath
}
foreach ($discovery in @($DiscoveryRoot)) {
    if (-not [string]::IsNullOrWhiteSpace($discovery)) {
        Add-LinkCandidate (Join-Path $discovery $Name)
    }
}

$manifest = $null
$localOnly = @()
if (Test-Path -LiteralPath $manifestPath) {
    $manifest = Get-Content -Raw -LiteralPath $manifestPath | ConvertFrom-Json
    if ($manifest.PSObject.Properties.Name -contains 'localOnlySkills') {
        $localOnly = @($manifest.localOnlySkills)
    }
}
$removeFromManifest = $localOnly -contains $Name

Write-Output "Skill: $Name"
Write-Output "Mode: $mode"
if ($mode -ne 'stale') {
    Write-Output "Backup: $backupPath"
    Write-Output "Delete: $rootPath"
}
foreach ($link in $linkCandidates) {
    Write-Output "Unlink: $link"
}
if ($removeFromManifest) {
    Write-Output "Manifest: remove '$Name' from localOnlySkills"
}
if ($linkCandidates.Count -eq 0 -and $mode -eq 'stale') {
    Write-Output 'No stale discovery link found; nothing to remove.'
}

if (-not $Apply) {
    Write-Output 'Preview only. Rerun with -Apply to execute.'
    return
}

if ($mode -ne 'stale') {
    New-Item -ItemType Directory -Force -Path $backupRoot | Out-Null
    Copy-Item -LiteralPath $rootPath -Destination $backupPath -Recurse -Force

    $sourceFiles = @(Get-ChildItem -LiteralPath $rootPath -Recurse -File -Force)
    $backupFiles = @(Get-ChildItem -LiteralPath $backupPath -Recurse -File -Force)
    if ($sourceFiles.Count -ne $backupFiles.Count) {
        throw "备份文件数不一致，停止: source=$($sourceFiles.Count), backup=$($backupFiles.Count)"
    }
    if (-not (Test-Path -LiteralPath (Join-Path $backupPath 'SKILL.md'))) {
        throw "备份缺少 SKILL.md，停止: $backupPath"
    }
    Write-Output "Backup verified: $($backupFiles.Count) file(s)"
}

foreach ($link in $linkCandidates) {
    $item = Get-Entry $link
    if (-not $item) {
        continue
    }
    if (-not (Test-ReparsePoint $item)) {
        throw "链接在预览后发生变化，停止: $link"
    }
    $target = Get-LinkTarget $link $item
    if ($target -ne $expectedLinkTarget) {
        throw "链接目标在预览后发生变化，停止: $link -> $target"
    }
    if ($item.PSIsContainer) {
        [IO.Directory]::Delete($link, $false)
    } else {
        [IO.File]::Delete($link)
    }
    Write-Output "Removed link: $link"
}

if ($mode -ne 'stale') {
    Remove-Item -LiteralPath $rootPath -Recurse -Force
    Write-Output "Deleted: $rootPath"
}

if ($removeFromManifest -and $null -ne $manifest) {
    $manifest.localOnlySkills = @($localOnly | Where-Object { $_ -ne $Name })
    $manifest | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $manifestPath -Encoding utf8NoBOM
    Write-Output "Manifest updated: $manifestPath"
}

Write-Output 'Done.'
