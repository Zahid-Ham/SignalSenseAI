$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

docker info | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Docker Engine is not reachable."
    exit 1
}

Write-Host "Stopping SignalSense AI demo microservices (preserving observability stack and volumes)..."
docker compose -f docker-compose.yml stop api-gateway order-service payment-service user-service
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
docker compose -f docker-compose.yml rm -f api-gateway order-service payment-service user-service
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "Demo microservices stopped."
