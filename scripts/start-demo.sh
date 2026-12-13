#!/usr/bin/env sh
set -eu

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

docker info >/dev/null 2>&1 || { echo "Error: Docker Engine is not reachable." >&2; exit 1; }
docker compose -f docker-compose.yml --profile demo up -d --build
docker compose -f docker-compose.yml --profile demo ps
