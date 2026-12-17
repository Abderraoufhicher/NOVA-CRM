# NOVA CRM API

Base prefix `/api` (`/api/v1` alias). Bearer JWT from register/login/SSO.
Money fields are strings (Decimal). Lists: `{items,total,limit,offset}`.

## Auth
- `POST /api/auth/register` `{company_name,email,password,full_name,hosting_mode:cloud|self_hosted,language}` → `{token,user,company}` (seeds pipeline stages + feature catalog; registrant is `company_manager`)
- `POST /api/auth/login` `{email,password}` → `{token,user,company}`
- `GET /api/auth/me`, `GET /api/config` (product, hosting, Identity SSO config — disabled until `IDENTITY_ISSUER` is set)
- Identity RP (client `nova-crm`): `GET /api/auth/sso/config`, `GET /api/auth/sso/login-url` (PKCE S256; 503 if Identity is down), `POST /api/auth/sso/callback` `{code,code_verifier,redirect_uri,nonce}` — RS256/JWKS validation of iss/aud/exp/nonce. New SSO users are **pending** (no company/role auto-grant). `POST /api/auth/sso/logout`.

## Generic tenant resources
`GET/POST /api/resources/{name}`, `GET/PATCH/DELETE /api/resources/{name}/{id}`
with `?q=&status=&limit=&offset=` (plus `stage,owner_id,customer_id,deal_id,invoice_id,quotation_id,lead_id` filters).
Names: `leads, deals, quotations, quotation_items, invoices, payments, customers, activities, feature_flags, pipeline_stages`.
All tenant-scoped; cross-tenant access is 404. Sales agents see only their
own leads/deals and payments they recorded. Quotation totals are
server-computed from items (qty×price − discount + tax); invoice
paid/outstanding derive from **confirmed** payments only.

## Domain
- `POST /api/leads/{id}/convert` → creates customer (if needed) + deal, lead `converted`; re-entry 409.
- `GET /api/deals/pipeline` → stages (customizable via `pipeline_stages`; defaults New/Contacted/Qualified/Proposal/Won/Lost) with grouped deals + totals.
- `POST /api/quotations/{id}/convert-invoice` → invoice from an **accepted** quotation (409 otherwise), copies items/totals.
- `GET /api/quotations/{id}/pdf` → real PDF bytes.
- `POST /api/payments` → `pending_confirmation`. `POST /api/payments/{id}/confirm|reject|reverse` — accountant/company_manager only; confirmer ≠ recorder unless company setting `allow_self_confirm`; reverse needs a reason; overpay 422; confirmed payments update invoice paid/outstanding/status.
- `GET /api/invoices/overdue` (days_overdue, owner); `POST /api/invoices/{id}/follow-up {note}` creates an activity.
- `GET /api/reports/summary?from=&to=&agent_id=` → total_sales, collected_confirmed, outstanding, overdue_amount/count, open_deals_value/count, conversion_rate (percent), agent_performance[]. `GET /api/reports/export.csv`.
- `GET /api/dashboard` → KPIs + recent leads/deals/invoices + pending confirmations.
- `GET /api/features` (whatsapp/email/ai_assistant/forecasting/mobile/e_signature/integrations/customer_portal/automation + tenant state); `POST /api/features/{key}/approve|disable` — company_manager only, audit-logged.
- Team: `GET /api/team`, `POST /api/team/invite` (with password = active user; without = invite_token + `POST /api/team/invite/accept`), `PATCH /api/team/{id}` role/active. Roles: company_manager, sales_manager, sales_agent, accountant, auditor (read-only), platform_admin.
- `GET /api/platform/companies` — platform_admin only, company metadata only, no tenant business data.
- `GET/PATCH /api/settings` — company name/logo/currency/language/timezone/allow_self_confirm/branding (PATCH: company_manager).
- `GET /api/audit` — company_manager/accountant/auditor; hash-chained actor/action/entity/timestamp.
- `GET /api/notifications`, `POST /api/notifications/{id}/read`.
