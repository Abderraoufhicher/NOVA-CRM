# NOVA CRM — Enhancements API contract (for frontend)

Base prefix `/api` (`/api/v1` alias). Bearer token from register/login/SSO,
except public lead-form endpoints and developer key/app-token endpoints.
Money fields are strings (Decimal). Lists: `{items,total,limit,offset}`
unless noted. Cross-tenant access is **404**. Auditor is read-only;
`platform_admin` has no tenant-data access. Sales agents see only their own
leads/deals and payments they recorded.

## Currencies & B2B/B2C
- `GET /api/currencies` → `{items:[{code,name,name_en,name_ar,name_fr,symbol,decimals}],total}`
  (Arab currencies incl. AED, DZD + world majors). `GET /api/currencies/{code}`.
- Register: `POST /api/auth/register` accepts `business_mode: "b2b"|"b2c"`
  (default `b2b`) and `currency`/`default_currency` (ISO code, validated, 422 if unknown).
- `company` object (register/login/`GET /api/auth/me`) and `GET /api/settings`
  include `business_mode`, `currency`, `default_currency`.
- `PATCH /api/settings` (company_manager only): `business_mode`, `currency`,
  plus toggles `auto_score`, `ai_actions_enabled`, `ai_external_consent`,
  `allow_self_confirm`. Settings response also exposes those toggles.
- Deals/quotations/invoices/payments/leads/targets carry `currency`
  (validated; defaults to tenant default; payments inherit invoice currency).
  Invalid code → 422.
- **No currency mixing:** `GET /api/reports/summary` and `GET /api/dashboard`
  include `by_currency: {AED:{total_sales,collected_confirmed,outstanding,
  overdue_amount,open_deals_value,invoices_count,payments_count,
  open_deals_count}, ...}`. Legacy top-level totals remain for backward
  compatibility (see `totals_note`); UI should use `by_currency`.
  `GET /api/deals/pipeline` adds `totals_by_currency`.
- Leads/contacts get `business_mode` + `contact_type`
  (`company` in b2b, `individual` in b2c) by default; validation is lenient.

## Contacts & Accounts
`GET/POST /api/contacts`, `GET/PATCH/DELETE /api/contacts/{id}`; same for
`/api/accounts`. Fields: `name,email,phone,company_name,title,description,
status,owner_id,code` (auto `CON-`/`ACC-`) + arbitrary extra fields stored
and returned. Also available via `/api/resources/contacts|accounts`.

## Custom lead fields
- `GET /api/custom-fields` → `{items:[{id,key,label,field_type,required,options,status}]}`
- `POST /api/custom-fields` `{label|key, field_type: text|number|date|select|
  boolean|email|phone|url, required, options[]}` (sales_manager/manager; 409 on duplicate key)
- `PATCH/DELETE /api/custom-fields/{id}`
- Lead create/patch accepts `custom_fields: {key:value}` (validated → 422).
- `GET /api/leads/{id}/custom-fields` → `{values, definitions}`;
  `POST /api/leads/{id}/custom-fields` `{values:{...}}`.

## CSV import (leads/contacts)
- `POST /api/imports/preview` `{resource:"leads"|"contacts", csv_text, mapping?}`
  → `{headers, mapping, suggested_mapping, available_fields, preview[10],
  valid_rows, invalid_rows, errors:[{row,errors,data}], total_rows}`.
  Mapping is `{csv_header: field}`; omitted → auto-suggested from headers.
- `POST /api/imports/commit` same body → 201 `{id, created, created_ids,
  errors, error_count, total_rows}`. Invalid rows are skipped and reported,
  never partially written per row. `GET /api/imports` lists import jobs.
- Importable fields — leads: `name,email,phone,company_name,source,status,
  amount,currency,description,notes`; contacts: `name,email,phone,
  company_name,title,description,notes`.

## Lead forms (public submit)
- `GET/POST /api/lead-forms`, `GET/PATCH/DELETE /api/lead-forms/{id}`
  (create: sales_manager/manager). Form object: `{id,name,slug,status,fields:
  [{key,label,required}], public_token, public_url, embed_snippet,
  embed_info:{method,endpoint,fields}, success_message, redirect_url}`.
  PATCH accepts `name,status:active|disabled|draft,fields,success_message,
  redirect_url,regenerate_token:true`.
- Public (no auth): `GET /api/public/forms/{slug}` → `{slug,name,description,
  fields,success_message}` (no tenant/token leak; disabled/unknown → 404).
- `POST /api/public/forms/{slug}/submit` `{token, name, email, phone,
  company_name, message, custom_fields?}` → 201 `{ok:true,message}`.
  Wrong token 403, missing required/invalid email 422, rate-limited (429),
  honeypot field `website` silently accepted without creating a lead.
  Created lead has `source:"lead_form"`.

## Lead scoring
- Auto-scored on lead create/update when `settings.auto_score` (default on).
  Lead object gains `score` (0–100), `score_band`/`temperature`:
  `hot` ≥70, `warm` ≥40, else `cold`, plus `score_signals:[{signal,points,detail}]`.
- `POST /api/leads/{id}/score`, `GET /api/leads/{id}/score`,
  `POST /api/leads/score-all` → `{scored,bands:{hot,warm,cold},items}`.
  Deterministic signals: email/phone/company/value tier/source/status/
  activities/notes/custom fields/recency/staleness, each explained.

## AI assistant, credits, approval-gated actions, briefing
Deterministic **local** assistant over tenant data only. External LLM is
`not_live` unless a provider key is configured in the environment **and**
the company enables `ai_external_consent` (`GET /api/ai/config` reports this
honestly). No tenant data is sent externally by default.
- `GET /api/ai/suggestions` → suggestion prompts.
- `GET /api/ai/credits` → `{balance, used, costs:{ask:1,briefing:2,proposal:1},
  ledger:[{kind:grant|usage,credits,action,reason,created_at}]}`.
  New tenants get a 100-credit trial grant. Insufficient balance → 402.
- `POST /api/ai/ask` `{prompt}` → `{intent, answer, data, credits_charged,
  credits_balance}`. Intents: `pipeline_summary, at_risk, follow_ups,
  revenue` (by currency), `forecast, hot_leads, search`.
- Proposed actions **never apply without explicit approval**:
  `POST /api/ai/proposals` `{action_type, params, summary?}` → 201
  `{id,status:"pending_approval",requires_approval:true,...}` (1 credit).
  Action types: `create_lead, create_note, create_followup, move_stage
  {deal_id,stage}, create_quote, create_invoice, record_payment
  {invoice_id,amount}` (payment stays `pending_confirmation` — normal
  confirmation rules apply). `GET /api/ai/proposals?status=`,
  `POST /api/ai/proposals/{id}/approve` → `{status:"applied",result}`,
  `POST /api/ai/proposals/{id}/reject`. Disabled via
  `settings.ai_actions_enabled=false` → 403. Re-approving → 409.
- `POST /api/ai/briefing` `{lead_id}` or `{deal_id}` → `{briefing, facts,
  credits_charged:2, credits_balance}`.

## Forecast & smart targets
- `GET /api/forecast?months=3` → `{by_currency:{CUR:{open_deals,
  pipeline_value,weighted_value}}, periods:[{period:"YYYY-MM",by_currency}],
  at_risk:[deal+{probability,weighted_value,idle_days,risk_reasons}],
  stale_deals, open_deals}`. Weighted = value × stage probability, per currency.
- Targets: `GET/POST /api/targets` `{period:"YYYY-MM", target_amount,
  currency, metric:"revenue"|"won_deals_value", user_id?}`,
  `PATCH/DELETE /api/targets/{id}` (sales_manager/manager).
- `GET /api/targets/progress?period=YYYY-MM` → items with `actual_amount`
  (confirmed collections, or won value), `progress_percent`,
  `remaining_amount`, `collected_confirmed`, `won_deals_value`.
- `GET /api/targets/suggested?period=` → per-currency suggestion =
  avg confirmed collections of previous 3 months +10% (0 with explanation
  when no history).

## Automations
- `GET/POST /api/automations`, `PATCH/DELETE /api/automations/{id}`,
  `POST /api/automations/{id}/enable|disable` (sales_manager/manager).
  Rule: `{name, trigger, conditions:[{field,operator,value}], actions:[{type,...}], enabled}`.
  Triggers: `lead_created, deal_created, stage_changed, payment_confirmed,
  followup_due, stale_check`. Operators: `eq,neq,contains,gt,gte,lt,lte,in,exists`
  (condition fields match the serialized lead/deal/payment, e.g. `source`,
  `stage`, `amount`, `currency`, `status`).
  Actions: `notify{title,user_id?}` (in-app only), `assign{user_id}`,
  `move_stage{stage}`, `add_note{note}`, `add_tag{tag}`,
  `create_task{title,due_date?,user_id?}`, `webhook{webhook_id?|url?}`
  (delivery **queued**, never claimed sent).
- Event triggers fire automatically on lead/deal create, deal stage change,
  payment confirmation. `POST /api/automations/evaluate`
  `{trigger:"followup_due"|"stale_check", stale_days?}` scans and runs.
- `GET /api/automations/executions` → execution log
  `{rule_id,trigger,resource,resource_id,status,results[]}`.

## Developer (company_manager only, except key/app auth)
- API keys: `GET/POST /api/developer/api-keys` `{name, scopes[], expires_at?}`
  → create returns `api_key` **once** (only its hash is stored; list shows
  `prefix,scopes,status,last_used_at`). Scopes: `leads:read,leads:write,
  contacts:read,contacts:write,deals:read,deals:write,invoices:read,reports:read`.
  `POST /api/developer/api-keys/{id}/revoke` (or DELETE).
  Key auth: header `X-API-Key` → `GET /api/developer/whoami`,
  `GET /api/developer/leads` (needs `leads:read`). Revoked/expired → 403.
- Webhooks: `GET/POST /api/developer/webhooks` `{name,url,events[]}` →
  create returns `signing_secret` **once** (list shows `secret_masked`).
  `PATCH/DELETE /api/developer/webhooks/{id}`,
  `POST /api/developer/webhooks/{id}/test` → queued delivery (201),
  `GET /api/developer/webhooks/deliveries` → `{event,url,payload,status:
  "queued",attempts,note}`. Deliveries are queued records only; this API
  does not claim any HTTP delivery happened.
- Connected AI apps (OAuth-like): `GET/POST /api/developer/connected-apps`
  `{name,scopes[]}` → `{client_id, client_secret (once),
  status:"pending_approval"}`; `POST .../{id}/approve` → `{access_token
  (once), status:"approved"}`; `POST .../{id}/revoke`.
  App auth: header `X-App-Token` (or Bearer) → `GET /api/developer/app/whoami`.
- Sensitive resources (`api_keys, webhooks, connected_apps, integrations,
  ai_proposals, credit ledger, executions, deliveries`) are **not** exposed
  via generic `/api/resources/*` (404).

## Integrations
- `GET /api/integrations` → full catalog merged with tenant state:
  NOVA ERP/Identity/E-Commerce/E-Invoicing/Construction/People/Logistics/
  Procurement, DZ PASS (independent Algerian platform, **not** a NOVA
  product — see `note`), Gmail, Outlook, Google Sheets/Calendar/Meet,
  Stripe, WhatsApp, Meta Lead Ads, Twilio, Mailchimp, Zoom, Zapier, Make,
  Slack, Teams, HubSpot/Salesforce import, QuickBooks, Xero.
  Each: `{key,name,category,description,nova_product,status,enabled,config,
  secrets_masked,verified,status_note}`.
- `POST /api/integrations/{key}/request-enable` `{config:{non-secret},
  secrets:{...}, verified?}` → `pending_approval`. Secrets are stored only
  hashed + masked (`••••1234`), never returned.
- `POST /api/integrations/{key}/approve` (manager) → honest status:
  `live` **only** if credentials were supplied **and** verified flag set,
  otherwise `configured_mock`. `POST .../reject`, `POST .../disable`.

## Billing & usage (no live payment claim)
- `GET /api/billing/plans` → plans + `credit_packs`;
  `GET /api/billing/credit-packs`.
- `GET /api/billing/subscription` → `{plan,status:trial|active|self_hosted,
  trial_ends_at,plan_detail,payment_provider_configured,note}`.
- `GET /api/billing/usage` → `{usage:{seats,seats_included,leads,
  leads_included,contacts,accounts,deals,invoices,ai_credits_balance,
  ai_credits_used,ai_credits_monthly_included}, subscription}`.
- `POST /api/billing/checkout` `{plan}` or `{credit_pack}` (manager) →
  `{status:"not_configured", checkout_url:null, message}` until a billing
  provider is configured; no payment is taken and nothing is granted.

## Forgot / reset password, Google OAuth, trial no-card
- `POST /api/auth/forgot-password` `{email}` (alias
  `/api/auth/password-reset/request`) → always 200, enumeration-safe:
  `{ok:true, message, delivery_status, email_delivery:{configured,status}}`.
  The reset token (random, stored only as sha256 hash, 60-min expiry via
  `PASSWORD_RESET_TTL_MINUTES`, single-use) is **never in the response**; it
  leaves only via a configured mailer (`SMTP_HOST`+`SMTP_FROM` env, optional
  `SMTP_PORT/SMTP_TLS/SMTP_USERNAME/SMTP_PASSWORD/APP_PUBLIC_URL`). Without a
  mailer, `delivery_status:"not_configured"` and the message honestly says
  no email was sent; with one, `"sent_if_account_exists"`. In dev/test only,
  tests can read the token via the in-code hook
  `app.main.get_password_reset_token_for_test(email)` (not an API).
- `POST /api/auth/reset-password` `{token, new_password}` (alias
  `/api/auth/password-reset/confirm`) → `{ok:true,message,note}`;
  invalid/expired/reused token 400, short password 422. Existing stateless
  JWTs remain valid until expiry (noted in response).
- `GET /api/auth/google/config` (alias `/api/auth/google/status`) →
  `{provider:"google", status:"not_configured"|"configured", configured,
  live:false, client_id, redirect_uris, scopes, authorize_url,
  callback_implemented:false, message}`. `not_configured` unless
  `GOOGLE_OAUTH_CLIENT_ID` + `GOOGLE_OAUTH_CLIENT_SECRET` +
  `GOOGLE_OAUTH_REDIRECT_URIS` are all set; the secret is never returned and
  Google login is not claimed live (callback not implemented:
  `POST /api/auth/google/callback` → 503 unconfigured / 501 configured).
  Also exposed as `google_oauth` in `GET /api/config`.
- Trial no-card: register/login responses, `company`, `GET /api/config`,
  billing subscription and the trial plan all carry
  `no_card_required:true, card_required:false` plus
  `trial:{is_trial,trial_days:14,trial_ends_at,no_card_required,card_required}`.

## Migration
Alembic head `0003_password_reset` (down: `0002_enhancements`): adds
`users.password_reset_token_hash` + `users.password_reset_expires_at`.
`0002_enhancements` (down: `0001_initial`): adds
`companies.business_mode` (default `b2b`) and tables `contacts, accounts,
custom_fields, lead_forms, sales_targets, automation_rules,
automation_executions, api_keys, webhooks, webhook_deliveries,
connected_apps, tenant_integrations, ai_proposals, ai_credit_ledger,
import_jobs`. Currency columns already existed from `0001`. Migration is
idempotent for fresh databases and reversible.
