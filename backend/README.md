# NOVA CRM backend

FastAPI + SQLAlchemy + Alembic. PostgreSQL in production, SQLite in tests.

```bash
pip install -r requirements-dev.txt
python -m pytest tests -q
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Environment: `DATABASE_URL`, `JWT_SECRET`, `JWT_EXPIRE_MINUTES`,
`CORS_ORIGINS`, `HOSTING_MODE` (cloud|self_hosted), `AUTH_RATE_LIMIT`,
`IDENTITY_ISSUER`/`IDENTITY_CLIENT_ID`/`IDENTITY_AUDIENCE`/
`IDENTITY_CLIENT_SECRET`/`IDENTITY_JWKS_URL`/`IDENTITY_REDIRECT_URIS`
(optional NOVA Identity SSO, client `nova-crm`),
`PLATFORM_ADMIN_EMAIL`/`PLATFORM_ADMIN_PASSWORD` (optional bootstrap).
