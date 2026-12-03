# Run the docs sync once on Windows (for local tests or Task Scheduler).
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\run_sync.ps1
$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

$python = "python"
if (Test-Path "venv\Scripts\python.exe") { $python = "venv\Scripts\python.exe" }

New-Item -ItemType Directory -Force -Path "data\processed" | Out-Null
$log = "data\processed\cron.log"
$stamp = { (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ") }

Add-Content $log "[$(& $stamp)] sync start"
& $python -m src.sync_docs @args 2>&1 | Add-Content $log
$code = $LASTEXITCODE
Add-Content $log "[$(& $stamp)] sync end, exit code $code"

if ($code -ne 0 -and $code -ne 4) {
    Add-Content $log "[$(& $stamp)] ALERT: sync failed (exit $code)"
}
exit $code
