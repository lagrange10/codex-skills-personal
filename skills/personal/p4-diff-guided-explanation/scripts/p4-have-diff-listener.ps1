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
$workspacePath = [IO.Path]::GetFullPath($WorkspaceRoot)
$p4Exe = (Get-Command p4 -ErrorAction Stop).Source

$tempRoot = Join-Path $env:TEMP "p4-have-diff-$P4Client"
$prefix = "http://127.0.0.1:$Port/"

function Write-Response([System.Net.HttpListenerResponse]$Response, [int]$StatusCode, [string]$Message, [string]$ContentType = 'text/plain; charset=utf-8') {
    $bytes = [Text.Encoding]::UTF8.GetBytes($Message)
    $Response.StatusCode = $StatusCode
    $Response.ContentType = $ContentType
    $Response.ContentLength64 = $bytes.Length
    $Response.OutputStream.Write($bytes, 0, $bytes.Length)
    $Response.Close()
}

function Is-Inside([string]$Candidate, [string]$Root) {
    $prefixPath = $Root.TrimEnd('\') + '\'
    return $Candidate.StartsWith($prefixPath, [StringComparison]::OrdinalIgnoreCase)
}

function Get-P4BasePath([string]$LocalPath) {
    $fstat = & $p4Exe '-p' $P4Port '-u' $P4User '-c' $P4Client '-ztag' 'fstat' '-T' 'depotFile,headRev' $LocalPath
    if ($LASTEXITCODE -ne 0) {
        throw 'Unable to get P4 file status.'
    }

    $depotPath = ($fstat | Where-Object { $_ -match '^\.\.\. depotFile ' } | Select-Object -First 1) -replace '^\.\.\. depotFile ', ''
    $headRev = ($fstat | Where-Object { $_ -match '^\.\.\. headRev ' } | Select-Object -First 1) -replace '^\.\.\. headRev ', ''
    if ([string]::IsNullOrWhiteSpace($depotPath) -or [string]::IsNullOrWhiteSpace($headRev)) {
        throw 'This file has no P4 latest revision.'
    }

    $hashBytes = [Text.Encoding]::UTF8.GetBytes("$depotPath#$headRev")
    $hash = (([Security.Cryptography.SHA256]::Create().ComputeHash($hashBytes) | ForEach-Object { $_.ToString('x2') }) -join '')
    $baseDirectory = Join-Path $tempRoot $hash
    New-Item -ItemType Directory -Path $baseDirectory -Force | Out-Null
    $extension = [IO.Path]::GetExtension($LocalPath)
    $baseName = [IO.Path]::GetFileNameWithoutExtension($LocalPath)
    $basePath = Join-Path $baseDirectory "${baseName}#${headRev}${extension}"

    & $p4Exe '-p' $P4Port '-u' $P4User '-c' $P4Client 'print' '-q' '-o' $basePath "$depotPath#$headRev"
    if ($LASTEXITCODE -ne 0) {
        throw 'Unable to print the P4 have revision.'
    }
    return [PSCustomObject]@{
        Path = $basePath
        HeadRev = $headRev
    }
}

function Get-DiffUri([string]$BasePath, [string]$LocalPath, [string]$HaveRev, [int]$Line) {
    $query = [System.Web.HttpUtility]::ParseQueryString([string]::Empty)
    $ackPath = Join-Path ([IO.Path]::GetDirectoryName($BasePath)) "open-$([Guid]::NewGuid().ToString('N')).json"
    $query['base'] = $BasePath
    $query['local'] = $LocalPath
    $query['revision'] = $HaveRev
    $query['line'] = $Line.ToString()
    $query['workspace'] = $workspacePath
    $query['ack'] = $ackPath
    $uri = "vscode://tao-chen-local.p4-have-diff/diff?$($query.ToString())"

    return $uri
}

function Open-DiffAtLine([string]$Uri) {
    Start-Process -FilePath $Uri
}

function Get-DiffLaunchPage([string]$Uri, [int]$Line) {
    $safeUri = [System.Net.WebUtility]::HtmlEncode($Uri)
    return @"
<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Open P4 diff</title></head>
<body>
<p>VS Code diff request was sent for line $Line.</p>
<p>If VS Code did not switch to the diff tab, <a href="$safeUri">open the P4 have-revision diff in VS Code</a>.</p>
</body>
</html>
"@
}

Add-Type -AssemblyName System.Web
$listener = [System.Net.HttpListener]::new()
$listener.Prefixes.Add($prefix)
$listener.Start()

while ($listener.IsListening) {
    $context = $listener.GetContext()
    try {
        if ($context.Request.Url.AbsolutePath -eq '/health') {
            Write-Response $context.Response 200 'ok'
            continue
        }
        if ($context.Request.Url.AbsolutePath -ne '/diff' -and $context.Request.Url.AbsolutePath -ne '/uri') {
            Write-Response $context.Response 404 'Not found.'
            continue
        }

        $query = [System.Web.HttpUtility]::ParseQueryString($context.Request.Url.Query)
        $localPath = $query['local']
        $line = 1
        if (-not [int]::TryParse($query['line'], [ref]$line) -or $line -lt 1) {
            $line = 1
        }
        if ([string]::IsNullOrWhiteSpace($localPath)) {
            throw 'The link is missing the local file path.'
        }

        $resolvedLocalPath = [IO.Path]::GetFullPath($localPath)
        if (-not (Is-Inside $resolvedLocalPath $workspacePath) -or -not [IO.File]::Exists($resolvedLocalPath)) {
            throw 'The local file is outside the configured workspace or does not exist.'
        }

        $baseFile = Get-P4BasePath $resolvedLocalPath
        $uri = Get-DiffUri $baseFile.Path $resolvedLocalPath $baseFile.HeadRev $line
        if ($context.Request.Url.AbsolutePath -eq '/uri') {
            Write-Response $context.Response 200 $uri
            continue
        }

        Open-DiffAtLine $uri
        Write-Response $context.Response 200 (Get-DiffLaunchPage $uri $line) 'text/html; charset=utf-8'
    }
    catch {
        Write-Response $context.Response 400 $_.Exception.Message
    }
}
