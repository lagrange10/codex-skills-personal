[CmdletBinding()]
param(
    [string]$Bot = $(if ($env:ORCA_HANDOFF_BOT) { $env:ORCA_HANDOFF_BOT } else { '主要助理' }),
    [Parameter(Mandatory = $true)]
    [string]$Title,
    [string]$Body,
    [string]$BodyFile,
    [string]$Repo,
    [string]$Files,
    [ValidateSet('triage', 'execute')]
    [string]$Mode = 'triage',
    [string]$Source = '外部 Agent',
    [switch]$Now,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

function Resolve-OrcaExe {
    if ($env:ORCA_CLI_COMMAND -and (Test-Path -LiteralPath $env:ORCA_CLI_COMMAND)) {
        return $env:ORCA_CLI_COMMAND
    }

    $cmd = Get-Command orca -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and (Test-Path -LiteralPath $cmd.Source)) {
        return $cmd.Source
    }

    try {
        $procs = Get-CimInstance Win32_Process -Filter "Name='Orca.exe'" -ErrorAction SilentlyContinue
        foreach ($p in $procs) {
            if ($p.ExecutablePath) {
                $candidate = Join-Path (Split-Path -Parent $p.ExecutablePath) 'resources\bin\orca.exe'
                if (Test-Path -LiteralPath $candidate) {
                    return $candidate
                }
            }
        }
    } catch {
    }

    $fallbacks = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Orca\resources\bin\orca.exe'),
        'E:\Codex\Apps\Orca\resources\bin\orca.exe'
    )
    foreach ($fb in $fallbacks) {
        if ($fb -and (Test-Path -LiteralPath $fb)) {
            return $fb
        }
    }

    throw '未找到 orca.exe。请确认本机已安装并启动 Orca，或设置环境变量 ORCA_CLI_COMMAND 指向 orca.exe。'
}

if ($BodyFile) {
    if (-not (Test-Path -LiteralPath $BodyFile)) {
        throw "BodyFile 不存在: $BodyFile"
    }
    $bodyText = [System.IO.File]::ReadAllText($BodyFile, [System.Text.UTF8Encoding]::new($false)).Trim()
} elseif ($Body) {
    $bodyText = $Body.Trim()
} else {
    throw '请至少提供 -Body 或 -BodyFile。'
}

$orcaExe = Resolve-OrcaExe

$rawChats = & $orcaExe bot chats --bot $Bot --json 2>&1
if ($LASTEXITCODE -ne 0) {
    throw "查询 Orca 助理「$Bot」会话失败（请确认 Orca 正在运行且具备访问权限）: $($rawChats -join "`n")"
}

$parsed = ($rawChats -join "`n") | ConvertFrom-Json
if (-not $parsed.ok -or -not $parsed.result.chats -or $parsed.result.chats.Count -eq 0) {
    throw "未找到 Orca 助理「$Bot」的可用会话。"
}

$targetChat = $parsed.result.chats | Where-Object { $_.home -and -not $_.closed } | Select-Object -First 1
if (-not $targetChat) {
    $targetChat = $parsed.result.chats | Where-Object { -not $_.closed } | Select-Object -First 1
}
if (-not $targetChat) {
    throw "Orca 助理「$Bot」没有处于打开状态的会话。"
}

$chatId = [string]$targetChat.id
$sessionAddr = "orca_session_id:$chatId"

if (-not $DryRun -and $env:ORCA_AGENT_SESSION_ID -and ($env:ORCA_AGENT_SESSION_ID -eq $chatId)) {
    throw "当前会话就是「$Bot」的目标会话 ($chatId)，已阻止自发套娃。"
}

$modeNote = if ($Mode -eq 'triage') {
    '先建待办或做只读分析/方案等 daplis 拍板，避免与当前 IDE 正在查看/编辑的文件冲突'
} else {
    '已确认与当前 IDE 编辑范围无冲突，可按既定规则直接推进或派发 worker 处理'
}

$lines = [System.Collections.Generic.List[string]]::new()
$lines.Add("[来自 $Source 的任务转交] $Title")
if ($Repo) { $lines.Add("- 工作区：$Repo") }
if ($Files) { $lines.Add("- 涉及文件：$Files") }
$lines.Add("- 执行模式：$Mode（$modeNote）")
$lines.Add('')
$lines.Add($bodyText)
$payload = $lines -join "`n"

if ($DryRun) {
    Write-Output "DRY_RUN: True"
    Write-Output "ORCA_EXE: $orcaExe"
    Write-Output "TARGET_BOT: $Bot"
    Write-Output "TARGET_SESSION: $sessionAddr"
    Write-Output '--- PAYLOAD ---'
    Write-Output $payload
    exit 0
}

$sendArgs = @('agent', 'send', $sessionAddr, $payload, '--json')
if ($Now) { $sendArgs += '--now' }

$sendRaw = & $orcaExe @sendArgs 2>&1
if ($LASTEXITCODE -ne 0) {
    throw "投递消息给「$Bot」($sessionAddr) 失败: $($sendRaw -join "`n")"
}

$sendJson = $null
try {
    $sendJson = ($sendRaw -join "`n") | ConvertFrom-Json
} catch {
}

Write-Output 'HANDOFF_SENT: True'
Write-Output "TARGET_BOT: $Bot"
Write-Output "TARGET_SESSION: $sessionAddr"
if ($sendJson -and $sendJson.result -and $sendJson.result.requestId) {
    Write-Output "REQUEST_ID: $($sendJson.result.requestId)"
} elseif ($sendJson -and $sendJson.id) {
    Write-Output "REQUEST_ID: $($sendJson.id)"
}
