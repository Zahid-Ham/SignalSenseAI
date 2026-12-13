$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

Write-Host "Checking Docker Engine availability..."
docker info | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Docker Engine is not reachable."
    exit 1
}

Write-Host "Stopping SignalSense AI observability infrastructure (preserving persistent volumes)..."
docker compose -f docker-compose.yml down
if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to stop observability containers cleanly."
    exit 1
}

Write-Host "Observability containers stopped. Persistent volumes remain intact."
