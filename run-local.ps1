$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    throw "Virtual environment not found. Create it first, then run: .\.venv\Scripts\pip install -r requirements.txt"
}

Write-Host "Starting Aveti API on http://127.0.0.1:8000"
$env:AUTO_START_WORKER = "true"
Start-Process -FilePath $python `
    -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000") `
    -WorkingDirectory $projectRoot `
    -WindowStyle Hidden

Write-Host ""
Write-Host "API started with the local worker enabled. Jobs will be picked up automatically."
Write-Host "Open http://127.0.0.1:8000/"
