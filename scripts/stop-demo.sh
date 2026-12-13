#!/usr/bin/env sh
set -eu

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

docker info >/dev/null 2>&1 || { echo "Error: Docker Engine is not reachable." >&2; exit 1; }
docker compose -f docker-compose.yml stop api-gateway order-service payment-service user-service
docker compose -f docker-compose.yml rm -f api-gateway order-service payment-service user-service
echo "Demo microservices stopped."
