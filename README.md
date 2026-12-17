# NOVA CRM

Independent NOVA product: a multi-tenant CRM for sales teams —
leads → deals (customizable pipeline) → quotations → invoices →
payments with accountant confirmation, overdue follow-up, reports,
feature flags with manager approval, and an audit trail.

Arabic (RTL) / English / French UI, dual hosting (NOVA Cloud or
customer self-hosted via Docker), and optional NOVA Identity SSO
(client `nova-crm`; a central account alone grants no company or role).

## Layout

- `backend/` — FastAPI + SQLAlchemy + Alembic (PostgreSQL-ready, SQLite for tests)
- `frontend/` — React SPA (separate workstream)
- `deploy/` — Caddyfile + install/backup/restore/upgrade/rollback scripts
- `docker-compose.yml` — db (Postgres) + backend + frontend + caddy
- `docs/` — API contract, architecture, identity, hosting

## Run locally (backend)

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest tests -q
uvicorn app.main:app --reload   # http://127.0.0.1:8000/health
```

## Self-hosted

```bash
cp .env.example .env   # set DOMAIN + strong secrets
./deploy/install.sh
```

See `docs/self-hosted.md`. Money is Decimal in the database and strings
in JSON. Quotation totals are server-computed; invoice paid/outstanding
derive from confirmed payments only.
