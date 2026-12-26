$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "Starting Heart of the Lake (Backend + Frontend)..." -ForegroundColor Cyan

$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "Creating Python virtual environment (.venv)..." -ForegroundColor Yellow
    python -m venv (Join-Path $Root ".venv")
    & $VenvPython -m pip install -r (Join-Path $Root "backend\requirements.txt")
}

if (-not (Test-Path (Join-Path $Root "frontend\node_modules"))) {
    Write-Host "Installing frontend dependencies..." -ForegroundColor Yellow
    Push-Location (Join-Path $Root "frontend")
    npm install
    Pop-Location
}

Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$Root\backend'; & '$VenvPython' -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$Root\frontend'; npm run dev"

Write-Host ""
Write-Host "Backend API : http://127.0.0.1:8000" -ForegroundColor Green
Write-Host "Frontend UI : http://127.0.0.1:5173" -ForegroundColor Green
Write-Host "Dev Login   : username 'dev' — password is in .env (DEV_PASSWORD)" -ForegroundColor Cyan
