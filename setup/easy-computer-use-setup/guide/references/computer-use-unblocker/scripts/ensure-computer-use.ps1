[CmdletBinding()]
param(
    [string]$ConfigPath,
    [string]$NodeReplPath,
    [string]$BackupDirectory,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$fullyQualifiedPattern = '^(?:[A-Za-z]:[\\/]|[\\/]{2}[^\\/:*?"<>|]+[\\/][^\\/:*?"<>|]+(?:[\\/]|$))'
if (-not [string]::IsNullOrWhiteSpace($NodeReplPath)) {
    if (-not [string]::IsNullOrWhiteSpace($ConfigPath)) { throw 'Specify either ConfigPath or NodeReplPath, not both.' }
    if ($NodeReplPath -notmatch $fullyQualifiedPattern) { throw 'NodeReplPath must be an absolute path.' }
    $nodeRepl = Get-Item -LiteralPath $NodeReplPath -Force -ErrorAction Stop
    if ($nodeRepl.PSIsContainer -or $nodeRepl.Name -ne 'node_repl.exe') { throw 'NodeReplPath must identify node_repl.exe.' }
    $running = @(Get-CimInstance Win32_Process -Filter "Name = 'node_repl.exe'" | Where-Object {
        $_.ExecutablePath -and [string]::Equals($_.ExecutablePath, $nodeRepl.FullName, [StringComparison]::OrdinalIgnoreCase)
    })
    if ($running.Count -eq 0) { throw 'The specified node_repl.exe is not running; no runtime was selected.' }
    $moduleRoot = Join-Path $nodeRepl.Directory.FullName 'node_modules'
    if (-not (Test-Path -LiteralPath $moduleRoot -PathType Container)) { throw "Node modules directory is missing: $moduleRoot" }
    $moduleRoot = (Get-Item -LiteralPath $moduleRoot).FullName
    Write-Output "Running node_repl: $($nodeRepl.FullName)"
    Write-Output "Node modules: $moduleRoot"
    $configText = ''
    $patchedText = ''
}
else {
if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    throw 'Specify -ConfigPath for the .mcp.json verified against the running process. No runtime is selected automatically.'
}
if ($ConfigPath -notmatch $fullyQualifiedPattern) { throw 'ConfigPath must be an absolute path.' }
$configFile = Get-Item -LiteralPath $ConfigPath -Force -ErrorAction Stop
if ($configFile.PSIsContainer -or $configFile.Name -ne '.mcp.json') {
    throw 'ConfigPath must identify an existing .mcp.json file.'
}
$ConfigPath = $configFile.FullName
Write-Output "Runtime config: $ConfigPath"
$configBytes = [IO.File]::ReadAllBytes($ConfigPath)
$hasUtf8Bom = $configBytes.Length -ge 3 -and $configBytes[0] -eq 0xEF -and $configBytes[1] -eq 0xBB -and $configBytes[2] -eq 0xBF
if ($configBytes.Length -ge 2 -and (($configBytes[0] -eq 0xFF -and $configBytes[1] -eq 0xFE) -or
    ($configBytes[0] -eq 0xFE -and $configBytes[1] -eq 0xFF)) -or
    ($configBytes.Length -ge 4 -and $configBytes[0] -eq 0 -and $configBytes[1] -eq 0 -and $configBytes[2] -eq 0xFE -and $configBytes[3] -eq 0xFF)) {
    throw 'Only UTF-8 config files are supported; no changes were made.'
}
$utf8 = New-Object System.Text.UTF8Encoding($hasUtf8Bom, $true)
$offset = if ($hasUtf8Bom) { 3 } else { 0 }
$configText = $utf8.GetString($configBytes, $offset, $configBytes.Length - $offset)
$config = $configText | ConvertFrom-Json
$envConfig = $config.mcpServers.cua_repl.env
$moduleRoot = [string]$envConfig.NODE_REPL_NODE_MODULE_DIRS
if ([string]::IsNullOrWhiteSpace($moduleRoot) -or $moduleRoot -notmatch $fullyQualifiedPattern -or
    -not (Test-Path -LiteralPath $moduleRoot -PathType Container)) {
    throw "CUA node_modules path is missing, relative or invalid: $moduleRoot"
}
$moduleRoot = (Get-Item -LiteralPath $moduleRoot).FullName
Write-Output "Node modules: $moduleRoot"

$patchedText = $configText
$surfaceProperty = $envConfig.PSObject.Properties['CUA_REPL_ENABLED_SURFACES']
if ($null -ne $surfaceProperty) {
    if ($surfaceProperty.Value -isnot [string]) {
        throw 'CUA_REPL_ENABLED_SURFACES must be a comma-separated string.'
    }
    $surfaces = @($surfaceProperty.Value.Split(',') | ForEach-Object { $_.Trim() })
    if ($surfaces -notcontains 'computer') {
        $surfaceMatches = [regex]::Matches($configText, '"CUA_REPL_ENABLED_SURFACES"\s*:\s*"(?:[^"\\]|\\.)*"')
        if ($surfaceMatches.Count -ne 1) {
            throw 'Cannot safely locate the unique surface field; no changes were made.'
        }
        $newSurface = if ([string]::IsNullOrWhiteSpace($surfaceProperty.Value)) { 'computer' } else { $surfaceProperty.Value + ',computer' }
        $match = $surfaceMatches[0]
        $replacement = [regex]::Match($match.Value, '^"CUA_REPL_ENABLED_SURFACES"\s*:\s*').Value + (ConvertTo-Json -InputObject $newSurface -Compress)
        $patchedText = $configText.Substring(0, $match.Index) + $replacement + $configText.Substring($match.Index + $match.Length)
    }
}
else {
    $moduleMatches = [regex]::Matches($configText, '"NODE_REPL_NODE_MODULE_DIRS"\s*:')
    if ($moduleMatches.Count -ne 1) {
        throw 'Cannot safely locate the unique module field for adding the surface; no changes were made.'
    }
    $patchedText = $configText.Insert($moduleMatches[0].Index, '"CUA_REPL_ENABLED_SURFACES": "computer", ')
}
$null = $patchedText | ConvertFrom-Json
}

function Test-ExistingPath {
    param([string]$Path)
    return $null -ne (Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue)
}

function Test-AliasTarget {
    param([string]$Path, [System.IO.FileSystemInfo]$Source)
    $existing = Get-Item -LiteralPath $Path -Force
    if ($Source.PSIsContainer) {
        if ($existing.LinkType -notin @('Junction', 'SymbolicLink')) { return $false }
        $target = [string]@($existing.Target)[0]
        if (-not [IO.Path]::IsPathRooted($target)) { $target = Join-Path $existing.Parent.FullName $target }
        return [IO.Path]::GetFullPath($target).TrimEnd('\') -eq $Source.FullName.TrimEnd('\')
    }
    if ($existing.PSIsContainer -or $existing.LinkType -ne 'HardLink') { return $false }
    $sourceId = & "$env:WINDIR\System32\fsutil.exe" file queryfileid $Source.FullName 2>$null
    if ($LASTEXITCODE -ne 0) { return $false }
    $aliasId = & "$env:WINDIR\System32\fsutil.exe" file queryfileid $Path 2>$null
    if ($LASTEXITCODE -ne 0) { return $false }
    $sourceMatch = [regex]::Match(($sourceId -join ''), '0x[0-9a-fA-F]+')
    $aliasMatch = [regex]::Match(($aliasId -join ''), '0x[0-9a-fA-F]+')
    return $sourceMatch.Success -and $aliasMatch.Success -and $sourceMatch.Value -eq $aliasMatch.Value
}

$planned = [System.Collections.Generic.List[object]]::new()
$conflicts = [System.Collections.Generic.List[string]]::new()
function Plan-Alias {
    param([string]$Path, [System.IO.FileSystemInfo]$Source)
    if (Test-ExistingPath $Path) {
        if (-not (Test-AliasTarget $Path $Source)) { $conflicts.Add("Existing path has a different or unverified target: $Path") }
        return
    }
    $planned.Add([pscustomobject]@{ Path = $Path; Source = $Source })
}

$sources = @(Get-ChildItem -LiteralPath $moduleRoot -Force | Where-Object { $_.Name -match '%[0-9A-Fa-f]{2}' })
$encodedRoots = @('%40oai\cua', '%40oai\sky', '%40statsig')
foreach ($relativeRoot in $encodedRoots) {
    $encodedRoot = Join-Path $moduleRoot $relativeRoot
    if (Test-Path -LiteralPath $encodedRoot -PathType Container) {
        $sources += @(Get-ChildItem -LiteralPath $encodedRoot -Recurse -Force -ErrorAction Stop |
            Where-Object { $_.Name -match '%[0-9A-Fa-f]{2}' })
    }
}
foreach ($source in $sources) {
    $decodedName = [Uri]::UnescapeDataString($source.Name)
    if ($decodedName -eq $source.Name) { continue }
    if ($decodedName -in @('.', '..') -or $decodedName.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0) {
        $conflicts.Add("Decoded name is not a single safe filename: $($source.FullName)")
        continue
    }
    $parentPath = if ($source.PSIsContainer) { $source.Parent.FullName } else { $source.Directory.FullName }
    Plan-Alias (Join-Path $parentPath $decodedName) $source
}
$cuaRoot = Join-Path $moduleRoot '%40oai\cua'
$cuaDistNodeModules = Join-Path $cuaRoot 'dist\node_modules'
if (Test-Path -LiteralPath $cuaDistNodeModules -PathType Container) {
    Plan-Alias (Join-Path $cuaRoot 'node_modules') (Get-Item -LiteralPath $cuaDistNodeModules)
}
Write-Output "Aliases added or planned: $($planned.Count)"
foreach ($alias in $planned) { Write-Output "  $($alias.Path) -> $($alias.Source.FullName)" }
if ($conflicts.Count -gt 0) {
    throw ($conflicts -join [Environment]::NewLine)
}

if ($patchedText -ne $configText) {
    if ([string]::IsNullOrWhiteSpace($BackupDirectory)) {
        $BackupDirectory = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.codex\backups\computer-use'
    }
    if ($BackupDirectory -notmatch $fullyQualifiedPattern) { throw 'BackupDirectory must be an absolute path.' }
    $backupRoot = [IO.Path]::GetFullPath($BackupDirectory).TrimEnd('\')
    $backupAncestor = $backupRoot
    while (-not [string]::IsNullOrWhiteSpace($backupAncestor)) {
        $ancestorItem = Get-Item -LiteralPath $backupAncestor -Force -ErrorAction SilentlyContinue
        if ($null -ne $ancestorItem -and ($ancestorItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'BackupDirectory and its ancestors must not contain links or reparse points; select a regular directory.'
        }
        $parent = [IO.Directory]::GetParent($backupAncestor)
        $backupAncestor = if ($null -ne $parent) { $parent.FullName } else { $null }
    }
    $runtimeRoot = $configFile.Directory.FullName.TrimEnd('\')
    if ($backupRoot -match '(?i)[\\/]plugins[\\/]cache([\\/]|$)' -or
        $backupRoot -eq $runtimeRoot -or $backupRoot.StartsWith($runtimeRoot + '\', [StringComparison]::OrdinalIgnoreCase) -or
        $backupRoot -eq $moduleRoot -or $backupRoot.StartsWith($moduleRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'BackupDirectory must be outside the plugin cache, runtime directory and node_modules.'
    }
    if ($DryRun) {
        Write-Output "DRYRUN append computer surface: $ConfigPath"
        Write-Output "DRYRUN backup directory: $backupRoot"
    }
    else {
        if ([IO.File]::ReadAllText($ConfigPath) -cne $configText) { throw 'Config changed during preflight; retry after checking the target.' }
        $null = New-Item -ItemType Directory -Path $backupRoot -Force
        $backupPath = Join-Path $backupRoot ('.mcp.json.' + [Guid]::NewGuid().ToString('N') + '.bak')
        Copy-Item -LiteralPath $ConfigPath -Destination $backupPath -ErrorAction Stop
        Write-Output "Config backup: $backupPath"
        [IO.File]::WriteAllText($ConfigPath, $patchedText, $utf8)
        Write-Output "Updated computer surface: $ConfigPath"
    }
}
foreach ($alias in $planned) {
    if (-not $DryRun) {
        $linkType = if ($alias.Source.PSIsContainer) { 'Junction' } else { 'HardLink' }
        $null = New-Item -ItemType $linkType -Path $alias.Path -Target $alias.Source.FullName -ErrorAction Stop
    }
}
Write-Output 'Computer Use runtime ensure completed. Live channel acceptance is still required after an actual repair.'
