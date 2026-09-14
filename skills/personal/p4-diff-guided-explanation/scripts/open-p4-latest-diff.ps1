param(
    [Parameter(Mandatory = $true)]
    [string]$LocalPath,
    [Parameter(Mandatory = $true)]
    [string]$P4Port,
    [Parameter(Mandatory = $true)]
    [string]$P4User,
    [Parameter(Mandatory = $true)]
    [string]$P4Client
    ,[int]$Line = 1,
    [switch]$NoOpen
)

$ErrorActionPreference = 'Stop'
$p4Exe = (Get-Command p4 -ErrorAction Stop).Source
$resolvedLocalPath = [IO.Path]::GetFullPath($LocalPath)
if (-not [IO.File]::Exists($resolvedLocalPath)) {
    throw 'The local file does not exist.'
}

$fstat = & $p4Exe '-p' $P4Port '-u' $P4User '-c' $P4Client '-ztag' 'fstat' '-T' 'depotFile,headRev' $resolvedLocalPath
if ($LASTEXITCODE -ne 0) {
    throw 'Unable to query the P4 latest revision.'
}

$depotPath = ($fstat | Where-Object { $_ -match '^\.\.\. depotFile ' } | Select-Object -First 1) -replace '^\.\.\. depotFile ', ''
$headRev = ($fstat | Where-Object { $_ -match '^\.\.\. headRev ' } | Select-Object -First 1) -replace '^\.\.\. headRev ', ''
if ([string]::IsNullOrWhiteSpace($depotPath) -or [string]::IsNullOrWhiteSpace($headRev)) {
    throw 'The target file has no P4 latest revision.'
}

$hashBytes = [Text.Encoding]::UTF8.GetBytes("$depotPath#$headRev")
$hash = (([Security.Cryptography.SHA256]::Create().ComputeHash($hashBytes) | ForEach-Object { $_.ToString('x2') }) -join '')
$baseDirectory = Join-Path (Join-Path $env:TEMP "p4-latest-diff-$P4Client") $hash
New-Item -ItemType Directory -Path $baseDirectory -Force | Out-Null
$extension = [IO.Path]::GetExtension($resolvedLocalPath)
$baseName = [IO.Path]::GetFileNameWithoutExtension($resolvedLocalPath)
$basePath = Join-Path $baseDirectory "${baseName}#${headRev}${extension}"

& $p4Exe '-p' $P4Port '-u' $P4User '-c' $P4Client 'print' '-q' '-o' $basePath "$depotPath#$headRev"
if ($LASTEXITCODE -ne 0) {
    throw 'Unable to print the P4 latest revision.'
}

$ackPath = Join-Path $baseDirectory "open-$([Guid]::NewGuid().ToString('N')).json"
Add-Type -AssemblyName System.Web
$query = [System.Web.HttpUtility]::ParseQueryString([string]::Empty)
$query['base'] = $basePath
$query['local'] = $resolvedLocalPath
$query['revision'] = $headRev
$query['line'] = [Math]::Max(1, $Line).ToString()
$query['workspace'] = [IO.Path]::GetDirectoryName($resolvedLocalPath)
$query['ack'] = $ackPath
$uri = "vscode://tao-chen-local.p4-have-diff/diff?$($query.ToString())"
$httpDiffUrl = "http://127.0.0.1:47621/diff?local=$([uri]::EscapeDataString($resolvedLocalPath))&line=$([Math]::Max(1, $Line))"
if ($NoOpen) {
    [PSCustomObject]@{
        DepotPath = $depotPath
        HeadRevision = $headRev
        BasePath = $basePath
        LocalPath = $resolvedLocalPath
        Line = [Math]::Max(1, $Line)
        DiffUri = $uri
        HttpDiffUrl = $httpDiffUrl
        Confirmed = $false
    } | ConvertTo-Json -Compress
    exit 0
}

Start-Process -FilePath $uri

$deadline = [DateTime]::UtcNow.AddSeconds(10)
while (-not [IO.File]::Exists($ackPath) -and [DateTime]::UtcNow -lt $deadline) {
    Start-Sleep -Milliseconds 100
}

if (-not [IO.File]::Exists($ackPath)) {
    throw 'VS Code did not confirm that the diff was opened.'
}

$ack = Get-Content -Raw $ackPath | ConvertFrom-Json
if ($ack.BasePath -ne $basePath -or $ack.LocalPath -ne $resolvedLocalPath -or [int]$ack.Line -ne [Math]::Max(1, $Line) -or $ack.SelectedLocalPath -ne $resolvedLocalPath -or [int]$ack.SelectedLine -ne [Math]::Max(1, $Line)) {
    throw 'VS Code confirmed a different diff target.'
}

[PSCustomObject]@{
    DepotPath = $depotPath
    HeadRevision = $headRev
    BasePath = $basePath
    LocalPath = $resolvedLocalPath
    Line = [Math]::Max(1, $Line)
    DiffUri = $uri
    HttpDiffUrl = $httpDiffUrl
    Confirmed = $true
} | ConvertTo-Json -Compress
