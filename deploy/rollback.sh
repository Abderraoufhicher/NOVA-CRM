#!/usr/bin/env bash
# Rollback data to a pre-upgrade backup. Usage: deploy/rollback.sh backups/<file>.sql.gz
# For code rollback, check out the previous release first, then run this.
set -euo pipefail
cd "$(dirname "$0")/.."
file="${1:?usage: rollback.sh <backup.sql.gz>}"
./deploy/restore.sh "$file"
docker compose up -d --build
echo "Rollback complete."
