param(
    [Parameter(Mandatory)][string]$CaddyPath,
    [string]$StateDir = (Join-Path $PSScriptRoot '.state'),
    [string]$WslDistro = 'PersonaHub',
    [string]$HubDir = '/opt/persona-hub',
    [ValidateRange(1, 65535)][int]$GatewayPort = 18766,
    [ValidateRange(1, 65535)][int]$HubTlsPort = 18662
)
$ErrorActionPreference = 'Stop'
$address = "http://127.0.0.1:$GatewayPort/"
$state = $StateDir
$proxy = $CaddyPath
$config = Join-Path $PSScriptRoot 'Caddyfile'
$certificate = Join-Path $state 'hub.crt'
$expectedListener = Get-NetTCPConnection -State Listen -LocalPort $GatewayPort -ErrorAction SilentlyContinue
if ($expectedListener) {
    $owner = Get-Process -Id $expectedListener.OwningProcess
    if ($owner.Path -ne (Resolve-Path -LiteralPath $proxy).Path) {
        throw "Port $GatewayPort is in use by another application."
    }
    return $address
}

New-Item -ItemType Directory -Path $state -Force | Out-Null
$hubCertificate = "$HubDir/data/tls/hub.crt"
$pem = wsl -d $WslDistro -u root -- cat $hubCertificate
if ($LASTEXITCODE -ne 0 -or $pem[0] -ne '-----BEGIN CERTIFICATE-----') {
    throw 'Cannot read the current Persona Hub public certificate.'
}
[IO.File]::WriteAllLines($certificate, [string[]]$pem, [Text.UTF8Encoding]::new($false))
$details = wsl -d $WslDistro -u root -- openssl x509 -in $hubCertificate -noout -ext subjectAltName
$name = [regex]::Match(($details -join ' '), 'DNS:([a-zA-Z0-9.-]+)').Groups[1].Value
if ($LASTEXITCODE -ne 0 -or !$name) {
    throw 'The Hub certificate has no DNS identity.'
}

$envMap = @{
    PERSONA_HUB_TLS_NAME = $name
    PERSONA_HUB_CERT_PATH = $certificate.Replace('\','/')
    PERSONA_GATEWAY_PORT = "$GatewayPort"
    PERSONA_HUB_TLS_PORT = "$HubTlsPort"
    XDG_DATA_HOME = (Join-Path $state 'data')
    XDG_CONFIG_HOME = (Join-Path $state 'config')
}
$process = Start-Process -FilePath $proxy -ArgumentList @('run','--config',('"{0}"' -f $config),'--adapter','caddyfile') `
    -Environment $envMap -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $state 'gateway.out.log') `
    -RedirectStandardError (Join-Path $state 'gateway.err.log')

for ($attempt = 0; $attempt -lt 20; $attempt++) {
    if ($process.HasExited) { throw 'The local gateway stopped. See .state/gateway.err.log.' }
    try {
        $health = Invoke-RestMethod -Uri ($address + 'api/v1/health') -NoProxy -TimeoutSec 2
        if ($null -ne $health) { return $address }
    } catch {
        Start-Sleep -Milliseconds 250
    }
}
throw 'The local gateway did not reach the Persona Hub.';
