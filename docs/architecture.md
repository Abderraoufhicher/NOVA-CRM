# Architecture

FastAPI + SQLAlchemy + Alembic backend; React SPA frontend; PostgreSQL in
production (SQLite for tests). Domain resources are real per-resource
tables with a shared tenant-scoped shape (Decimal money columns + JSON
`data` for resource-specific attributes, merged on serialization).
Every query is company-scoped; cross-tenant IDs return 404. Sales agents
are additionally owner-scoped for leads/deals and recorder-scoped for
payments. Passwords: PBKDF2-HMAC-SHA256 (200k iterations). Sessions:
HS256 JWT. Auth endpoints are rate-limited per IP+identifier. Audit log
is hash-chained per company. Quotation/invoice totals are computed
server-side; payments only affect invoices once confirmed by an
accountant/company manager who is not the recorder (unless the company
enables `allow_self_confirm`).
