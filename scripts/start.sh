#!/usr/bin/env sh
set -eu

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

if docker compose version >/dev/null 2>&1; then
  COMPOSE_CMD="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE_CMD="docker-compose"
else
  echo "Error: Neither 'docker compose' nor 'docker-compose' is available." >&2
  exit 1
fi

echo "Checking Docker Engine availability..."
if ! docker info >/dev/null 2>&1; then
  echo "Error: Docker Engine is not reachable. Start Docker and try again." >&2
  exit 1
fi

echo "Validating Docker Compose configuration..."
$COMPOSE_CMD -f docker-compose.yml config -q

echo "Starting SignalSense AI observability infrastructure..."
$COMPOSE_CMD -f docker-compose.yml up -d

echo ""
echo "Container status:"
$COMPOSE_CMD -f docker-compose.yml ps
