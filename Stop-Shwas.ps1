[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$manifestPath = Join-Path $PSScriptRoot '.local\runtime.json'
if (-not (Test-Path -LiteralPath $manifestPath)) {
    Write-Host 'No launcher-managed Shwas processes are recorded.'
    return
}
$records = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
foreach ($record in $records) {
    $process = Get-Process -Id $record.pid -ErrorAction SilentlyContinue
    if (-not $process) { continue }
    $expected = [DateTime]::Parse($record.started_utc).ToUniversalTime()
    if ([Math]::Abs(($process.StartTime.ToUniversalTime() - $expected).TotalSeconds) -gt 1) {
        Write-Warning "Skipped reused process ID $($record.pid)."
        continue
    }
    # The Windows venv launcher and collector have child Python processes.
    # Stop the recorded process tree so no orphan collector retains its DB lock.
    & "$env:WINDIR\System32\taskkill.exe" /PID $process.Id /T /F 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not stop Shwas $($record.role)." }
    Write-Host "Stopped Shwas $($record.role)."
}
Remove-Item -LiteralPath $manifestPath
