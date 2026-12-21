param(
    [string]$RuntimeDirectory = 'E:\Codex\tools\test-skill-runtime',
    [string]$CacheDirectory = 'E:\Codex\cache\npm'
)

$ErrorActionPreference = 'Stop'
$npmCommand = Get-Command npm.cmd -ErrorAction Stop
New-Item -ItemType Directory -Path $RuntimeDirectory, $CacheDirectory -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'package.json') -Destination (Join-Path $RuntimeDirectory 'package.json')
$lockPath = Join-Path $PSScriptRoot 'package-lock.json'
if (Test-Path -LiteralPath $lockPath) {
    Copy-Item -LiteralPath $lockPath -Destination (Join-Path $RuntimeDirectory 'package-lock.json')
}
& $npmCommand.Source install --prefix $RuntimeDirectory --cache $CacheDirectory --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { throw 'Runtime installation failed.' }
Write-Output "Runtime ready: $RuntimeDirectory"
