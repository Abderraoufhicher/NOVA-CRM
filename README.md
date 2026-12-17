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

## Enhancements (2026-12-17)

B2B/B2C modes with per-tenant default currency (Arab + world currencies,
no currency mixing — reports/dashboard/forecast break down `by_currency`),
contacts & accounts, custom lead fields, CSV import with preview, public
lead forms, deterministic lead scoring, a local AI assistant with credits
and approval-gated proposed actions plus briefings, weighted forecast and
smart targets, automations, developer API keys/webhooks/connected AI apps,
an integrations catalog (NOVA products, DZ PASS — independent, not a NOVA
product — and third parties), billing/usage views, forgot/reset password,
Google OAuth status, and a 14-day trial with no card required.
Contract: `docs/ENHANCEMENTS-API.md`. Alembic head `0003_password_reset`.

Verified locally 2026-12-17: backend 51/51 tests, frontend 42/42 tests +
production build, Alembic upgrade→downgrade→upgrade, and an API E2E smoke
(register b2b/AED no-card trial → lead score → convert → quote → invoice →
pending payment → accountant confirm → AI ask/credits/proposal-approve →
briefing → forecast `by_currency` → integration request/approve →
forgot-password → Google status).

### Honest external status — not live

Nothing external is live or deployed. Integrations approve to
`configured_mock` unless credentials were supplied **and** verified;
webhook deliveries are queued records only (no HTTP delivery claimed);
the AI assistant is deterministic and local (external LLM `not_live`
without a provider key **and** company consent); billing checkout returns
`not_configured` (no payment taken, nothing granted); password-reset email
needs a configured mailer (`SMTP_HOST`/`SMTP_FROM`) or honestly reports
`not_configured`; Google login is `not_configured` without OAuth env vars
and its callback is not implemented; NOVA Identity SSO needs client
registration/configuration. Cloud provisioning, DNS/TLS and email sending
require external configuration.
