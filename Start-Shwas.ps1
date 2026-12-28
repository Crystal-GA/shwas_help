[CmdletBinding()]
param([switch]$NoBrowser, [switch]$Dev)

$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$python = Join-Path $projectRoot 'backend\.venv\Scripts\python.exe'
$node = (Get-Command node.exe -ErrorAction Stop).Source
$runtimeDir = Join-Path $projectRoot '.local'
$manifestPath = Join-Path $runtimeDir 'runtime.json'

if (-not (Test-Path -LiteralPath $python)) { throw 'Run .\Setup-Shwas.ps1 first.' }
if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'frontend\node_modules\vite\bin\vite.js'))) {
    throw 'Frontend dependencies are missing. Run .\Setup-Shwas.ps1 first.'
}
$vite = '"' + (Join-Path $projectRoot 'frontend\node_modules\vite\bin\vite.js') + '"'
if (-not $Dev) {
    Push-Location (Join-Path $projectRoot 'frontend')
    try {
        & $node (Join-Path $projectRoot 'frontend\node_modules\vite\bin\vite.js') build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
    } finally { Pop-Location }
}
& $python -B (Join-Path $projectRoot 'backend\scripts\check_runtime.py')
if ($LASTEXITCODE -ne 0) { throw 'Startup checks failed. Resolve the reported database or model setup issue before starting Shwas.' }

foreach ($port in @(8001, 5174)) {
    $client = New-Object Net.Sockets.TcpClient
    try {
        $pending = $client.BeginConnect('127.0.0.1', $port, $null, $null)
        if ($pending.AsyncWaitHandle.WaitOne(500) -and $client.Connected) {
            throw "Port $port is already in use. Stop the existing instance before starting Shwas."
        }
    } finally { $client.Dispose() }
}

New-Item -ItemType Directory -Path $runtimeDir -Force | Out-Null
$started = @()
function Save-Processes {
    ConvertTo-Json -InputObject @($script:started) -Depth 4 | Set-Content -LiteralPath $script:manifestPath -Encoding UTF8
}
function Remember-Process($process, $role) {
    $script:started += [pscustomobject]@{ role=$role; pid=$process.Id; started_utc=$process.StartTime.ToUniversalTime().ToString('o') }
    Save-Processes
}
function Wait-ForUrl($url, $process, $seconds) {
    $deadline = [DateTime]::UtcNow.AddSeconds($seconds)
    while ([DateTime]::UtcNow -lt $deadline) {
        if ($process.HasExited) { throw "Service exited. Inspect logs in $runtimeDir." }
        try {
            $result = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3
            if ($result.StatusCode -eq 200) { return }
        } catch { }
        Start-Sleep -Milliseconds 500
    }
    throw "Startup timed out for $url. Inspect logs in $runtimeDir."
}

try {
    $previousRecent = $env:SHWAS_INITIAL_RECENT_HOURS
    try {
        $env:SHWAS_INITIAL_RECENT_HOURS = '72'
        $api = Start-Process -FilePath $python -ArgumentList @('-B','-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8001','--no-proxy-headers') -WorkingDirectory (Join-Path $projectRoot 'backend') -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtimeDir 'backend.out.log') -RedirectStandardError (Join-Path $runtimeDir 'backend.err.log') -PassThru
    } finally { $env:SHWAS_INITIAL_RECENT_HOURS = $previousRecent }
    Remember-Process $api 'backend'
    Wait-ForUrl 'http://127.0.0.1:8001/api/v2/ready' $api 90
    $viteArgs = @($vite)
    if (-not $Dev) { $viteArgs += 'preview' }
    $viteArgs += @('--host','127.0.0.1','--port','5174','--strictPort')
    $ui = Start-Process -FilePath $node -ArgumentList $viteArgs -WorkingDirectory (Join-Path $projectRoot 'frontend') -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtimeDir 'frontend.out.log') -RedirectStandardError (Join-Path $runtimeDir 'frontend.err.log') -PassThru
    Remember-Process $ui 'frontend'
    Wait-ForUrl 'http://127.0.0.1:5174' $ui 30
    Write-Host 'Shwas is running: http://127.0.0.1:5174'
    Write-Host 'API readiness: http://127.0.0.1:8001/api/v2/ready'
    Write-Host 'Stop with .\Stop-Shwas.ps1. Closing this terminal does not stop Shwas.'
    if (-not $NoBrowser) { Start-Process 'http://127.0.0.1:5174' }
} catch {
    & (Join-Path $projectRoot 'Stop-Shwas.ps1')
    throw
}
