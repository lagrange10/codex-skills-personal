param(
    [string]$Spec,
    [string]$OutputDirectory,
    [string]$RuntimeDirectory = 'E:\Codex\tools\test-skill-runtime',
    [switch]$VerifyElevation,
    [string]$LaunchJob
)

$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
$isElevated = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

function ConvertTo-NativeArgument([string]$Value) {
    $escaped = $Value -replace '(\\*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    return '"' + $escaped + '"'
}

if ($LaunchJob) {
    $jobPath = [IO.Path]::GetFullPath($LaunchJob)
    $job = Get-Content -LiteralPath $jobPath -Raw | ConvertFrom-Json
    $jobDirectory = Split-Path -Parent $jobPath
    $statusPath = Join-Path $jobDirectory 'status.json'
    $status = [ordered]@{ status = 'starting'; elevated = $isElevated; verifyOnly = $job.verifyOnly }
    try {
        if (!$isElevated) { throw 'The coordinator requires an elevated Windows token.' }
        if ($job.verifyOnly) {
            $nativeArguments = @('--version')
        } else {
            $nativeArguments = @((Join-Path $PSScriptRoot 'run-compare.mjs'), '--spec', $job.spec, '--out', $job.output, '--runtime', $job.runtime)
        }
        $quotedArguments = @($nativeArguments | ForEach-Object { ConvertTo-NativeArgument $_ })
        $startInfo = [Diagnostics.ProcessStartInfo]::new()
        $startInfo.FileName = $job.node
        $startInfo.Arguments = $quotedArguments -join ' '
        $startInfo.UseShellExecute = $false
        $startInfo.CreateNoWindow = $true
        $startInfo.RedirectStandardOutput = $true
        $startInfo.RedirectStandardError = $true
        $process = [Diagnostics.Process]::new()
        $process.StartInfo = $startInfo
        $null = $process.Start()
        $stdoutTask = $process.StandardOutput.ReadToEndAsync()
        $stderrTask = $process.StandardError.ReadToEndAsync()
        $status.status = 'running'
        $status.processId = $process.Id
        $status | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
        $process.WaitForExit()
        $status.exitCode = $process.ExitCode
        [IO.File]::WriteAllText((Join-Path $jobDirectory 'stdout.log'), $stdoutTask.GetAwaiter().GetResult())
        [IO.File]::WriteAllText((Join-Path $jobDirectory 'stderr.log'), $stderrTask.GetAwaiter().GetResult())
        if ($process.ExitCode -eq 0) { $status.status = 'completed' } else { $status.status = 'failed' }
    } catch {
        $status.status = 'failed'
        $status.error = $_.Exception.Message
    }
    $status | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
    if ($status.status -ne 'completed') { exit 1 }
    exit 0
}

if (!$VerifyElevation -and (!$Spec -or !$OutputDirectory)) { throw 'Supply -Spec and -OutputDirectory, or use -VerifyElevation.' }
$node = (Get-Command node.exe -ErrorAction Stop).Source
$jobDirectory = Join-Path 'E:\CodexArtifacts\cli-blind-eval\launches' ([Guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path $jobDirectory -Force | Out-Null
$jobPath = Join-Path $jobDirectory 'launch.json'
$job = [ordered]@{ node = $node; verifyOnly = [bool]$VerifyElevation; runtime = [IO.Path]::GetFullPath($RuntimeDirectory) }
if (!$VerifyElevation) {
    $job.spec = [IO.Path]::GetFullPath($Spec)
    $job.output = [IO.Path]::GetFullPath($OutputDirectory)
    if (!(Test-Path -LiteralPath $job.spec)) { throw 'The experiment spec does not exist.' }
    if (Test-Path -LiteralPath $job.output) { throw 'Preserve the existing output and supply a new output directory.' }
}
$job | ConvertTo-Json | Set-Content -LiteralPath $jobPath -Encoding UTF8
if ($isElevated) {
    & $PSCommandPath -LaunchJob $jobPath
} else {
    $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $arguments = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', (ConvertTo-NativeArgument $PSCommandPath), '-LaunchJob', (ConvertTo-NativeArgument $jobPath))
    $process = Start-Process -FilePath $powershell -ArgumentList $arguments -Verb RunAs -WindowStyle Hidden -PassThru
    Write-Output "Elevated coordinator PID: $($process.Id)"
}
Write-Output "Launch status: $(Join-Path $jobDirectory 'status.json')"
