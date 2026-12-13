[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$python = (Get-Command python -ErrorAction Stop).Source
$npm = (Get-Command npm.cmd -ErrorAction Stop).Source
$venv = Join-Path $projectRoot 'backend\.venv'
$frontendEnv = Join-Path $projectRoot 'frontend\.env.local'
if (-not (Test-Path -LiteralPath $frontendEnv)) {
    Copy-Item -LiteralPath (Join-Path $projectRoot 'frontend\.env.example') -Destination $frontendEnv
}

if (Test-Path -LiteralPath (Join-Path $venv 'pyvenv.cfg')) {
    & $python -m venv --upgrade --system-site-packages $venv
} else {
    & $python -m venv --system-site-packages $venv
}
if ($LASTEXITCODE -ne 0) { throw 'Python environment setup failed.' }
$venvPython = Join-Path $venv 'Scripts\python.exe'
& $venvPython -m pip install -r (Join-Path $projectRoot 'backend\requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Backend dependency installation failed.' }
Push-Location (Join-Path $projectRoot 'frontend')
try {
    & $npm ci
    if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
    & $npm run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
} finally { Pop-Location }
Write-Host 'Dependencies are ready. Run .\Start-Shwas.ps1 after database setup and data import.'
