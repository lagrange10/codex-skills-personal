param(
    [Parameter(Mandatory = $true)]
    [string]$WorkspaceRoot,
    [Parameter(Mandatory = $true)]
    [string]$P4Port,
    [Parameter(Mandatory = $true)]
    [string]$P4User,
    [Parameter(Mandatory = $true)]
    [string]$P4Client,
    [int]$Port = 47621
)

$ErrorActionPreference = 'Stop'
$healthUrl = "http://127.0.0.1:$Port/health"
try {
    if ((Invoke-WebRequest -UseBasicParsing $healthUrl -TimeoutSec 1).Content -eq 'ok') {
        [PSCustomObject]@{ Port = $Port; Started = $false } | ConvertTo-Json -Compress
        exit 0
    }
}
catch {
}

$listenerPath = Join-Path $PSScriptRoot 'p4-have-diff-listener.ps1'
$arguments = "-NoProfile -File `"$listenerPath`" -WorkspaceRoot `"$WorkspaceRoot`" -P4Port `"$P4Port`" -P4User `"$P4User`" -P4Client `"$P4Client`" -Port $Port"
$powershellExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
Start-Process -FilePath $powershellExe -ArgumentList $arguments -WindowStyle Hidden

for ($attempt = 0; $attempt -lt 20; $attempt++) {
    Start-Sleep -Milliseconds 100
    try {
        if ((Invoke-WebRequest -UseBasicParsing $healthUrl -TimeoutSec 1).Content -eq 'ok') {
            [PSCustomObject]@{ Port = $Port; Started = $true } | ConvertTo-Json -Compress
            exit 0
        }
    }
    catch {
    }
}

throw 'P4 diff listener did not start.'
