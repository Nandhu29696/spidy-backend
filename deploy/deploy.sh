#!/usr/bin/env bash
# SPIDY backend — deploy / update on the VPS.
#
# Pulls the latest code, rebuilds the image, and restarts the container.
# Database migrations run automatically inside the container on start
# (`alembic upgrade head` in the Dockerfile CMD; a no-op when already at head).
#
# Usage (from the repo root on the VPS):
#   ./backend/deploy/deploy.sh                 # pull current branch + redeploy
#   BRANCH=feat/personal-parity ./backend/deploy/deploy.sh   # pin a branch
#
# First-time setup is in docs/DEPLOY_VPS.md.

set -euo pipefail

# Resolve the backend dir (this script lives in backend/deploy/).
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$BACKEND_DIR"

BRANCH="${BRANCH:-$(git rev-parse --abbrev-ref HEAD)}"

echo "==> SPIDY deploy starting (branch: $BRANCH)"

if [[ ! -f .env.production ]]; then
  echo "ERROR: backend/.env.production not found."
  echo "       Copy .env.production.example to .env.production and fill it in first."
  exit 1
fi

echo "==> Fetching latest code"
git fetch --quiet origin "$BRANCH"
git checkout --quiet "$BRANCH"
git pull --quiet --ff-only origin "$BRANCH"
echo "    now at $(git rev-parse --short HEAD) - $(git log -1 --pretty=%s)"

echo "==> Building image"
docker compose build

echo "==> Starting / updating container (runs DB migrations on boot)"
docker compose up -d

echo "==> Waiting for health"
for i in $(seq 1 20); do
  if curl -fsS http://127.0.0.1:8010/health >/dev/null 2>&1; then
    echo "    healthy: $(curl -fsS http://127.0.0.1:8010/health)"
    break
  fi
  if [[ "$i" == "20" ]]; then
    echo "ERROR: backend did not become healthy in time. Recent logs:"
    docker compose logs --tail=40 api
    exit 1
  fi
  sleep 3
done

echo "==> Pruning old images"
docker image prune -f >/dev/null 2>&1 || true

echo "==> Done. SPIDY backend is live on 127.0.0.1:8010 (behind nginx)."
