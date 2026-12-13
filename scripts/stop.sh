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

echo "Stopping SignalSense AI observability infrastructure (preserving persistent volumes)..."
$COMPOSE_CMD -f docker-compose.yml down
echo "Observability containers stopped. Persistent volumes remain intact."
