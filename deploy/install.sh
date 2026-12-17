#!/usr/bin/env bash
# NOVA CRM self-hosted install: creates .env from the example if missing,
# then builds and starts the stack. Edit .env (DOMAIN + secrets) first.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example — set DOMAIN, POSTGRES_PASSWORD and JWT_SECRET, then re-run."
  exit 1
fi
if grep -q "change-me" .env; then
  echo "ERROR: .env still contains change-me values. Replace them first." >&2
  exit 1
fi
docker compose up -d --build
echo "Waiting for backend health..."
for i in $(seq 1 30); do
  if docker compose exec -T backend python -c \
      "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)" \
      >/dev/null 2>&1; then
    echo "NOVA CRM is up. Open https://\${DOMAIN} (see .env) and register your company."
    exit 0
  fi
  sleep 2
done
echo "Backend did not become healthy; check: docker compose logs backend" >&2
exit 1
