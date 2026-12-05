# Run the docs sync once on Windows (for local tests or Task Scheduler).
# Usage:  powershell -ExecutionPolicy Bypass -File dataset_pipeline\scripts\run_sync.ps1
$ErrorActionPreference = "Continue"
$datasetDir = Split-Path -Parent $PSScriptRoot
$rootDir = Split-Path -Parent $datasetDir
Set-Location $datasetDir

$python = "python"
if (Test-Path "$datasetDir\venv\Scripts\python.exe") {
    $python = "$datasetDir\venv\Scripts\python.exe"
} elseif (Test-Path "$rootDir\.venv\Scripts\python.exe") {
    $python = "$rootDir\.venv\Scripts\python.exe"
} elseif (Test-Path "$rootDir\venv\Scripts\python.exe") {
    $python = "$rootDir\venv\Scripts\python.exe"
}

New-Item -ItemType Directory -Force -Path "data\processed" | Out-Null
$log = "data\processed\cron.log"
$datasetFile = "$datasetDir\data\processed\forke_dataset.json"
$embeddingsFile = "$rootDir\retrieval_pipeline\data\embeddings.npz"
$stamp = { (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ") }
$isDryRun = $args -contains "--dry-run"
$mtimeBefore = if (Test-Path $datasetFile) { (Get-Item $datasetFile).LastWriteTimeUtc.Ticks } else { $null }

Add-Content $log "[$(& $stamp)] sync start"
& $python -m src.sync_docs @args 2>&1 | Add-Content $log
$code = $LASTEXITCODE
Add-Content $log "[$(& $stamp)] sync end, exit code $code"

if ($code -eq 0 -and -not $isDryRun -and (Test-Path $datasetFile)) {
    $mtimeAfter = (Get-Item $datasetFile).LastWriteTimeUtc.Ticks
    if ($mtimeAfter -ne $mtimeBefore -or -not (Test-Path $embeddingsFile)) {
        Add-Content $log "[$(& $stamp)] index sync start"
        Push-Location $rootDir
        & $python -m retrieval_pipeline.src.index_updater 2>&1 | Add-Content "$datasetDir\$log"
        $idxCode = $LASTEXITCODE
        Pop-Location
        Add-Content $log "[$(& $stamp)] index sync end, exit code $idxCode"
        if ($idxCode -ne 0) { $code = $idxCode }
    }
}

if ($code -ne 0 -and $code -ne 4) {
    Add-Content $log "[$(& $stamp)] ALERT: sync failed (exit $code)"
}
exit $code
