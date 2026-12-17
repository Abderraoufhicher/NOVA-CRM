#!/usr/bin/env bash
# Upgrade: backup first, pull/rebuild images, run migrations (backend
# entrypoint runs `alembic upgrade head`), restart.
set -euo pipefail
cd "$(dirname "$0")/.."
./deploy/backup.sh
git pull --ff-only 2>/dev/null || echo "No git checkout to pull; rebuilding current tree."
docker compose up -d --build
docker compose ps
echo "Upgrade complete. Rollback: deploy/rollback.sh <backup-file>"
