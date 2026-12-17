#!/usr/bin/env bash
# Dump the PostgreSQL database to backups/nova-crm-<timestamp>.sql.gz
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p backups
stamp="$(date +%Y%m%d-%H%M%S)"
out="backups/nova-crm-${stamp}.sql.gz"
docker compose exec -T db sh -c \
  'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' | gzip > "$out"
echo "Backup written: $out"
