# Self-hosted (dual hosting)

NOVA CRM runs on NOVA Cloud or on customer infrastructure with the same
images; self-hosted data stays on the customer's servers.

```bash
cp .env.example .env   # DOMAIN, POSTGRES_PASSWORD, JWT_SECRET, ...
./deploy/install.sh    # build + start db/backend/frontend/caddy
./deploy/backup.sh     # -> backups/nova-crm-<timestamp>.sql.gz
./deploy/restore.sh backups/<file>.sql.gz
./deploy/upgrade.sh    # backup, rebuild, alembic upgrade head
./deploy/rollback.sh backups/<file>.sql.gz
```

Caddy terminates TLS (automatic certificates for a real domain) and
proxies `/api/*` to the backend and everything else to the frontend SPA.
PostgreSQL is only reachable inside the compose network.
