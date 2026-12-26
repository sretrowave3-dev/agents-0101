$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host "Docker Desktop is not installed yet." -ForegroundColor Yellow
    Write-Host "1. Enable WSL2:    wsl --install   (run as Administrator, then reboot)" -ForegroundColor Cyan
    Write-Host "2. Install Docker: https://www.docker.com/products/docker-desktop/" -ForegroundColor Cyan
    Write-Host "3. Re-run this script: .\docker\build-sandbox.ps1" -ForegroundColor Cyan
    exit 1
}

Write-Host "Building hardened sandbox image 'hotl-sandbox:latest'..." -ForegroundColor Cyan
docker build -t hotl-sandbox:latest -f (Join-Path $Root "Dockerfile.sandbox") $Root
Write-Host "Done! Heart of the Lake will now auto-select Docker kernel isolation with /input:ro." -ForegroundColor Green
