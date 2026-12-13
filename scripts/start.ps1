$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

Write-Host "Checking Docker Engine availability..."
docker info | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Docker Engine is not reachable. Start Docker Desktop and wait until the Linux engine is ready."
    exit 1
}

Write-Host "Validating Docker Compose configuration..."
docker compose -f docker-compose.yml config -q
if ($LASTEXITCODE -ne 0) {
    Write-Error "Docker Compose configuration validation failed."
    exit 1
}

Write-Host "Starting SignalSense AI observability infrastructure..."
docker compose -f docker-compose.yml up -d
if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to start observability containers."
    exit 1
}

Write-Host "`nContainer status:"
docker compose -f docker-compose.yml ps
