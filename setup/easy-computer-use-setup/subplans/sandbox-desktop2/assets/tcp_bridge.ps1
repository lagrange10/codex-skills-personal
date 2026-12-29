param(
    [int]$Port = 19421,
    [ValidateSet('standard', 'reduced', 'unattended')]
    [string]$ReviewPolicy = 'unattended'
)

$ErrorActionPreference = 'Stop'

$BinDir = 'C:\sandbox-bin'
$IpcDir = 'C:\sandbox-ipc'
$ExePath = Join-Path $BinDir 'deskdive.exe'
$EndpointPath = Join-Path $IpcDir 'tcp_endpoint.json'
$LogPath = Join-Path $IpcDir 'tcp-bridge.log'
$StderrPath = Join-Path $IpcDir 'deskdive-tcp-stderr.log'

# Windows 11 Sandbox defaults [Console]::InputEncoding to UTF-8 WITH a 3-byte BOM.
# Accessing Process.StandardInput with that default injects EF BB BF before line 1,
# causing DeskDive MCP initialize to fail with JSON-RPC Parse error (-32700).
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $Utf8NoBom
[Console]::OutputEncoding = $Utf8NoBom
$OutputEncoding = $Utf8NoBom

New-Item -ItemType Directory -Force -Path $IpcDir | Out-Null

function Write-Log([string]$msg) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss.fff')] $msg"
    [System.IO.File]::AppendAllText($LogPath, $line + "`r`n", $Utf8NoBom)
}

function Write-JsonAtomic([string]$path, $obj) {
    $tmp = "$path.tmp.$PID"
    $json = $obj | ConvertTo-Json -Depth 12 -Compress
    [System.IO.File]::WriteAllText($tmp, $json, $Utf8NoBom)
    Move-Item -Force -Path $tmp -Destination $path
}

Write-Log "tcp_bridge starting on port $Port policy=$ReviewPolicy"

try {
    & netsh advfirewall firewall delete rule name="Desktop2TcpBridge" | Out-Null
    & netsh advfirewall firewall add rule name="Desktop2TcpBridge" dir=in action=allow protocol=TCP localport=$Port | Out-Null
    Write-Log "sandbox firewall rule added"
} catch {
    Write-Log "firewall rule warn: $($_.Exception.Message)"
}

$ips = @()
try {
    $ips = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -ne '127.0.0.1' -and $_.IPAddress -notlike '169.254.*' } |
        Select-Object -ExpandProperty IPAddress)
} catch {
    Write-Log "Get-NetIPAddress warn: $($_.Exception.Message)"
}

$token = [guid]::NewGuid().ToString('N')

Get-Process deskdive -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 200

if (-not (Test-Path $ExePath)) {
    Write-Log "ERROR: missing $ExePath"
    exit 1
}

$ver = (& $ExePath --version 2>&1 | Out-String).Trim()
if (-not $ver) {
    $hasVc = Test-Path 'C:\Windows\System32\vcruntime140.dll'
    $hasLocalVc = Test-Path (Join-Path $BinDir 'vcruntime140.dll')
    Write-Log "ERROR: deskdive --version returned empty (system vcruntime140=$hasVc, bin vcruntime140=$hasLocalVc)"
    exit 2
}
Write-Log "deskdive version: $ver"

# Redirect stderr directly to a file to avoid pipe buffer deadlocks.
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = 'C:\Windows\System32\cmd.exe'
$psi.Arguments = '/d /s /c ""' + $ExePath + '" mcp --headless --review-policy ' + $ReviewPolicy + ' 2>"' + $StderrPath + '""'
$psi.UseShellExecute = $false
$psi.CreateNoWindow = $true
$psi.RedirectStandardInput = $true
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $false
$psi.StandardOutputEncoding = $Utf8NoBom
$psi.WorkingDirectory = $IpcDir
$psi.EnvironmentVariables['RUST_BACKTRACE'] = '1'

$proc = New-Object System.Diagnostics.Process
$proc.StartInfo = $psi
[void]$proc.Start()

$stdinStream = $proc.StandardInput.BaseStream
$stdout = $proc.StandardOutput

function Send-RpcRawLine([string]$jsonLine) {
    $bytes = $Utf8NoBom.GetBytes($jsonLine + "`n")
    $stdinStream.Write($bytes, 0, $bytes.Length)
    $stdinStream.Flush()
}

function Invoke-RpcRaw([string]$jsonLine) {
    Send-RpcRawLine $jsonLine
    $resp = $stdout.ReadLine()
    if ($null -eq $resp) {
        throw "deskdive mcp stdout closed (hasExited=$($proc.HasExited))"
    }
    return $resp
}

$initReq = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"sandbox-desktop2-tcp","version":"0.2.0"}}}'
$initResp = Invoke-RpcRaw $initReq
Write-Log "init resp: $initResp"
if ($initResp -match '"error"') {
    Write-Log "ERROR: init failed"
    exit 3
}
Send-RpcRawLine '{"jsonrpc":"2.0","method":"notifications/initialized","params":{}}'
$toolsResp = Invoke-RpcRaw '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}'
Write-Log "tools/list ok len=$($toolsResp.Length)"

$listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Any, $Port)
$listener.Start()
Write-Log "listening on 0.0.0.0:$Port ips=$($ips -join ',')"

$ep = [ordered]@{
    state = 'ready'
    port = $Port
    ips = $ips
    token = $token
    computer = $env:COMPUTERNAME
    user = $env:USERNAME
    deskdive_version = $ver
    review_policy = $ReviewPolicy
    deskdive_pid = $proc.Id
    started_at = (Get-Date).ToString('o')
}
Write-JsonAtomic $EndpointPath $ep

try {
    while (-not $proc.HasExited) {
        $client = $listener.AcceptTcpClient()
        $client.NoDelay = $true
        Write-Log "client connected from $($client.Client.RemoteEndPoint)"
        try {
            $stream = $client.GetStream()
            $reader = New-Object System.IO.StreamReader($stream, $Utf8NoBom)
            $writer = New-Object System.IO.StreamWriter($stream, $Utf8NoBom)
            $writer.AutoFlush = $true
            $writer.NewLine = "`n"

            $authLine = $reader.ReadLine()
            if (-not $authLine) { continue }
            $auth = $authLine | ConvertFrom-Json
            if ($auth.token -ne $token) {
                $writer.WriteLine('{"error":"unauthorized"}')
                continue
            }
            $writer.WriteLine('{"ok":true,"mode":"tcp","computer":"' + $env:COMPUTERNAME + '"}')

            while (-not $proc.HasExited) {
                $line = $reader.ReadLine()
                if ($null -eq $line) { break }
                $line = $line.Trim()
                if (-not $line) { continue }
                try {
                    $parsed = $line | ConvertFrom-Json
                    if ($parsed.method -eq '__bridge_ping') {
                        $resp = [ordered]@{
                            jsonrpc = '2.0'
                            id = $parsed.id
                            result = [ordered]@{
                                ok = $true
                                mode = 'tcp'
                                computer = $env:COMPUTERNAME
                                user = $env:USERNAME
                                deskdive_version = $ver
                                time = (Get-Date).ToString('o')
                            }
                        } | ConvertTo-Json -Depth 6 -Compress
                        $writer.WriteLine($resp)
                    } elseif ($parsed.method -eq '__bridge_tools') {
                        $writer.WriteLine($toolsResp)
                    } elseif ($parsed.method -eq '__bridge_launch') {
                        $exe = [string]$parsed.params.file
                        $argsList = @()
                        if ($parsed.params.args) { $argsList = @($parsed.params.args) }
                        if ($argsList.Count -gt 0) {
                            $p = Start-Process -FilePath $exe -ArgumentList $argsList -PassThru
                        } else {
                            $p = Start-Process -FilePath $exe -PassThru
                        }
                        $resp = [ordered]@{
                            jsonrpc = '2.0'
                            id = $parsed.id
                            result = [ordered]@{ ok = $true; pid = $p.Id; file = $exe }
                        } | ConvertTo-Json -Depth 6 -Compress
                        $writer.WriteLine($resp)
                    } else {
                        $respLine = Invoke-RpcRaw $line
                        $writer.WriteLine($respLine)
                    }
                } catch {
                    $err = $_.Exception.Message
                    Write-Log "req err: $err"
                    $errJson = [ordered]@{
                        jsonrpc = '2.0'
                        id = $null
                        error = [ordered]@{ code = -32000; message = $err }
                    } | ConvertTo-Json -Depth 6 -Compress
                    $writer.WriteLine($errJson)
                }
            }
        } catch {
            Write-Log "client err: $($_.Exception.Message)"
        } finally {
            $client.Close()
            Write-Log "client disconnected"
        }
    }
} finally {
    $listener.Stop()
}
