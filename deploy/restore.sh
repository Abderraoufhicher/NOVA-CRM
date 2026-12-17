#!/usr/bin/env bash
# Restore a backup made by backup.sh. Usage: deploy/restore.sh backups/<file>.sql.gz
# WARNING: replaces current database contents.
set -euo pipefail
cd "$(dirname "$0")/.."
file="${1:?usage: restore.sh <backup.sql.gz>}"
[ -f "$file" ] || { echo "No such file: $file" >&2; exit 1; }
echo "Restoring $file — current data will be replaced."
docker compose stop backend
gunzip -c "$file" | docker compose exec -T db sh -c \
  'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1' >/dev/null
docker compose start backend
echo "Restore complete."
