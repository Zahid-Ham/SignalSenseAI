$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

docker info | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Docker Engine is not reachable."
    exit 1
}

Write-Host "Building and starting SignalSense AI demo microservices (profile: demo)..."
docker compose -f docker-compose.yml --profile demo up -d --build
if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to start demo microservices."
    exit 1
}

docker compose -f docker-compose.yml --profile demo ps
