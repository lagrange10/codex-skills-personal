[CmdletBinding()]
param(
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$profileRoot = [Environment]::GetFolderPath("UserProfile")
$codexRoot = Join-Path $profileRoot ".codex"
$pluginRoot = Join-Path $codexRoot "plugins\cache\openai-bundled\unified-computer-use"

function Get-ExistingItem {
    param([string]$Path)

    try {
        Get-Item -LiteralPath $Path -Force -ErrorAction Stop | Out-Null
        return $true
    }
    catch {
        return $false
    }
}

function Add-CompatibilityAlias {
    param(
        [System.IO.FileSystemInfo]$Source,
        [System.Collections.Generic.List[string]]$Added,
        [System.Collections.Generic.List[string]]$Conflicts
    )

    $decodedName = [Uri]::UnescapeDataString($Source.Name)
    if ($decodedName -eq $Source.Name) {
        return
    }

    $parentPath = if ($Source.PSIsContainer) { $Source.Parent.FullName } else { $Source.Directory.FullName }
    if ([string]::IsNullOrWhiteSpace($parentPath)) {
        $Conflicts.Add("Cannot resolve parent path: $($Source.FullName)")
        return
    }
    $aliasPath = Join-Path $parentPath $decodedName
    if (Get-ExistingItem $aliasPath) {
        return
    }

    if ($DryRun) {
        $Added.Add("DRYRUN $aliasPath -> $($Source.FullName)")
        return
    }

    try {
        if ($Source.PSIsContainer) {
            New-Item -ItemType Junction -Path $aliasPath -Target $Source.FullName | Out-Null
        }
        else {
            New-Item -ItemType HardLink -Path $aliasPath -Target $Source.FullName | Out-Null
        }
        $Added.Add("$aliasPath -> $($Source.FullName)")
    }
    catch {
        $Conflicts.Add("$aliasPath : $($_.Exception.Message)")
    }
}

if (-not (Test-Path -LiteralPath $pluginRoot)) {
    throw "Unified Computer Use plugin cache was not found: $pluginRoot"
}

$configFile = Get-ChildItem -LiteralPath $pluginRoot -Directory -Force |
    ForEach-Object { Get-Item -LiteralPath (Join-Path $_.FullName ".mcp.json") -Force -ErrorAction SilentlyContinue } |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1

if ($null -eq $configFile) {
    throw "No unified-computer-use .mcp.json was found under: $pluginRoot"
}

$configPath = $configFile.FullName
$configText = [IO.File]::ReadAllText($configPath)
$surfacePattern = '("CUA_REPL_ENABLED_SURFACES"\s*:\s*")[^"]*(")'
$patchedText = [regex]::Replace($configText, $surfacePattern, '$1browser,computer$2', 1)

if ($patchedText -ne $configText) {
    if ($DryRun) {
        Write-Output "DRYRUN update computer surface: $configPath"
    }
    else {
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        [IO.File]::WriteAllText($configPath, $patchedText, $utf8)
        Write-Output "Updated computer surface: $configPath"
    }
}

$config = $patchedText | ConvertFrom-Json
$moduleRoot = [string]$config.mcpServers.cua_repl.env.NODE_REPL_NODE_MODULE_DIRS
if ([string]::IsNullOrWhiteSpace($moduleRoot) -or -not (Test-Path -LiteralPath $moduleRoot)) {
    throw "CUA node_modules path is missing or invalid: $moduleRoot"
}

$added = [System.Collections.Generic.List[string]]::new()
$conflicts = [System.Collections.Generic.List[string]]::new()

Get-ChildItem -LiteralPath $moduleRoot -Force -ErrorAction Stop |
    Where-Object { $_.Name -match '%[0-9A-Fa-f]{2}' } |
    ForEach-Object { Add-CompatibilityAlias $_ $added $conflicts }

$encodedRoots = @(
    (Join-Path $moduleRoot "%40oai\cua"),
    (Join-Path $moduleRoot "%40oai\sky"),
    (Join-Path $moduleRoot "%40statsig")
)

foreach ($encodedRoot in $encodedRoots) {
    if (-not (Test-Path -LiteralPath $encodedRoot)) {
        continue
    }

    Get-ChildItem -LiteralPath $encodedRoot -Recurse -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '%[0-9A-Fa-f]{2}' } |
        ForEach-Object { Add-CompatibilityAlias $_ $added $conflicts }
}

$cuaRoot = Join-Path $moduleRoot "%40oai\cua"
$cuaDistNodeModules = Join-Path $cuaRoot "dist\node_modules"
$cuaNodeModules = Join-Path $cuaRoot "node_modules"
if ((Test-Path -LiteralPath $cuaDistNodeModules) -and -not (Get-ExistingItem $cuaNodeModules)) {
    if ($DryRun) {
        $added.Add("DRYRUN $cuaNodeModules -> $cuaDistNodeModules")
    }
    else {
        try {
            New-Item -ItemType Junction -Path $cuaNodeModules -Target $cuaDistNodeModules | Out-Null
            $added.Add("$cuaNodeModules -> $cuaDistNodeModules")
        }
        catch {
            $conflicts.Add("$cuaNodeModules : $($_.Exception.Message)")
        }
    }
}

Write-Output "Runtime config: $configPath"
Write-Output "Node modules: $moduleRoot"
Write-Output "Aliases added or planned: $($added.Count)"
foreach ($item in $added) {
    Write-Output "  $item"
}

if ($conflicts.Count -gt 0) {
    Write-Warning "Compatibility aliases with conflicts: $($conflicts.Count)"
    foreach ($item in $conflicts) {
        Write-Warning "  $item"
    }
    exit 2
}

Write-Output "Computer Use runtime ensure completed."
