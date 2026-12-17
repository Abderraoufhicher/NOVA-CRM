"""NOVA CRM API — independent NOVA product.

Tenant-scoped CRM: leads -> deals (customizable pipeline) -> quotations ->
invoices -> payments with accountant confirmation. Money is Decimal in the
database and strings in JSON. Sales agents are owner-scoped for leads/deals
and see only payments they recorded. NOVA Identity (client `nova-crm`) is an
optional relying party; a central account alone grants no company or role.
"""
import csv, hashlib, io, json, os, re, secrets, time
from collections import defaultdict
from datetime import datetime, timezone, timedelta, date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import urlencode

from fastapi import FastAPI, APIRouter, Depends, HTTPException, Request, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy import or_
from sqlalchemy.orm import Session

from .config import (ROLES, TENANT_ROLES, READ_ONLY_ROLES, UNSCOPED_ROLES,
                     DEFAULT_PIPELINE_STAGES, FEATURE_CATALOG, FEATURE_KEYS,
                     CORS_ORIGINS, AUTH_RATE_LIMIT, HOSTING_MODE, identity_config)
from .db import get_db, Base, engine, SessionLocal
from .models import Company, User, AuditLog, Notification, RESOURCES, RESOURCE_MODELS
from .security import hash_password, verify_password, create_jwt, decode_jwt, pkce_pair
from .pdf import make_pdf
from . import identity as idp
from .catalogs import (CURRENCIES, CURRENCY_CODES, CURRENCY_BY_CODE,
                       INTEGRATION_CATALOG, INTEGRATION_KEYS, INTEGRATION_BY_KEY,
                       PLANS, CREDIT_PACKS, AI_CREDIT_COSTS, TRIAL_AI_CREDITS,
                       API_KEY_SCOPES)

app = FastAPI(title="NOVA CRM API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])
router = APIRouter()

COLUMN_FIELDS = {"owner_id", "customer_id", "lead_id", "deal_id", "quotation_id",
                 "invoice_id", "parent_id", "reference_id", "assigned_user_id",
                 "recorded_by", "confirmed_by", "status", "stage", "code", "name",
                 "title", "description", "email", "phone", "currency", "amount",
                 "total_amount", "subtotal", "discount_amount", "tax_amount",
                 "paid_amount", "outstanding_amount", "quantity", "unit_price",
                 "probability", "sort_order", "due_date", "issue_date", "valid_until",
                 "idempotency_key"}
MONEY_FIELDS = {"amount", "total_amount", "subtotal", "discount_amount", "tax_amount",
                "paid_amount", "outstanding_amount", "unit_price"}
# Data keys that mirror money/derived values; server recomputes them.
DERIVED_DATA_KEYS = {"paid_amount", "outstanding_amount", "outstanding", "paid"}
DEFAULT_STATUS = {"leads": "new", "deals": "open", "customers": "active",
                  "activities": "pending", "quotations": "draft",
                  "quotation_items": "active", "invoices": "issued",
                  "payments": "pending_confirmation", "pipeline_stages": "active",
                  "feature_flags": "disabled",
                  "contacts": "active", "accounts": "active",
                  "custom_fields": "active", "lead_forms": "active",
                  "sales_targets": "active", "automation_rules": "enabled",
                  "automation_executions": "completed", "api_keys": "active",
                  "webhooks": "active", "webhook_deliveries": "queued",
                  "connected_apps": "pending_approval",
                  "tenant_integrations": "pending_approval",
                  "ai_proposals": "pending_approval",
                  "ai_credit_ledger": "posted", "import_jobs": "completed"}
CODE_PREFIX = {"leads": "LEAD", "deals": "DEAL", "customers": "CUST",
               "quotations": "Q", "invoices": "INV", "payments": "PAY",
               "activities": "ACT", "contacts": "CON", "accounts": "ACC",
               "lead_forms": "FORM", "sales_targets": "TGT",
               "automation_rules": "AUTO", "import_jobs": "IMP"}
# Resources that must never be exposed through generic CRUD (secrets,
# approval gates, ledgers). Dedicated endpoints only.
SENSITIVE_RESOURCES = {"api_keys", "webhooks", "webhook_deliveries",
                       "connected_apps", "tenant_integrations",
                       "ai_credit_ledger", "automation_executions",
                       "ai_proposals"}
MONEY_RESOURCES = {"leads", "deals", "quotations", "invoices", "payments",
                   "sales_targets"}
REF_RESOURCES = {"customer_id": "customers", "lead_id": "leads", "deal_id": "deals",
                 "quotation_id": "quotations", "invoice_id": "invoices"}
_rate = defaultdict(list)

def D(v, default="0"):
    try:
        return Decimal(str(v)) if v is not None and v != "" else Decimal(default)
    except (InvalidOperation, ValueError):
        raise HTTPException(422, f"Invalid decimal value: {v!r}")

def money(v):
    return str(D(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

def parse_date(v):
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise HTTPException(422, f"Invalid date: {v!r} (expected YYYY-MM-DD)")

def data_of(obj):
    try:
        return json.loads(obj.data or "{}")
    except Exception:
        return {}

# ---------- audit (hash-chained) & notifications ----------
def audit(db, user, action, resource, rid=None, detail=""):
    company_id = getattr(user, "company_id", None)
    prev = ""
    if company_id:
        last = db.query(AuditLog).filter(AuditLog.company_id == company_id) \
                 .order_by(AuditLog.id.desc()).first()
        prev = last.entry_hash if last else ""
    ts = datetime.now(timezone.utc).isoformat()
    raw = "|".join([prev, str(company_id), str(getattr(user, "id", None)),
                    action, resource, str(rid), str(detail)[:500], ts])
    entry = AuditLog(company_id=company_id, user_id=getattr(user, "id", None),
                     actor_email=getattr(user, "email", "") or "", action=action,
                     resource=resource, resource_id=rid, detail=str(detail)[:500],
                     prev_hash=prev, entry_hash=hashlib.sha256(raw.encode()).hexdigest())
    db.add(entry)
    return entry

def notify(db, company_id, title, body="", user_id=None, type_="info", resource="", rid=None):
    n = Notification(company_id=company_id, user_id=user_id, title=title, body=body,
                     type=type_, resource=resource, resource_id=rid)
    db.add(n)
    return n

def notify_roles(db, company_id, roles, title, body="", type_="info", resource="", rid=None, exclude=None):
    for u in db.query(User).filter(User.company_id == company_id,
                                   User.role.in_(roles), User.status == "active").all():
        if exclude and u.id == exclude:
            continue
        notify(db, company_id, title, body, user_id=u.id, type_=type_, resource=resource, rid=rid)

# ---------- serialization ----------
TRIAL_DAYS = 14

def trial_out(c):
    """Trial terms: no card is ever required to start (or keep) a trial."""
    is_trial = bool(c) and c.plan == "trial"
    trial_ends = None
    if is_trial and c.created_at:
        trial_ends = (c.created_at + timedelta(days=TRIAL_DAYS)).date().isoformat()
    return {"is_trial": is_trial, "trial_days": TRIAL_DAYS,
            "trial_ends_at": trial_ends,
            "no_card_required": True, "card_required": False}

def company_out(c):
    if not c:
        return None
    s = c.settings_dict()
    return {"id": c.id, "name": c.name, "company_name": c.name, "slug": c.slug,
            "trial": trial_out(c), "no_card_required": True,
            "card_required": False,
            "hosting_mode": c.hosting_mode, "plan": c.plan,
            "business_mode": getattr(c, "business_mode", None) or "b2b",
            "entitlements": c.entitlements_list(), "language": c.language,
            "currency": c.currency, "default_currency": c.currency,
            "timezone": c.timezone,
            "logo": c.logo_url, "logo_url": c.logo_url, "status": c.status,
            "allow_self_confirm": bool(s.get("allow_self_confirm", False)),
            "branding": s.get("branding", {}), "settings": s,
            "created_at": c.created_at.isoformat() if c.created_at else None}

def user_out(u, company=None):
    return {"id": u.id, "email": u.email, "name": u.name, "full_name": u.name,
            "role": u.role, "status": u.status, "active": u.status == "active",
            "is_active": u.status == "active", "company_id": u.company_id,
            "language": u.language, "pending": u.company_id is None and u.role == "pending",
            "company": company_out(company) if company else None,
            "created_at": u.created_at.isoformat() if u.created_at else None}

def confirmed_paid(db, company_id, invoice_id):
    rows = db.query(RESOURCE_MODELS["payments"]).filter(
        RESOURCE_MODELS["payments"].company_id == company_id,
        RESOURCE_MODELS["payments"].invoice_id == invoice_id,
        RESOURCE_MODELS["payments"].status == "confirmed").all()
    return sum((D(r.amount or 0) for r in rows), Decimal(0))

def invoice_totals(db, inv):
    total = D(inv.total_amount if inv.total_amount is not None else inv.amount or 0)
    paid = confirmed_paid(db, inv.company_id, inv.id)
    return total, paid, total - paid

def serialize(obj, db=None, resource=None):
    if obj is None:
        return None
    out = {k: v for k, v in data_of(obj).items() if not k.startswith("_")}
    for f in ["id", "company_id", "owner_id", "customer_id", "lead_id", "deal_id",
              "quotation_id", "invoice_id", "parent_id", "reference_id",
              "assigned_user_id", "recorded_by", "confirmed_by", "status", "stage",
              "code", "name", "title", "description", "email", "phone", "currency",
              "probability", "sort_order", "due_date", "issue_date", "valid_until",
              "idempotency_key", "created_by"]:
        out[f] = getattr(obj, f)
    for f in MONEY_FIELDS | {"quantity"}:
        v = getattr(obj, f)
        out[f] = money(v) if v is not None else None
    out["created_at"] = obj.created_at.isoformat() if obj.created_at else None
    out["updated_at"] = obj.updated_at.isoformat() if obj.updated_at else None
    # friendly aliases
    if resource in ("deals", "leads"):
        out["value"] = out.get("amount") or out.get("total_amount")
    if resource == "customers":
        out.setdefault("company_name", obj.name)
    if resource == "quotations" and db is not None:
        items = quotation_items(db, obj)
        out["items"] = [serialize(i, db, "quotation_items") for i in items]
    if resource == "invoices" and db is not None:
        total, paid, outstanding = invoice_totals(db, obj)
        out["total_amount"] = money(total); out["amount"] = money(total)
        out["paid_amount"] = money(paid); out["paid"] = money(paid)
        out["outstanding_amount"] = money(outstanding); out["outstanding"] = money(outstanding)
        due = parse_date(obj.due_date) if obj.due_date else None
        days = (date.today() - due).days if due else 0
        out["is_overdue"] = bool(due and days > 0 and outstanding > 0
                                 and obj.status not in ("paid", "cancelled", "draft"))
        out["days_overdue"] = days if out["is_overdue"] else 0
    return out

def quotation_items(db, quotation):
    model = RESOURCE_MODELS["quotation_items"]
    return db.query(model).filter(model.company_id == quotation.company_id,
                                  model.quotation_id == quotation.id) \
             .order_by(model.id).all()

# ---------- auth deps ----------
def current_user(request: Request, db: Session = Depends(get_db)):
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(401, "Missing bearer token")
    payload = decode_jwt(auth[7:].strip())
    if not payload:
        raise HTTPException(401, "Invalid or expired token")
    user = db.query(User).filter(User.id == int(payload["sub"])).first()
    if not user or user.status == "disabled":
        raise HTTPException(401, "User not found or disabled")
    return user

def require_company(user=Depends(current_user), db: Session = Depends(get_db)):
    if user.role == "platform_admin":
        raise HTTPException(403, "Platform administrators have no access to tenant business data")
    if not user.company_id or user.status == "pending":
        raise HTTPException(403, "Account is pending: no company assigned. An administrator must assign a company and role.")
    if user.status == "invited":
        raise HTTPException(403, "Invitation not accepted yet")
    company = db.query(Company).filter(Company.id == user.company_id).first()
    if not company:
        raise HTTPException(403, "Company not found")
    if "crm" not in company.entitlements_list():
        raise HTTPException(403, "Company plan does not include the crm entitlement")
    return user

def get_company(db, user):
    return db.query(Company).filter(Company.id == user.company_id).first()

def rate_limit(request: Request, identifier: str):
    key = f"{request.client.host if request.client else '?'}:{(identifier or '').lower()}"
    now_ts = time.time()
    _rate[key] = [t for t in _rate[key] if now_ts - t < 60]
    if len(_rate[key]) >= AUTH_RATE_LIMIT:
        raise HTTPException(429, "Too many authentication attempts; try again later")
    _rate[key].append(now_ts)

def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:80] or "company"

def auth_response(user, company):
    token = create_jwt(user.id, user.company_id, user.role)
    return {"token": token, "access_token": token, "token_type": "bearer",
            "trial": trial_out(company), "no_card_required": True,
            "card_required": False,
            "user": user_out(user, company), "company": company_out(company)}

# ---------- seeding ----------
def seed_company(db, company, user):
    for i, s in enumerate(DEFAULT_PIPELINE_STAGES):
        db.add(RESOURCE_MODELS["pipeline_stages"](
            company_id=company.id, created_by=user.id, owner_id=user.id,
            name=s["name"], title=s["name"], stage=s["name"], status="active",
            sort_order=i, probability=s["probability"],
            data=json.dumps({"is_won": bool(s.get("is_won")), "is_lost": bool(s.get("is_lost")),
                             "is_closed": bool(s.get("is_closed")), "color": s["color"]})))
    for i, f in enumerate(FEATURE_CATALOG):
        db.add(RESOURCE_MODELS["feature_flags"](
            company_id=company.id, created_by=user.id, owner_id=user.id,
            code=f["key"], name=f["name"], title=f["name"], status="disabled",
            sort_order=i, description=f["description"],
            data=json.dumps({"key": f["key"], "enabled": False,
                             "description": f["description"]})))
    # Trial AI credits (deterministic local assistant; ledger is the truth).
    db.add(RESOURCE_MODELS["ai_credit_ledger"](
        company_id=company.id, created_by=user.id, owner_id=user.id,
        name="Trial AI credits grant", title="Trial AI credits grant",
        status="posted", amount=Decimal(TRIAL_AI_CREDITS),
        data=json.dumps({"kind": "grant", "credits": TRIAL_AI_CREDITS,
                         "reason": "trial_grant"})))

# ---------- health / config ----------
@app.get("/health")
def health():
    return {"status": "ok", "service": "nova-crm"}

@app.get("/ready")
def ready(db: Session = Depends(get_db)):
    db.execute(__import__("sqlalchemy").text("SELECT 1"))
    return {"status": "ready"}

def sso_public_config():
    cfg = identity_config()
    return {"enabled": cfg["enabled"], "client_id": cfg["client_id"],
            "audience": cfg["audience"], "issuer": cfg["issuer"] or None,
            "jwks_url": cfg["jwks_url"] or None,
            "redirect_uris": cfg["redirect_uris"],
            "message": None if cfg["enabled"] else
            "NOVA Identity not configured; local login remains available"}

def google_oauth_config():
    """Google OAuth adapter status. Honest: not_configured unless
    GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET and
    GOOGLE_OAUTH_REDIRECT_URIS are all set in the environment. Even then
    this only exposes the authorize URL; the callback/token exchange is
    not implemented, so live login is never claimed. The client secret
    is never returned."""
    client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    has_secret = bool(os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip())
    redirect_uris = [u.strip() for u in
                     os.getenv("GOOGLE_OAUTH_REDIRECT_URIS", "").split(",")
                     if u.strip()]
    configured = bool(client_id and has_secret and redirect_uris)
    authorize_url = None
    if configured:
        params = {"client_id": client_id, "redirect_uri": redirect_uris[0],
                  "response_type": "code", "scope": "openid email profile",
                  "access_type": "online", "prompt": "select_account",
                  "state": secrets.token_urlsafe(24)}
        authorize_url = ("https://accounts.google.com/o/oauth2/v2/auth?"
                         + urlencode(params))
    return {"provider": "google", "configured": configured,
            "enabled": configured, "live": False,
            "status": "configured" if configured else "not_configured",
            "client_id": client_id or None,
            "redirect_uris": redirect_uris,
            "scopes": ["openid", "email", "profile"],
            "authorize_url": authorize_url, "login_url": authorize_url,
            "callback_implemented": False,
            "message": ("Google OAuth credentials are configured; the "
                        "authorize URL is available but the callback/token "
                        "exchange is not implemented yet, so Google login "
                        "is not live. Use local login or NOVA Identity.")
                       if configured else
                       ("Google OAuth is not configured (set "
                        "GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET "
                        "and GOOGLE_OAUTH_REDIRECT_URIS). Use local login "
                        "or NOVA Identity.")}

@router.get("/auth/google/config")
@router.get("/auth/google/status")
def google_config():
    return google_oauth_config()

@router.post("/auth/google/callback")
def google_callback(payload: dict = None):
    cfg = google_oauth_config()
    if not cfg["configured"]:
        raise HTTPException(503, cfg["message"])
    raise HTTPException(501, "Google OAuth callback/token exchange is not "
                             "implemented yet; Google login is not live.")

@router.get("/config")
def config():
    return {"product": "nova-crm", "name": "NOVA CRM", "version": "1.0.0",
            "hosting": {"mode": HOSTING_MODE, "modes": ["cloud", "self_hosted"],
                        "dual_hosting": True},
            "hosting_mode": HOSTING_MODE,
            "trial": {"trial_days": TRIAL_DAYS, "no_card_required": True,
                      "card_required": False},
            "google_oauth": google_oauth_config(),
            "identity": sso_public_config(), "sso": sso_public_config(),
            "roles": ROLES, "languages": ["ar", "en", "fr"],
            "business_modes": ["b2b", "b2c"],
            "currencies": [c["code"] for c in CURRENCIES],
            "features": FEATURE_KEYS,
            "pipeline_stages": [s["name"] for s in DEFAULT_PIPELINE_STAGES]}

# ---------- auth (local) ----------
@router.post("/auth/register", status_code=201)
def register(payload: dict, request: Request, db: Session = Depends(get_db)):
    rate_limit(request, payload.get("email", ""))
    email = (payload.get("email") or "").strip().lower()
    password = payload.get("password") or ""
    company_name = (payload.get("company_name") or payload.get("company") or "").strip()
    full_name = payload.get("full_name") or payload.get("name") or ""
    if not email or "@" not in email or len(password) < 8 or not company_name:
        raise HTTPException(422, "company_name, email and password (>=8 chars) are required")
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "Email already registered")
    hosting = payload.get("hosting_mode", "cloud")
    if hosting not in ("cloud", "self_hosted"):
        raise HTTPException(422, "hosting_mode must be cloud or self_hosted")
    language = (payload.get("language") or "ar").lower()
    if language not in ("ar", "en", "fr"):
        raise HTTPException(422, "language must be ar, en or fr")
    business_mode = (payload.get("business_mode") or "b2b").lower()
    if business_mode not in ("b2b", "b2c"):
        raise HTTPException(422, "business_mode must be b2b or b2c")
    currency = (payload.get("currency") or payload.get("default_currency")
                or "USD").upper()
    if currency not in CURRENCY_CODES:
        raise HTTPException(422, f"Unknown currency {currency!r}")
    base_slug = slugify(payload.get("slug") or company_name)
    slug, n = base_slug, 1
    while db.query(Company).filter(Company.slug == slug).first():
        n += 1
        slug = f"{base_slug}-{n}"
    settings = {"allow_self_confirm": False, "branding": {},
                "auto_score": True, "ai_actions_enabled": True,
                "ai_external_consent": False}
    company = Company(name=company_name, slug=slug, hosting_mode=hosting,
                      business_mode=business_mode,
                      plan="self_hosted" if hosting == "self_hosted" else "trial",
                      entitlements=json.dumps(["crm"]), language=language,
                      currency=currency,
                      timezone=payload.get("timezone", "UTC"),
                      settings=json.dumps(settings))
    db.add(company); db.flush()
    user = User(company_id=company.id, email=email, name=full_name,
                password_hash=hash_password(password), role="company_manager",
                status="active", language=language)
    db.add(user); db.flush()
    seed_company(db, company, user)
    audit(db, user, "register", "companies", company.id, company_name)
    db.commit(); db.refresh(user); db.refresh(company)
    return auth_response(user, company)

@router.post("/auth/login")
def login(payload: dict, request: Request, db: Session = Depends(get_db)):
    email = (payload.get("email") or "").strip().lower()
    rate_limit(request, email)
    user = db.query(User).filter(User.email == email).first()
    if not user or not user.password_hash or \
            not verify_password(payload.get("password") or "", user.password_hash):
        raise HTTPException(401, "Incorrect email or password")
    if user.status == "disabled":
        raise HTTPException(403, "Account disabled")
    company = get_company(db, user) if user.company_id else None
    return auth_response(user, company)

@router.get("/auth/me")
def me(user=Depends(current_user), db: Session = Depends(get_db)):
    company = get_company(db, user) if user.company_id else None
    out = user_out(user, company)
    return {**out, "user": out, "company": company_out(company), "roles": ROLES}

# ---------- forgot / reset password ----------
# Token is random, stored only as sha256 hash with expiry, single-use.
# It leaves the server ONLY through a configured mailer (SMTP env or a
# PASSWORD_RESET_MAILER callable injected by deployment code); it is
# never in an API response. In development/test only, the plaintext is
# kept in an in-memory test hook (get_password_reset_token_for_test)
# so tests can complete the flow. Responses are enumeration-safe:
# identical shape whether or not the account exists, and the delivery
# status reflects mailer configuration, not account existence.
PASSWORD_RESET_MAILER = None  # callable(email, token, user) -> None
_password_reset_test_tokens = {}

def _reset_test_hook_enabled():
    env = (os.getenv("APP_ENV") or "development").lower()
    return env in ("development", "dev", "test", "testing") \
        or os.getenv("PASSWORD_RESET_TEST_HOOK") == "1"

def get_password_reset_token_for_test(email):
    """Test hook (dev/test only); never exposed via the API."""
    if not _reset_test_hook_enabled():
        return None
    return _password_reset_test_tokens.get((email or "").strip().lower())

def clear_password_reset_test_tokens():
    _password_reset_test_tokens.clear()

def _mailer_configured():
    return PASSWORD_RESET_MAILER is not None or bool(
        os.getenv("SMTP_HOST") and os.getenv("SMTP_FROM"))

def _deliver_password_reset(email, token, user):
    """Returns True only if a configured mailer actually accepted it."""
    if PASSWORD_RESET_MAILER is not None:
        PASSWORD_RESET_MAILER(email, token, user)
        return True
    host, sender = os.getenv("SMTP_HOST"), os.getenv("SMTP_FROM")
    if not (host and sender):
        return False
    import smtplib
    from email.message import EmailMessage
    base = os.getenv("APP_PUBLIC_URL", "").rstrip("/")
    link = f"{base}/reset-password?token={token}" if base else token
    msg = EmailMessage()
    msg["Subject"] = "NOVA CRM password reset"
    msg["From"] = sender
    msg["To"] = email
    msg.set_content("A password reset was requested for your NOVA CRM "
                    f"account. Use this link/token within "
                    f"{os.getenv('PASSWORD_RESET_TTL_MINUTES', '60')} "
                    f"minutes:\n\n{link}\n\nIf you did not request this, "
                    "ignore this email.")
    port = int(os.getenv("SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=15) as smtp:
        if os.getenv("SMTP_TLS", "1") == "1":
            smtp.starttls()
        if os.getenv("SMTP_USERNAME"):
            smtp.login(os.getenv("SMTP_USERNAME"),
                       os.getenv("SMTP_PASSWORD", ""))
        smtp.send_message(msg)
    return True

@router.post("/auth/forgot-password")
@router.post("/auth/password-reset/request")
def forgot_password(payload: dict, request: Request,
                    db: Session = Depends(get_db)):
    email = (payload.get("email") or "").strip().lower()
    rate_limit(request, f"forgot:{email}")
    configured = _mailer_configured()
    user = db.query(User).filter(User.email == email).first() if email else None
    if user and user.password_hash and user.status != "disabled":
        token = secrets.token_urlsafe(32)
        ttl = int(os.getenv("PASSWORD_RESET_TTL_MINUTES", "60"))
        user.password_reset_token_hash = hashlib.sha256(
            token.encode()).hexdigest()
        user.password_reset_expires_at = datetime.now(timezone.utc) \
            + timedelta(minutes=ttl)
        if _reset_test_hook_enabled():
            _password_reset_test_tokens[email] = token
        delivered = False
        if configured:
            try:
                delivered = _deliver_password_reset(email, token, user)
            except Exception:
                delivered = False  # never claim a send that failed
        audit(db, user, "password_reset_requested", "users", user.id,
              f"mailer_configured={configured} delivered={delivered}")
        db.commit()
    # Enumeration-safe, honest about delivery configuration.
    if configured:
        delivery_status = "sent_if_account_exists"
        message = ("If an account exists for this email, a password reset "
                   "link has been sent via the configured mailer.")
    else:
        delivery_status = "not_configured"
        message = ("If an account exists for this email, a reset token was "
                   "created, but email delivery is not configured on this "
                   "server (set SMTP_HOST/SMTP_FROM), so no email was sent. "
                   "Contact your administrator.")
    return {"ok": True, "message": message,
            "delivery_status": delivery_status,
            "email_delivery": {"configured": configured,
                               "status": delivery_status}}

@router.post("/auth/reset-password")
@router.post("/auth/password-reset/confirm")
def reset_password(payload: dict, request: Request,
                   db: Session = Depends(get_db)):
    rate_limit(request, "reset-password")
    token = payload.get("token") or payload.get("reset_token") or ""
    new_password = payload.get("new_password") or payload.get("password") or ""
    if not token:
        raise HTTPException(422, "token is required")
    if len(new_password) < 8:
        raise HTTPException(422, "new_password must be >=8 chars")
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    user = db.query(User).filter(
        User.password_reset_token_hash == token_hash).first()
    if not user or user.status == "disabled":
        raise HTTPException(400, "Invalid or expired reset token")
    expires = user.password_reset_expires_at
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if not expires or expires < datetime.now(timezone.utc):
        user.password_reset_token_hash = None
        user.password_reset_expires_at = None
        db.commit()
        raise HTTPException(400, "Invalid or expired reset token")
    user.password_hash = hash_password(new_password)
    user.password_reset_token_hash = None  # single-use
    user.password_reset_expires_at = None
    _password_reset_test_tokens.pop(user.email, None)
    audit(db, user, "password_reset_completed", "users", user.id, "")
    db.commit()
    return {"ok": True,
            "message": "Password updated. Log in with your new password.",
            "note": "Existing stateless JWT sessions remain valid until "
                    "they expire."}

# ---------- NOVA Identity SSO (client nova-crm) ----------
@router.get("/auth/sso/config")
def sso_config(redirect_uri: str = ""):
    cfg = identity_config()
    base = sso_public_config()
    if not cfg["enabled"]:
        return {**base, "authorize_url": None, "login_url": None}
    try:
        doc = idp.discovery(cfg, strict=True)
        base["available"] = True
        base["authorization_endpoint"] = doc["authorization_endpoint"]
    except idp.IdentityUnavailable as e:
        base["available"] = False
        base["message"] = str(e)
    return base

@router.get("/auth/sso/login-url")
def sso_login_url(redirect_uri: str = ""):
    cfg = identity_config()
    if not cfg["enabled"]:
        return {"enabled": False, "client_id": cfg["client_id"],
                "audience": cfg["audience"], "issuer": None,
                "authorize_url": None, "login_url": None, "url": None,
                "message": "NOVA Identity not configured; local login remains available"}
    redirect = redirect_uri or (cfg["redirect_uris"][0] if cfg["redirect_uris"] else "")
    if cfg["redirect_uris"] and redirect not in cfg["redirect_uris"]:
        raise HTTPException(400, "redirect_uri is not in the allowlist")
    try:
        doc = idp.discovery(cfg, strict=True)
    except idp.IdentityUnavailable as e:
        raise HTTPException(503, str(e))
    verifier, challenge = pkce_pair()
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    params = {"response_type": "code", "client_id": cfg["client_id"],
              "redirect_uri": redirect, "scope": "openid profile email",
              "state": state, "nonce": nonce, "code_challenge": challenge,
              "code_challenge_method": "S256", "audience": cfg["audience"]}
    url = f"{doc['authorization_endpoint']}?{urlencode(params)}"
    return {"enabled": True, "issuer": cfg["issuer"], "client_id": cfg["client_id"],
            "audience": cfg["audience"], "jwks_url": cfg["jwks_url"],
            "authorize_url": url, "login_url": url, "url": url,
            "code_verifier": verifier, "code_challenge": challenge,
            "code_challenge_method": "S256", "state": state, "nonce": nonce,
            "redirect_uri": redirect}

@router.post("/auth/sso/callback")
def sso_callback(payload: dict, request: Request, db: Session = Depends(get_db)):
    cfg = identity_config()
    if not cfg["enabled"]:
        raise HTTPException(503, "NOVA Identity is not configured; use local login")
    rate_limit(request, "sso")
    redirect_uri = payload.get("redirect_uri") or ""
    if cfg["redirect_uris"] and payload.get("code") and redirect_uri not in cfg["redirect_uris"]:
        raise HTTPException(400, "redirect_uri is not in the allowlist")
    nonce = payload.get("nonce") or payload.get("expected_nonce")
    tokens = {}
    try:
        if payload.get("id_token"):
            claims = idp.validate_rs256(payload["id_token"], cfg, expected_nonce=nonce)
        else:
            if not payload.get("code") or not payload.get("code_verifier"):
                raise HTTPException(422, "code and code_verifier are required")
            tokens = idp.exchange_code(payload["code"], payload["code_verifier"],
                                       redirect_uri, cfg)
            id_token = tokens.get("id_token")
            if not id_token:
                raise idp.IdentityInvalid("Identity returned no ID token")
            claims = idp.validate_rs256(id_token, cfg, expected_nonce=nonce)
            access = tokens.get("access_token")
            if access and access != id_token and access.count(".") == 2:
                idp.validate_rs256(access, cfg)
    except idp.IdentityUnavailable as e:
        raise HTTPException(503, f"{e}. Existing local sessions remain valid until expiry; local login is available.")
    except idp.IdentityInvalid as e:
        raise HTTPException(401, str(e))
    iss, sub = claims["iss"], str(claims["sub"])
    user = db.query(User).filter(User.identity_iss == iss,
                                 User.identity_sub == sub).first()
    if not user:
        email = (claims.get("email") or f"{sub}@identity.invalid").lower()
        existing = db.query(User).filter(User.email == email).first()
        if existing and claims.get("email_verified"):
            existing.identity_iss, existing.identity_sub = iss, sub
            user = existing
        else:
            # NEVER auto-grant: new SSO users are pending, no company/role.
            if existing:  # unverified email collision: do not link or reuse
                email = f"{sub}@identity.invalid"
            user = User(company_id=None, email=email,
                        name=claims.get("name", ""), password_hash="",
                        role="pending", status="pending",
                        identity_iss=iss, identity_sub=sub)
            db.add(user)
        db.commit(); db.refresh(user)
    if user.status == "disabled":
        raise HTTPException(403, "Account disabled")
    company = get_company(db, user) if user.company_id else None
    return {**auth_response(user, company), "pending": user.company_id is None,
            "identity_refresh_token": tokens.get("refresh_token")}

@router.post("/auth/sso/logout")
def sso_logout(payload: dict):
    cfg = identity_config()
    token = payload.get("refresh_token") or payload.get("token") or ""
    if not cfg["enabled"] or not token:
        return {"revoked": False, "local_only": True,
                "message": "Local session discarded by client; no Identity revocation performed"}
    try:
        idp.revoke(token, cfg)
    except idp.IdentityUnavailable as e:
        raise HTTPException(503, str(e))
    except idp.IdentityInvalid as e:
        raise HTTPException(401, str(e))
    return {"revoked": True, "local_only": False}

# ---------- generic tenant resources ----------
def normalize(resource: str):
    name = resource.replace("-", "_")
    if name not in RESOURCE_MODELS or name in SENSITIVE_RESOURCES:
        raise HTTPException(404, f"Unknown resource {resource}")
    return name

def can_write(user, resource):
    if user.role in READ_ONLY_ROLES or user.role == "platform_admin":
        return False
    if user.role == "company_manager":
        return True
    return user.role in RESOURCES.get(resource, [])

def require_write(user, resource):
    if not can_write(user, resource):
        raise HTTPException(403, f"Role {user.role} cannot write {resource}")

def scope_query(db, user, resource, q):
    model = RESOURCE_MODELS[resource]
    q = q.filter(model.company_id == user.company_id)
    if user.role == "sales_agent":
        if resource in ("leads", "deals"):
            q = q.filter(or_(model.owner_id == user.id, model.created_by == user.id))
        elif resource == "payments":
            q = q.filter(or_(model.recorded_by == user.id, model.created_by == user.id))
    return q

def get_obj(db, user, resource, rid):
    model = RESOURCE_MODELS[resource]
    obj = scope_query(db, user, resource, db.query(model)).filter(model.id == rid).first()
    if not obj:
        raise HTTPException(404, f"{resource[:-1] if resource.endswith('s') else resource} not found")
    return obj

def all_objs(db, user, resource):
    return scope_query(db, user, resource, db.query(RESOURCE_MODELS[resource])) \
        .order_by(RESOURCE_MODELS[resource].id).all()

def tenant_objs(db, company_id, resource):
    model = RESOURCE_MODELS[resource]
    return db.query(model).filter(model.company_id == company_id).order_by(model.id).all()

def validate_refs(db, user, payload):
    for field, resource in REF_RESOURCES.items():
        rid = payload.get(field)
        if rid:
            model = RESOURCE_MODELS[resource]
            if not db.query(model).filter(model.company_id == user.company_id,
                                          model.id == rid).first():
                raise HTTPException(404, f"{resource[:-1]} not found")
    owner_id = payload.get("owner_id") or payload.get("assigned_user_id")
    if owner_id:
        if not db.query(User).filter(User.company_id == user.company_id,
                                     User.id == owner_id).first():
            raise HTTPException(422, "owner_id/assigned_user_id is not a user in this company")

def split_payload(payload: dict):
    cols, data = {}, {}
    for k, v in (payload or {}).items():
        if k in ("id", "company_id", "created_by", "created_at", "updated_at", "items"):
            continue
        if k in DERIVED_DATA_KEYS:
            continue  # derived server-side from confirmed payments
        if k in COLUMN_FIELDS:
            if k in MONEY_FIELDS | {"quantity"}:
                cols[k] = D(v) if v is not None else None
                if cols[k] is not None and cols[k] < 0:
                    raise HTTPException(422, f"{k} cannot be negative")
            elif k in ("due_date", "issue_date", "valid_until"):
                cols[k] = parse_date(v).isoformat() if v else None
            elif k == "probability":
                cols[k] = int(v) if v is not None else None
                if cols[k] is not None and not 0 <= cols[k] <= 100:
                    raise HTTPException(422, "probability must be 0-100")
            elif k == "currency":
                cols[k] = (str(v).upper() if v else "")
                if cols[k] and cols[k] not in CURRENCY_CODES:
                    raise HTTPException(422, f"Unknown currency {cols[k]!r}")
            else:
                cols[k] = v
        else:
            data[k] = v
    return cols, data

def normalize_payload(resource, payload, user, creating=True):
    p = dict(payload or {})
    # name/title/full_name/company_name sync
    name = p.get("name") or p.get("title") or p.get("full_name") or p.get("company_name")
    if name:
        p.setdefault("name", name)
        p.setdefault("title", name)
    if p.get("value") is not None and p.get("amount") is None:
        p["amount"] = p["value"]
    if p.get("estimated_value") is not None and p.get("amount") is None:
        p["amount"] = p["estimated_value"]
    if creating:
        p.setdefault("status", DEFAULT_STATUS[resource])
        if resource in ("leads", "deals", "customers", "activities", "quotations", "invoices",
                        "contacts", "accounts", "lead_forms", "sales_targets",
                        "automation_rules", "custom_fields"):
            if user.role == "sales_agent":
                p["owner_id"] = user.id
            else:
                p.setdefault("owner_id", user.id)
        if resource == "deals":
            p.setdefault("stage", "New")
            if p.get("probability") is None:
                p["probability"] = 10
        if resource == "quotation_items" and p.get("quotation_id"):
            p.setdefault("parent_id", p["quotation_id"])
        if resource == "payments":
            p["status"] = "pending_confirmation"
            p["recorded_by"] = user.id
            p.setdefault("owner_id", user.id)
    if resource == "deals":
        stage = (p.get("stage") or "").strip()
        explicit_status = (payload or {}).get("status")
        if stage.lower() in ("won", "lost"):
            p["stage"] = stage.title()
            if not explicit_status:
                p["status"] = stage.lower()
        elif explicit_status in ("won", "lost") and "stage" not in p:
            p["stage"] = explicit_status.title()
    return p

def raw_create(db, user, resource, payload):
    model = RESOURCE_MODELS[resource]
    cols, data = split_payload(payload)
    if cols.get("idempotency_key"):
        ex = db.query(model).filter(model.company_id == user.company_id,
                                    model.idempotency_key == cols["idempotency_key"]).first()
        if ex:
            return ex, False
    obj = model(company_id=user.company_id, created_by=user.id,
                data=json.dumps(data, default=str), **cols)
    db.add(obj); db.flush()
    if not obj.code and resource in CODE_PREFIX:
        obj.code = f"{CODE_PREFIX[resource]}-{obj.id:04d}"
    return obj, True

def recompute_quotation(db, quotation):
    """Server-computed totals: items qty*price, then discount, then tax."""
    items = quotation_items(db, quotation)
    data = data_of(quotation)
    if items:
        subtotal = sum((D(i.quantity or 0) * D(i.unit_price or 0) for i in items), Decimal(0))
        for i in items:
            i.total_amount = D(i.quantity or 0) * D(i.unit_price or 0)
            i.amount = i.total_amount
    elif data.get("items"):
        subtotal = sum((D(i.get("quantity", 0)) * D(i.get("unit_price", i.get("price", 0)))
                        for i in data["items"] if isinstance(i, dict)), Decimal(0))
    else:
        subtotal = D(quotation.subtotal if quotation.subtotal is not None
                     else quotation.total_amount or quotation.amount or 0)
    if data.get("discount_percent") is not None:
        discount = subtotal * D(data["discount_percent"]) / Decimal(100)
    else:
        discount = D(quotation.discount_amount or data.get("discount", 0) or 0)
    taxable = max(subtotal - discount, Decimal(0))
    if data.get("tax_percent") is not None:
        tax = taxable * D(data["tax_percent"]) / Decimal(100)
    elif data.get("vat_percent") is not None:
        tax = taxable * D(data["vat_percent"]) / Decimal(100)
    else:
        tax = D(quotation.tax_amount or 0)
    total = taxable + tax
    quotation.subtotal = subtotal
    quotation.discount_amount = discount
    quotation.tax_amount = tax
    quotation.total_amount = total
    quotation.amount = total
    data.update({"subtotal": money(subtotal), "discount_amount": money(discount),
                 "tax_amount": money(tax), "total_amount": money(total)})
    quotation.data = json.dumps(data, default=str)
    return quotation

def recompute_invoice(db, invoice):
    data = data_of(invoice)
    if data.get("items") and not data.get("_total_locked"):
        subtotal = sum((D(i.get("quantity", 1)) * D(i.get("unit_price", i.get("price", 0)))
                        for i in data["items"] if isinstance(i, dict)), Decimal(0))
        if data.get("discount_percent") is not None:
            discount = subtotal * D(data["discount_percent"]) / Decimal(100)
        else:
            discount = D(invoice.discount_amount or data.get("discount", 0) or 0)
        taxable = max(subtotal - discount, Decimal(0))
        if data.get("tax_percent") is not None:
            tax = taxable * D(data["tax_percent"]) / Decimal(100)
        else:
            tax = D(invoice.tax_amount or 0)
        invoice.subtotal = subtotal
        invoice.discount_amount = discount
        invoice.tax_amount = tax
        invoice.total_amount = taxable + tax
    elif invoice.total_amount is None and invoice.amount is not None:
        invoice.total_amount = invoice.amount
    invoice.amount = invoice.total_amount
    total, paid, outstanding = invoice_totals(db, invoice)
    invoice.paid_amount = paid
    invoice.outstanding_amount = outstanding
    if invoice.status not in ("draft", "cancelled"):
        if total > 0 and outstanding <= 0:
            invoice.status = "paid"
        elif paid > 0:
            invoice.status = "partially_paid"
        elif invoice.due_date and parse_date(invoice.due_date) < date.today():
            invoice.status = "overdue"
        elif invoice.status in ("paid", "partially_paid", "overdue"):
            invoice.status = "issued"
    return invoice

def after_write(db, user, resource, obj, payload):
    if resource == "quotation_items":
        qid = obj.quotation_id or obj.parent_id
        if qid:
            q = db.query(RESOURCE_MODELS["quotations"]).filter(
                RESOURCE_MODELS["quotations"].company_id == user.company_id,
                RESOURCE_MODELS["quotations"].id == qid).first()
            if q:
                recompute_quotation(db, q)
    elif resource == "quotations":
        recompute_quotation(db, obj)
    elif resource == "invoices":
        recompute_invoice(db, obj)

def create_resource_obj(db, user, resource, payload):
    payload = normalize_payload(resource, payload, user, creating=True)
    validate_refs(db, user, payload)
    company = get_company(db, user)
    if resource in MONEY_RESOURCES and not payload.get("currency"):
        payload["currency"] = (company.currency if company else "USD") or "USD"
    # B2B/B2C lenient defaults: company vs individual, never a hard block.
    if resource in ("leads", "contacts", "accounts", "customers"):
        mode = (getattr(company, "business_mode", None) or "b2b") if company else "b2b"
        payload.setdefault("business_mode", mode)
        if resource in ("contacts", "leads"):
            payload.setdefault("contact_type",
                               "individual" if mode == "b2c" else "company")
    if resource == "leads" and isinstance(payload.get("custom_fields"), dict):
        validate_custom_field_values(db, user, payload["custom_fields"])
    items = (payload or {}).get("items")
    if resource == "payments":
        return create_payment(db, user, payload)
    obj, created = raw_create(db, user, resource, payload)
    if created and resource == "quotations" and isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                raw_create(db, user, "quotation_items",
                           normalize_payload("quotation_items",
                                             {**item, "quotation_id": obj.id,
                                              "parent_id": obj.id,
                                              "name": item.get("name") or item.get("description", ""),
                                              "status": "active"}, user))
    if created:
        after_write(db, user, resource, obj, payload)
        audit(db, user, "create", resource, obj.id, obj.name or obj.title or "")
        if resource == "leads":
            maybe_auto_score(db, user, obj)
            evaluate_automations(db, user, "lead_created", obj, "leads")
        elif resource == "deals":
            evaluate_automations(db, user, "deal_created", obj, "deals")
    db.commit(); db.refresh(obj)
    return obj

@router.get("/resources/{name}")
def list_resource(name: str, q: str = "", status: str = "", stage: str = "",
                  owner_id: int = None, customer_id: int = None, deal_id: int = None,
                  invoice_id: int = None, quotation_id: int = None, lead_id: int = None,
                  limit: int = 200, offset: int = 0,
                  user=Depends(require_company), db: Session = Depends(get_db)):
    resource = normalize(name)
    rows = all_objs(db, user, resource)
    if resource == "pipeline_stages":
        rows = sorted(rows, key=lambda r: (r.sort_order or 0, r.id))
    if status:
        rows = [r for r in rows if r.status == status]
    if stage:
        rows = [r for r in rows if (r.stage or "").lower() == stage.lower()]
    for field, val in (("owner_id", owner_id), ("customer_id", customer_id),
                       ("deal_id", deal_id), ("invoice_id", invoice_id),
                       ("quotation_id", quotation_id), ("lead_id", lead_id)):
        if val is not None:
            rows = [r for r in rows if getattr(r, field) == val]
    if q:
        term = q.lower()
        rows = [r for r in rows if term in
                f"{r.name} {r.title} {r.code} {r.email} {r.phone} {r.description} {r.status} {r.stage} {r.data}".lower()]
    total = len(rows)
    offset = max(offset, 0)
    limit = max(1, min(limit, 1000))
    rows = rows[offset:offset + limit]
    return {"items": [serialize(r, db, resource) for r in rows],
            "total": total, "limit": limit, "offset": offset}

@router.post("/resources/{name}", status_code=201)
def create_resource(name: str, payload: dict, user=Depends(require_company),
                    db: Session = Depends(get_db)):
    resource = normalize(name)
    require_write(user, resource)
    obj = create_resource_obj(db, user, resource, payload)
    return serialize(obj, db, resource)

@router.get("/resources/{name}/{rid}")
def get_resource(name: str, rid: int, user=Depends(require_company),
                 db: Session = Depends(get_db)):
    resource = normalize(name)
    return serialize(get_obj(db, user, resource, rid), db, resource)

@router.patch("/resources/{name}/{rid}")
def update_resource(name: str, rid: int, payload: dict, user=Depends(require_company),
                    db: Session = Depends(get_db)):
    resource = normalize(name)
    require_write(user, resource)
    obj = get_obj(db, user, resource, rid)
    old_stage, old_status = obj.stage, obj.status
    payload = normalize_payload(resource, payload, user, creating=False)
    if resource == "leads" and isinstance(payload.get("custom_fields"), dict):
        validate_custom_field_values(db, user, payload["custom_fields"])
    validate_refs(db, user, payload)
    if user.role == "sales_agent" and resource in ("leads", "deals") \
            and payload.get("owner_id") not in (None, user.id):
        raise HTTPException(403, "Sales agents cannot reassign ownership")
    if resource == "payments":
        if "status" in payload and payload["status"] != obj.status:
            raise HTTPException(422, "Payment status changes only via confirm/reject/reverse endpoints")
        if obj.status != "pending_confirmation":
            raise HTTPException(409, "Only pending payments can be edited")
        if user.role == "sales_agent" and obj.recorded_by != user.id:
            raise HTTPException(404, "payment not found")
    if resource == "invoices":
        payload.pop("paid_amount", None); payload.pop("outstanding_amount", None)
    cols, data = split_payload(payload)
    for k, v in cols.items():
        setattr(obj, k, v)
    merged = data_of(obj); merged.update(data)
    if isinstance(payload.get("items"), list) and resource in ("quotations", "invoices"):
        merged["items"] = payload["items"]
    obj.data = json.dumps(merged, default=str)
    if resource == "quotations" and isinstance(payload.get("items"), list):
        for old in quotation_items(db, obj):
            db.delete(old)
        db.flush()
        for item in payload["items"]:
            if isinstance(item, dict):
                raw_create(db, user, "quotation_items",
                           normalize_payload("quotation_items",
                                             {**item, "quotation_id": obj.id,
                                              "parent_id": obj.id,
                                              "name": item.get("name") or item.get("description", ""),
                                              "status": "active"}, user))
    after_write(db, user, resource, obj, payload)
    audit(db, user, "update", resource, obj.id, obj.name or obj.title or "")
    if resource == "deals" and (obj.stage != old_stage or obj.status != old_status):
        evaluate_automations(db, user, "stage_changed", obj, "deals",
                             extra={"from_stage": old_stage, "to_stage": obj.stage})
    if resource == "leads":
        maybe_auto_score(db, user, obj)
    db.commit(); db.refresh(obj)
    return serialize(obj, db, resource)

@router.delete("/resources/{name}/{rid}")
def delete_resource(name: str, rid: int, user=Depends(require_company),
                    db: Session = Depends(get_db)):
    resource = normalize(name)
    require_write(user, resource)
    obj = get_obj(db, user, resource, rid)
    if resource == "payments" and obj.status != "pending_confirmation":
        raise HTTPException(409, "Only pending payments can be deleted; reverse a confirmed payment instead")
    if resource == "invoices" and confirmed_paid(db, user.company_id, obj.id) > 0:
        raise HTTPException(409, "Invoice has confirmed payments and cannot be deleted")
    if resource == "pipeline_stages":
        deals = tenant_objs(db, user.company_id, "deals")
        if any((d.stage or "").lower() == (obj.name or "").lower() for d in deals):
            raise HTTPException(409, "Pipeline stage is in use by deals")
    parent_quotation_id = obj.quotation_id if resource == "quotation_items" else None
    if resource == "quotations":
        for item in quotation_items(db, obj):
            db.delete(item)
    db.delete(obj)
    audit(db, user, "delete", resource, rid)
    db.flush()
    if parent_quotation_id:
        q = db.query(RESOURCE_MODELS["quotations"]).filter(
            RESOURCE_MODELS["quotations"].company_id == user.company_id,
            RESOURCE_MODELS["quotations"].id == parent_quotation_id).first()
        if q:
            recompute_quotation(db, q)
    db.commit()
    return {"deleted": True, "id": rid}

# ---------- leads / pipeline ----------
@router.post("/leads/{lead_id}/convert", status_code=201)
def convert_lead(lead_id: int, payload: dict = None, user=Depends(require_company),
                 db: Session = Depends(get_db)):
    require_write(user, "leads")
    payload = payload or {}
    lead = get_obj(db, user, "leads", lead_id)
    lead_data = data_of(lead)
    if lead.status == "converted" or lead_data.get("converted_deal_id"):
        raise HTTPException(409, "Lead has already been converted")
    customer = None
    if lead.customer_id or payload.get("customer_id"):
        customer = get_obj(db, user, "customers", lead.customer_id or payload["customer_id"])
    else:
        for c in tenant_objs(db, user.company_id, "customers"):
            if (lead.email and c.email and c.email.lower() == lead.email.lower()) or \
               (lead_data.get("company_name") and c.name == lead_data["company_name"]):
                customer = c
                break
    if not customer:
        customer, _ = raw_create(db, user, "customers", normalize_payload("customers", {
            "name": lead_data.get("company_name") or lead.name or lead.title,
            "company_name": lead_data.get("company_name") or lead.name,
            "email": lead.email, "phone": lead.phone, "status": "active",
            "owner_id": lead.owner_id or user.id, "lead_id": lead.id,
            "source": lead_data.get("source", "")}, user))
    stages = sorted(tenant_objs(db, user.company_id, "pipeline_stages"),
                    key=lambda s: (s.sort_order or 0, s.id))
    first_stage = stages[0].name if stages else "New"
    deal, _ = raw_create(db, user, "deals", normalize_payload("deals", {
        "name": payload.get("deal_title") or payload.get("title") or payload.get("name")
                or lead.title or lead.name,
        "title": payload.get("deal_title") or payload.get("title") or lead.title or lead.name,
        "customer_id": customer.id, "lead_id": lead.id,
        "owner_id": lead.owner_id or user.id,
        "amount": payload.get("amount", payload.get("value", lead.amount)),
        "currency": lead.currency, "stage": payload.get("stage") or first_stage,
        "status": "open", "email": lead.email, "phone": lead.phone,
        "expected_close_date": payload.get("expected_close_date")}, user))
    lead.status = "converted"
    lead.customer_id = customer.id
    lead.deal_id = deal.id
    lead_data.update({"converted_deal_id": deal.id, "converted_customer_id": customer.id,
                      "converted_at": datetime.now(timezone.utc).isoformat(),
                      "converted_by": user.id})
    lead.data = json.dumps(lead_data, default=str)
    audit(db, user, "convert", "leads", lead.id, f"deal={deal.id} customer={customer.id}")
    notify(db, user.company_id, f"Lead converted: {lead.name}",
           f"Deal {deal.code} created", user_id=deal.owner_id,
           type_="lead_converted", resource="deals", rid=deal.id)
    db.commit(); db.refresh(deal)
    out = serialize(deal, db, "deals")
    out["customer"] = serialize(customer, db, "customers")
    out["lead"] = serialize(lead, db, "leads")
    return out

@router.get("/deals/pipeline")
def deals_pipeline(user=Depends(require_company), db: Session = Depends(get_db)):
    stages = sorted(tenant_objs(db, user.company_id, "pipeline_stages"),
                    key=lambda s: (s.sort_order or 0, s.id))
    deals = all_objs(db, user, "deals")
    grouped, seen = [], set()
    for s in stages:
        sdeals = [d for d in deals if (d.stage or "").lower() == (s.name or "").lower()]
        seen.update(d.id for d in sdeals)
        total = sum((D(d.amount or d.total_amount or 0) for d in sdeals), Decimal(0))
        sd = data_of(s)
        grouped.append({"id": s.id, "name": s.name, "stage": s.name, "title": s.title,
                        "sort_order": s.sort_order, "probability": s.probability,
                        "color": sd.get("color", ""), "is_won": bool(sd.get("is_won")),
                        "is_lost": bool(sd.get("is_lost")), "is_closed": bool(sd.get("is_closed")),
                        "deals": [serialize(d, db, "deals") for d in sdeals],
                        "count": len(sdeals), "total_amount": money(total),
                        "total_value": money(total), "value": money(total)})
    orphans = {}
    for d in deals:
        if d.id not in seen:
            orphans.setdefault(d.stage or "New", []).append(d)
    for name, sdeals in orphans.items():
        total = sum((D(d.amount or d.total_amount or 0) for d in sdeals), Decimal(0))
        grouped.append({"id": None, "name": name, "stage": name, "title": name,
                        "sort_order": len(grouped), "probability": None, "color": "",
                        "is_won": name.lower() == "won", "is_lost": name.lower() == "lost",
                        "is_closed": name.lower() in ("won", "lost"),
                        "deals": [serialize(d, db, "deals") for d in sdeals],
                        "count": len(sdeals), "total_amount": money(total),
                        "total_value": money(total), "value": money(total)})
    open_deals = [d for d in deals if d.status not in ("won", "lost")
                  and (d.stage or "").lower() not in ("won", "lost")]
    open_value = sum((D(d.amount or d.total_amount or 0) for d in open_deals), Decimal(0))
    total_value = sum((D(d.amount or d.total_amount or 0) for d in deals), Decimal(0))
    totals_by_currency = {}
    for d in deals:
        cur = d.currency or "USD"
        b = totals_by_currency.setdefault(cur, {"currency": cur, "deals": 0,
            "total_value": Decimal(0), "open_deals": 0, "open_value": Decimal(0)})
        b["deals"] += 1
        b["total_value"] += D(d.amount or d.total_amount or 0)
        if d in open_deals:
            b["open_deals"] += 1
            b["open_value"] += D(d.amount or d.total_amount or 0)
    totals_by_currency = {cur: {**b, "total_value": money(b["total_value"]),
                                "open_value": money(b["open_value"])}
                          for cur, b in sorted(totals_by_currency.items())}
    return {"stages": grouped, "items": grouped,
            "totals": {"deals": len(deals), "total_value": money(total_value),
                       "open_deals": len(open_deals), "open_value": money(open_value)},
            "totals_by_currency": totals_by_currency,
            "total_value": money(total_value), "open_value": money(open_value)}

# ---------- quotations ----------
@router.post("/quotations/{quotation_id}/convert-invoice", status_code=201)
def convert_quotation(quotation_id: int, payload: dict = None,
                      user=Depends(require_company), db: Session = Depends(get_db)):
    if user.role in READ_ONLY_ROLES or user.role == "platform_admin":
        raise HTTPException(403, f"Role {user.role} cannot convert quotations")
    payload = payload or {}
    quotation = get_obj(db, user, "quotations", quotation_id)
    qdata = data_of(quotation)
    if qdata.get("converted_invoice_id"):
        raise HTTPException(409, "Quotation has already been converted to an invoice")
    if quotation.status != "accepted":
        raise HTTPException(409, "Only an accepted quotation can be converted to an invoice")
    recompute_quotation(db, quotation)
    items = [{"name": i.name or i.description, "description": i.description or i.name,
              "quantity": str(i.quantity or 0), "unit_price": money(i.unit_price or 0),
              "total_amount": money(i.total_amount or 0)}
             for i in quotation_items(db, quotation)]
    if not items and qdata.get("items"):
        items = qdata["items"]
    due = payload.get("due_date") or (date.today() + timedelta(days=30)).isoformat()
    invoice, _ = raw_create(db, user, "invoices", normalize_payload("invoices", {
        "name": payload.get("name") or f"Invoice for {quotation.name or quotation.code}",
        "title": payload.get("title") or quotation.title or quotation.name,
        "customer_id": quotation.customer_id, "deal_id": quotation.deal_id,
        "quotation_id": quotation.id, "lead_id": quotation.lead_id,
        "owner_id": quotation.owner_id or user.id, "status": "issued",
        "currency": quotation.currency, "issue_date": date.today().isoformat(),
        "due_date": due, "items": items,
        "discount_percent": qdata.get("discount_percent"),
        "tax_percent": qdata.get("tax_percent"),
        "idempotency_key": f"invoice-from-quotation-{quotation.id}"}, user))
    # Copy totals exactly from the quotation (items/discount/tax already applied).
    idata = data_of(invoice)
    idata["items"] = items
    idata["_total_locked"] = True
    invoice.data = json.dumps(idata, default=str)
    invoice.subtotal = quotation.subtotal
    invoice.discount_amount = quotation.discount_amount
    invoice.tax_amount = quotation.tax_amount
    invoice.total_amount = quotation.total_amount
    invoice.amount = quotation.total_amount
    recompute_invoice(db, invoice)
    qdata["converted_invoice_id"] = invoice.id
    quotation.data = json.dumps(qdata, default=str)
    quotation.status = "invoiced"
    audit(db, user, "convert_invoice", "quotations", quotation.id, f"invoice={invoice.id}")
    db.commit(); db.refresh(invoice)
    return serialize(invoice, db, "invoices")

@router.get("/quotations/{quotation_id}/pdf")
def quotation_pdf(quotation_id: int, user=Depends(require_company),
                  db: Session = Depends(get_db)):
    quotation = get_obj(db, user, "quotations", quotation_id)
    recompute_quotation(db, quotation)
    company = get_company(db, user)
    customer_name = ""
    if quotation.customer_id:
        c = db.query(RESOURCE_MODELS["customers"]).filter(
            RESOURCE_MODELS["customers"].company_id == user.company_id,
            RESOURCE_MODELS["customers"].id == quotation.customer_id).first()
        customer_name = c.name if c else ""
    currency = quotation.currency or (company.currency if company else "")
    lines = [f"Company: {company.name if company else ''}",
             f"Quotation: {quotation.code}  Status: {quotation.status}",
             f"Customer: {customer_name}",
             f"Valid until: {quotation.valid_until or '-'}", "", "## Items"]
    for i in quotation_items(db, quotation):
        lines.append(f"{i.name or i.description}  x{i.quantity or 0}  "
                     f"@ {money(i.unit_price or 0)}  = {money(i.total_amount or 0)} {currency}")
    lines += ["", f"Subtotal: {money(quotation.subtotal or 0)} {currency}",
              f"Discount: {money(quotation.discount_amount or 0)} {currency}",
              f"Tax: {money(quotation.tax_amount or 0)} {currency}",
              f"Total: {money(quotation.total_amount or 0)} {currency}"]
    pdf = make_pdf(f"Quotation {quotation.code}", lines)
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition":
                             f'attachment; filename="quotation-{quotation.code}.pdf"'})

# ---------- payments (record -> confirm/reject/reverse) ----------
def create_payment(db, user, payload):
    payload = normalize_payload("payments", payload, user, creating=True)
    validate_refs(db, user, payload)
    invoice_id = payload.get("invoice_id")
    if not invoice_id:
        raise HTTPException(422, "invoice_id is required")
    invoice = get_obj(db, user, "invoices", invoice_id)
    amount = D(payload.get("amount", payload.get("total_amount", 0)))
    if amount <= 0:
        raise HTTPException(422, "amount must be positive")
    payload["amount"] = str(amount)
    payload.setdefault("total_amount", str(amount))
    payload.setdefault("customer_id", invoice.customer_id)
    payload.setdefault("deal_id", invoice.deal_id)
    payload.setdefault("currency", invoice.currency)
    payload.setdefault("name", f"Payment for {invoice.code}")
    payload.setdefault("title", payload["name"])
    total, paid, outstanding = invoice_totals(db, invoice)
    if amount > outstanding:
        raise HTTPException(422, f"Payment {money(amount)} exceeds outstanding {money(outstanding)}")
    obj, created = raw_create(db, user, "payments", payload)
    if created:
        audit(db, user, "record_payment", "payments", obj.id,
              f"invoice={invoice_id} amount={money(amount)}")
        notify_roles(db, user.company_id, ["accountant", "company_manager"],
                     f"Payment pending confirmation: {money(amount)}",
                     f"Invoice {invoice.code} recorded by {user.email}",
                     type_="payment_pending", resource="payments", rid=obj.id,
                     exclude=user.id)
    db.commit(); db.refresh(obj)
    return obj

@router.post("/payments", status_code=201)
def record_payment(payload: dict, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    require_write(user, "payments")
    return serialize(create_payment(db, user, payload), db, "payments")

def payment_action(payment_id, user, db, action, payload):
    if user.role not in ("accountant", "company_manager"):
        raise HTTPException(403, "Only accountant or company_manager can confirm, reject or reverse payments")
    model = RESOURCE_MODELS["payments"]
    payment = db.query(model).filter(model.company_id == user.company_id,
                                     model.id == payment_id).first()
    if not payment:
        raise HTTPException(404, "payment not found")
    invoice = db.query(RESOURCE_MODELS["invoices"]).filter(
        RESOURCE_MODELS["invoices"].company_id == user.company_id,
        RESOURCE_MODELS["invoices"].id == payment.invoice_id).first()
    data = data_of(payment)
    reason = (payload or {}).get("reason") or (payload or {}).get("note") or ""
    if action in ("confirm", "reject"):
        if payment.status != "pending_confirmation":
            raise HTTPException(409, f"Payment is {payment.status}, not pending_confirmation")
        if payment.recorded_by == user.id:
            settings = get_company(db, user).settings_dict()
            if not settings.get("allow_self_confirm"):
                raise HTTPException(403, "Confirmer cannot be the recorder (company policy allow_self_confirm is off)")
        if action == "confirm":
            if invoice:
                total, paid, outstanding = invoice_totals(db, invoice)
                if D(payment.amount or 0) > outstanding:
                    raise HTTPException(422, f"Payment {money(payment.amount)} exceeds outstanding {money(outstanding)}")
            payment.status = "confirmed"
            payment.confirmed_by = user.id
            data["confirmed_at"] = datetime.now(timezone.utc).isoformat()
            data["confirmed_by"] = user.id
        else:
            payment.status = "rejected"
            data["rejected_by"] = user.id
            data["rejection_reason"] = reason
            data["rejected_at"] = datetime.now(timezone.utc).isoformat()
    elif action == "reverse":
        if payment.status != "confirmed":
            raise HTTPException(409, "Only a confirmed payment can be reversed")
        if not reason:
            raise HTTPException(422, "reason is required to reverse a payment")
        payment.status = "reversed"
        data["reversed_by"] = user.id
        data["reversal_reason"] = reason
        data["reversed_at"] = datetime.now(timezone.utc).isoformat()
    payment.data = json.dumps(data, default=str)
    db.flush()
    if invoice:
        recompute_invoice(db, invoice)
    audit(db, user, f"{action}_payment", "payments", payment.id,
          f"invoice={payment.invoice_id} amount={money(payment.amount or 0)} {reason}".strip())
    if payment.recorded_by and payment.recorded_by != user.id:
        notify(db, user.company_id, f"Payment {payment.status}: {money(payment.amount or 0)}",
               reason, user_id=payment.recorded_by, type_=f"payment_{action}",
               resource="payments", rid=payment.id)
    if action == "confirm":
        evaluate_automations(db, user, "payment_confirmed", payment, "payments")
    db.commit(); db.refresh(payment)
    out = serialize(payment, db, "payments")
    if invoice:
        out["invoice"] = serialize(invoice, db, "invoices")
    return out

@router.post("/payments/{payment_id}/confirm")
def confirm_payment(payment_id: int, payload: dict = None, user=Depends(require_company),
                    db: Session = Depends(get_db)):
    return payment_action(payment_id, user, db, "confirm", payload or {})

@router.post("/payments/{payment_id}/reject")
def reject_payment(payment_id: int, payload: dict = None, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    return payment_action(payment_id, user, db, "reject", payload or {})

@router.post("/payments/{payment_id}/reverse")
def reverse_payment(payment_id: int, payload: dict = None, user=Depends(require_company),
                    db: Session = Depends(get_db)):
    return payment_action(payment_id, user, db, "reverse", payload or {})

# ---------- overdue invoices ----------
def overdue_invoices(db, user):
    rows = []
    for inv in tenant_objs(db, user.company_id, "invoices"):
        total, paid, outstanding = invoice_totals(db, inv)
        if outstanding <= 0 or inv.status in ("paid", "cancelled", "draft"):
            continue
        due = parse_date(inv.due_date) if inv.due_date else None
        if not due or due >= date.today():
            continue
        owner = db.query(User).filter(User.id == inv.owner_id).first() if inv.owner_id else None
        item = serialize(inv, db, "invoices")
        item["days_overdue"] = (date.today() - due).days
        item["is_overdue"] = True
        item["owner"] = ({"id": owner.id, "name": owner.name, "full_name": owner.name,
                          "email": owner.email, "role": owner.role} if owner else None)
        rows.append(item)
    return sorted(rows, key=lambda r: -r["days_overdue"])

@router.get("/invoices/overdue")
def list_overdue(user=Depends(require_company), db: Session = Depends(get_db)):
    rows = overdue_invoices(db, user)
    amount = sum((D(r["outstanding_amount"]) for r in rows), Decimal(0))
    return {"items": rows, "invoices": rows, "total": len(rows),
            "count": len(rows), "overdue_amount": money(amount)}

@router.post("/invoices/{invoice_id}/follow-up", status_code=201)
def invoice_follow_up(invoice_id: int, payload: dict = None, user=Depends(require_company),
                      db: Session = Depends(get_db)):
    if user.role in READ_ONLY_ROLES:
        raise HTTPException(403, "Auditors are read-only")
    payload = payload or {}
    invoice = get_obj(db, user, "invoices", invoice_id)
    note = payload.get("note") or payload.get("description") or ""
    activity, _ = raw_create(db, user, "activities", normalize_payload("activities", {
        "name": payload.get("title") or f"Follow-up on invoice {invoice.code}",
        "title": payload.get("title") or f"Follow-up on invoice {invoice.code}",
        "description": note, "note": note, "type": payload.get("type", "follow_up"),
        "activity_type": payload.get("type", "follow_up"), "status": "pending",
        "invoice_id": invoice.id, "customer_id": invoice.customer_id,
        "deal_id": invoice.deal_id, "owner_id": invoice.owner_id or user.id,
        "due_date": payload.get("due_date")}, user))
    audit(db, user, "follow_up", "invoices", invoice.id, note)
    if invoice.owner_id and invoice.owner_id != user.id:
        notify(db, user.company_id, f"Follow-up on invoice {invoice.code}", note,
               user_id=invoice.owner_id, type_="invoice_follow_up",
               resource="invoices", rid=invoice.id)
    db.commit(); db.refresh(activity)
    return serialize(activity, db, "activities")

# ---------- reports & dashboard ----------
def _in_period(obj, date_from, date_to, fields=("issue_date", "due_date")):
    d = None
    for f in fields:
        v = getattr(obj, f, None)
        if v:
            d = parse_date(v)
            break
    if d is None and obj.created_at:
        d = obj.created_at.date()
    if date_from and d and d < date_from:
        return False
    if date_to and d and d > date_to:
        return False
    return True

def report_summary(db, user, date_from=None, date_to=None, agent_id=None):
    if user.role == "sales_agent":
        agent_id = user.id  # agents only ever see their own performance
    invoices = [i for i in tenant_objs(db, user.company_id, "invoices")
                if i.status != "cancelled" and _in_period(i, date_from, date_to)
                and (agent_id is None or i.owner_id == agent_id or i.created_by == agent_id)]
    payments = []
    for p in tenant_objs(db, user.company_id, "payments"):
        if p.status != "confirmed":
            continue
        pdate = None
        confirmed_at = data_of(p).get("confirmed_at")
        if confirmed_at:
            try:
                pdate = date.fromisoformat(str(confirmed_at)[:10])
            except ValueError:
                pdate = None
        if pdate is None and p.created_at:
            pdate = p.created_at.date()
        if date_from and pdate and pdate < date_from:
            continue
        if date_to and pdate and pdate > date_to:
            continue
        if agent_id is not None and p.recorded_by != agent_id:
            continue
        payments.append(p)
    deals = [d for d in tenant_objs(db, user.company_id, "deals")
             if _in_period(d, date_from, date_to, fields=())
             and (agent_id is None or d.owner_id == agent_id or d.created_by == agent_id)]
    leads = [l for l in tenant_objs(db, user.company_id, "leads")
             if _in_period(l, date_from, date_to, fields=())
             and (agent_id is None or l.owner_id == agent_id or l.created_by == agent_id)]
    total_sales = sum((D(i.total_amount or i.amount or 0) for i in invoices), Decimal(0))
    collected = sum((D(p.amount or 0) for p in payments), Decimal(0))
    outstanding = sum((invoice_totals(db, i)[2] for i in invoices), Decimal(0))
    overdue = [i for i in invoices if invoice_totals(db, i)[2] > 0
               and i.status not in ("paid", "draft")
               and i.due_date and parse_date(i.due_date) < date.today()]
    overdue_amount = sum((invoice_totals(db, i)[2] for i in overdue), Decimal(0))
    open_deals = [d for d in deals if d.status not in ("won", "lost")
                  and (d.stage or "").lower() not in ("won", "lost")]
    open_value = sum((D(d.amount or d.total_amount or 0) for d in open_deals), Decimal(0))
    converted = [l for l in leads if l.status == "converted"]
    rate = (Decimal(len(converted)) * 100 / Decimal(len(leads))) if leads else Decimal(0)
    # per-agent performance (tenant users; filtered to agent_id when given)
    users = db.query(User).filter(User.company_id == user.company_id).all()
    performance = []
    for u in users:
        if agent_id is not None and u.id != agent_id:
            continue
        u_leads = [l for l in tenant_objs(db, user.company_id, "leads")
                   if (l.owner_id == u.id or l.created_by == u.id)
                   and _in_period(l, date_from, date_to, fields=())]
        u_deals = [d for d in tenant_objs(db, user.company_id, "deals")
                   if (d.owner_id == u.id or d.created_by == u.id)
                   and _in_period(d, date_from, date_to, fields=())]
        u_inv = [i for i in tenant_objs(db, user.company_id, "invoices")
                 if i.status != "cancelled" and (i.owner_id == u.id or i.created_by == u.id)
                 and _in_period(i, date_from, date_to)]
        u_pay = [p for p in payments if p.recorded_by == u.id]
        u_open = [d for d in u_deals if d.status not in ("won", "lost")
                  and (d.stage or "").lower() not in ("won", "lost")]
        u_conv = [l for l in u_leads if l.status == "converted"]
        if not (u_leads or u_deals or u_inv or u_pay) and u.role not in ("sales_agent", "sales_manager"):
            continue
        performance.append({
            "agent_id": u.id, "user_id": u.id, "name": u.name, "full_name": u.name,
            "email": u.email, "role": u.role,
            "leads": len(u_leads), "converted_leads": len(u_conv),
            "deals": len(u_deals), "open_deals": len(u_open),
            "open_deals_value": money(sum((D(d.amount or 0) for d in u_open), Decimal(0))),
            "won_deals": len([d for d in u_deals if d.status == "won" or (d.stage or "").lower() == "won"]),
            "total_sales": money(sum((D(i.total_amount or i.amount or 0) for i in u_inv), Decimal(0))),
            "collected_confirmed": money(sum((D(p.amount or 0) for p in u_pay), Decimal(0))),
            "outstanding": money(sum((invoice_totals(db, i)[2] for i in u_inv), Decimal(0))),
            "conversion_rate": float((Decimal(len(u_conv)) * 100 / Decimal(len(u_leads))).quantize(Decimal("0.01"))) if u_leads else 0.0})
    # Per-currency totals: money is NEVER summed across currencies here.
    by_currency = {}
    def _bucket(cur):
        return by_currency.setdefault(cur or "USD", {
            "currency": cur or "USD", "total_sales": Decimal(0),
            "collected_confirmed": Decimal(0), "outstanding": Decimal(0),
            "overdue_amount": Decimal(0), "open_deals_value": Decimal(0),
            "invoices_count": 0, "payments_count": 0, "open_deals_count": 0})
    for i in invoices:
        b = _bucket(i.currency)
        b["total_sales"] += D(i.total_amount or i.amount or 0)
        b["outstanding"] += invoice_totals(db, i)[2]
        b["invoices_count"] += 1
    for p in payments:
        b = _bucket(p.currency)
        b["collected_confirmed"] += D(p.amount or 0)
        b["payments_count"] += 1
    for i in overdue:
        _bucket(i.currency)["overdue_amount"] += invoice_totals(db, i)[2]
    for d in open_deals:
        b = _bucket(d.currency)
        b["open_deals_value"] += D(d.amount or d.total_amount or 0)
        b["open_deals_count"] += 1
    by_currency_out = {}
    for cur, b in sorted(by_currency.items()):
        by_currency_out[cur] = {
            "currency": cur,
            "total_sales": money(b["total_sales"]),
            "collected_confirmed": money(b["collected_confirmed"]),
            "collected": money(b["collected_confirmed"]),
            "outstanding": money(b["outstanding"]),
            "overdue_amount": money(b["overdue_amount"]),
            "open_deals_value": money(b["open_deals_value"]),
            "invoices_count": b["invoices_count"],
            "payments_count": b["payments_count"],
            "open_deals_count": b["open_deals_count"]}
    return {"from": date_from.isoformat() if date_from else None,
            "to": date_to.isoformat() if date_to else None,
            "agent_id": agent_id,
            "by_currency": by_currency_out,
            "currencies": sorted(by_currency_out),
            "totals_note": "Legacy top-level totals sum all currencies for "
                           "backward compatibility; use by_currency for "
                           "correct per-currency figures.",
            "total_sales": money(total_sales),
            "collected_confirmed": money(collected), "collected": money(collected),
            "outstanding": money(outstanding), "outstanding_amount": money(outstanding),
            "overdue_amount": money(overdue_amount), "overdue_count": len(overdue),
            "open_deals_value": money(open_value), "open_deals_count": len(open_deals),
            "invoices_count": len(invoices), "leads_count": len(leads),
            "converted_leads": len(converted),
            "conversion_rate": float(rate.quantize(Decimal("0.01"))),
            "conversion_rate_ratio": float((rate / 100).quantize(Decimal("0.0001"))),
            "agent_performance": performance}

def _report_params(user, from_, to, agent_id):
    if user.role not in ("company_manager", "sales_manager", "accountant",
                         "auditor", "sales_agent"):
        raise HTTPException(403, f"Role {user.role} cannot access reports")
    return (parse_date(from_) if from_ else None,
            parse_date(to) if to else None, agent_id)

@router.get("/reports/summary")
def reports_summary(from_: str = Query("", alias="from"), to: str = "",
                    agent_id: int = None, user=Depends(require_company),
                    db: Session = Depends(get_db)):
    date_from, date_to, agent = _report_params(user, from_, to, agent_id)
    return report_summary(db, user, date_from, date_to, agent)

@router.get("/reports/export.csv")
def reports_export(from_: str = Query("", alias="from"), to: str = "",
                   agent_id: int = None, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    date_from, date_to, agent = _report_params(user, from_, to, agent_id)
    summary = report_summary(db, user, date_from, date_to, agent)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["metric", "value"])
    for key in ("total_sales", "collected_confirmed", "outstanding", "overdue_amount",
                "overdue_count", "open_deals_value", "open_deals_count",
                "invoices_count", "leads_count", "converted_leads", "conversion_rate"):
        w.writerow([key, summary[key]])
    w.writerow([])
    w.writerow(["agent_id", "name", "email", "role", "leads", "converted_leads",
                "deals", "open_deals_value", "won_deals", "total_sales",
                "collected_confirmed", "outstanding", "conversion_rate"])
    for a in summary["agent_performance"]:
        w.writerow([a["agent_id"], a["name"], a["email"], a["role"], a["leads"],
                    a["converted_leads"], a["deals"], a["open_deals_value"],
                    a["won_deals"], a["total_sales"], a["collected_confirmed"],
                    a["outstanding"], a["conversion_rate"]])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition":
                                      'attachment; filename="nova-crm-report.csv"'})

@router.get("/dashboard")
def dashboard(user=Depends(require_company), db: Session = Depends(get_db)):
    leads = all_objs(db, user, "leads")
    deals = all_objs(db, user, "deals")
    invoices = tenant_objs(db, user.company_id, "invoices")
    payments = all_objs(db, user, "payments")
    summary = report_summary(db, user)
    pending = [p for p in tenant_objs(db, user.company_id, "payments")
               if p.status == "pending_confirmation"
               and (user.role != "sales_agent" or p.recorded_by == user.id)]
    overdue = overdue_invoices(db, user)
    recent = lambda rows, res, n=5: [serialize(r, db, res) for r in
                                     sorted(rows, key=lambda r: -r.id)[:n]]
    kpis = {"total_leads": len(leads), "leads": len(leads),
            "converted_leads": len([l for l in leads if l.status == "converted"]),
            "total_deals": len(deals), "deals": len(deals),
            "open_deals": summary["open_deals_count"],
            "open_deals_value": summary["open_deals_value"],
            "total_customers": len(tenant_objs(db, user.company_id, "customers")),
            "total_sales": summary["total_sales"],
            "collected_confirmed": summary["collected_confirmed"],
            "outstanding": summary["outstanding"],
            "overdue_amount": summary["overdue_amount"],
            "overdue_count": summary["overdue_count"],
            "conversion_rate": summary["conversion_rate"],
            "pending_confirmations": len(pending),
            "pending_confirmations_count": len(pending)}
    return {**kpis, "kpis": kpis, "by_currency": summary["by_currency"],
            "recent_leads": recent(leads, "leads"),
            "recent_deals": recent(deals, "deals"),
            "recent_invoices": recent(invoices, "invoices"),
            "recent_payments": recent(payments, "payments"),
            "pending_confirmation_payments": recent(pending, "payments", 20),
            "pending_payments": recent(pending, "payments", 20),
            "overdue_invoices": overdue[:20]}

# ---------- feature flags ----------
def feature_rows(db, user):
    flags = {data_of(f).get("key") or f.code: f
             for f in tenant_objs(db, user.company_id, "feature_flags")}
    rows = []
    for cat in FEATURE_CATALOG:
        f = flags.get(cat["key"])
        fd = data_of(f) if f else {}
        enabled = bool(fd.get("enabled")) or (f is not None and f.status in ("enabled", "approved", "active") and fd.get("enabled") is not False and f.status != "disabled")
        if f is not None and f.status == "disabled":
            enabled = False
        rows.append({"id": f.id if f else None, "key": cat["key"], "code": cat["key"],
                     "name": cat["name"], "title": cat["name"],
                     "description": cat["description"], "enabled": enabled,
                     "approved": enabled,
                     "status": "enabled" if enabled else "disabled",
                     "approved_by": fd.get("approved_by"),
                     "approved_at": fd.get("approved_at"),
                     "disabled_by": fd.get("disabled_by")})
    return rows

@router.get("/features")
def list_features(user=Depends(require_company), db: Session = Depends(get_db)):
    rows = feature_rows(db, user)
    return {"features": rows, "items": rows, "catalog": rows, "total": len(rows)}

def feature_action(key, user, db, enable):
    if user.role != "company_manager":
        raise HTTPException(403, "Only company_manager can approve or disable features")
    if key not in FEATURE_KEYS:
        raise HTTPException(404, f"Unknown feature {key}")
    flag = None
    for f in tenant_objs(db, user.company_id, "feature_flags"):
        if (data_of(f).get("key") or f.code) == key:
            flag = f
            break
    if not flag:
        cat = next(c for c in FEATURE_CATALOG if c["key"] == key)
        flag, _ = raw_create(db, user, "feature_flags",
                             {"code": key, "name": cat["name"], "title": cat["name"],
                              "description": cat["description"], "status": "disabled",
                              "key": key, "enabled": False})
    data = data_of(flag)
    data["key"] = key
    data["enabled"] = enable
    if enable:
        data["approved_by"] = user.id
        data["approved_at"] = datetime.now(timezone.utc).isoformat()
        flag.status = "enabled"
    else:
        data["disabled_by"] = user.id
        data["disabled_at"] = datetime.now(timezone.utc).isoformat()
        flag.status = "disabled"
    flag.data = json.dumps(data, default=str)
    audit(db, user, "approve_feature" if enable else "disable_feature",
          "feature_flags", flag.id, key)
    db.commit()
    rows = feature_rows(db, user)
    return next(r for r in rows if r["key"] == key)

@router.post("/features/{key}/approve")
def approve_feature(key: str, payload: dict = None, user=Depends(require_company),
                    db: Session = Depends(get_db)):
    return feature_action(key, user, db, True)

@router.post("/features/{key}/disable")
def disable_feature(key: str, payload: dict = None, user=Depends(require_company),
                    db: Session = Depends(get_db)):
    return feature_action(key, user, db, False)

# ---------- team ----------
@router.get("/team")
def list_team(user=Depends(require_company), db: Session = Depends(get_db)):
    rows = [user_out(u) for u in db.query(User)
            .filter(User.company_id == user.company_id).order_by(User.id).all()]
    return {"items": rows, "users": rows, "team": rows, "total": len(rows)}

@router.post("/team/invite", status_code=201)
def invite_team(payload: dict, user=Depends(require_company),
                db: Session = Depends(get_db)):
    if user.role not in ("company_manager", "sales_manager"):
        raise HTTPException(403, "Only company_manager or sales_manager can invite team members")
    role = payload.get("role", "sales_agent")
    if role == "platform_admin":
        raise HTTPException(422, "platform_admin cannot be assigned inside a company")
    if role not in TENANT_ROLES:
        raise HTTPException(422, f"role must be one of {TENANT_ROLES}")
    if user.role == "sales_manager" and role not in ("sales_agent", "auditor"):
        raise HTTPException(403, "Sales managers can only invite sales agents or auditors")
    email = (payload.get("email") or "").strip().lower()
    if not email or "@" not in email:
        raise HTTPException(422, "email is required")
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "Email already exists")
    password = payload.get("password") or ""
    if password and len(password) < 8:
        raise HTTPException(422, "password must be >=8 chars")
    invited = User(company_id=user.company_id, email=email,
                   name=payload.get("full_name") or payload.get("name") or "",
                   password_hash=hash_password(password) if password else "",
                   role=role, status="active" if password else "invited",
                   language=payload.get("language", "ar"),
                   invite_token=None if password else secrets.token_urlsafe(32))
    db.add(invited); db.flush()
    audit(db, user, "invite", "users", invited.id, f"{email} role={role}")
    db.commit(); db.refresh(invited)
    out = user_out(invited)
    if invited.invite_token:
        out["invite_token"] = invited.invite_token
    return out

@router.post("/team", status_code=201)
def create_team_member(payload: dict, user=Depends(require_company),
                       db: Session = Depends(get_db)):
    return invite_team(payload, user, db)

@router.post("/team/invite/accept")
def accept_invite(payload: dict, request: Request, db: Session = Depends(get_db)):
    rate_limit(request, payload.get("email", "invite"))
    token = payload.get("token") or payload.get("invite_token") or ""
    invited = db.query(User).filter(User.invite_token == token).first() if token else None
    if not invited or invited.status != "invited":
        raise HTTPException(404, "Invite not found or already used")
    password = payload.get("password") or ""
    if len(password) < 8:
        raise HTTPException(422, "password must be >=8 chars")
    invited.password_hash = hash_password(password)
    invited.status = "active"
    invited.invite_token = None
    if payload.get("full_name") or payload.get("name"):
        invited.name = payload.get("full_name") or payload.get("name")
    db.commit(); db.refresh(invited)
    company = get_company(db, invited)
    return auth_response(invited, company)

@router.patch("/team/{user_id}")
def update_team(user_id: int, payload: dict, user=Depends(require_company),
                db: Session = Depends(get_db)):
    if user.role != "company_manager":
        raise HTTPException(403, "Only company_manager can change team roles or status")
    target = db.query(User).filter(User.id == user_id,
                                   User.company_id == user.company_id).first()
    if not target:
        raise HTTPException(404, "user not found")
    if "role" in payload:
        if payload["role"] == "platform_admin":
            raise HTTPException(422, "platform_admin cannot be assigned inside a company")
        if payload["role"] not in TENANT_ROLES:
            raise HTTPException(422, f"role must be one of {TENANT_ROLES}")
        if target.id == user.id and payload["role"] != "company_manager":
            raise HTTPException(422, "You cannot demote yourself")
        target.role = payload["role"]
    active = payload.get("active", payload.get("is_active"))
    if active is not None:
        if target.id == user.id and not active:
            raise HTTPException(422, "You cannot deactivate yourself")
        target.status = "active" if active else "disabled"
    if "status" in payload:
        if payload["status"] not in ("active", "disabled", "invited"):
            raise HTTPException(422, "Invalid status")
        if target.id == user.id and payload["status"] == "disabled":
            raise HTTPException(422, "You cannot deactivate yourself")
        target.status = payload["status"]
    if payload.get("full_name") or payload.get("name"):
        target.name = payload.get("full_name") or payload.get("name")
    if payload.get("language"):
        target.language = payload["language"]
    audit(db, user, "update_team", "users", target.id,
          f"role={target.role} status={target.status}")
    db.commit(); db.refresh(target)
    return user_out(target)

# ---------- settings ----------
def settings_out(company):
    s = company.settings_dict()
    return {"company_id": company.id, "id": company.id, "name": company.name,
            "company_name": company.name, "slug": company.slug,
            "hosting_mode": company.hosting_mode, "logo": company.logo_url,
            "business_mode": getattr(company, "business_mode", None) or "b2b",
            "logo_url": company.logo_url, "currency": company.currency,
            "default_currency": company.currency,
            "language": company.language, "timezone": company.timezone,
            "auto_score": bool(s.get("auto_score", True)),
            "ai_actions_enabled": bool(s.get("ai_actions_enabled", True)),
            "ai_external_consent": bool(s.get("ai_external_consent", False)),
            "allow_self_confirm": bool(s.get("allow_self_confirm", False)),
            "branding": s.get("branding", {}), "settings": s}

@router.get("/settings")
def get_settings(user=Depends(require_company), db: Session = Depends(get_db)):
    return settings_out(get_company(db, user))

@router.patch("/settings")
def update_settings(payload: dict, user=Depends(require_company),
                    db: Session = Depends(get_db)):
    if user.role != "company_manager":
        raise HTTPException(403, "Only company_manager can update settings")
    company = get_company(db, user)
    if payload.get("company_name") or payload.get("name"):
        company.name = payload.get("company_name") or payload.get("name")
    if "logo" in payload or "logo_url" in payload:
        company.logo_url = payload.get("logo_url", payload.get("logo")) or ""
    if payload.get("business_mode"):
        mode = str(payload["business_mode"]).lower()
        if mode not in ("b2b", "b2c"):
            raise HTTPException(422, "business_mode must be b2b or b2c")
        company.business_mode = mode
    if payload.get("currency") or payload.get("default_currency"):
        cur = str(payload.get("currency") or payload["default_currency"]).upper()
        if cur not in CURRENCY_CODES:
            raise HTTPException(422, f"Unknown currency {cur!r}")
        company.currency = cur
    for field in ("language", "timezone"):
        if payload.get(field):
            setattr(company, field, payload[field])
    settings = company.settings_dict()
    if isinstance(payload.get("settings"), dict):
        settings.update(payload["settings"])
    for toggle in ("allow_self_confirm", "auto_score", "ai_actions_enabled",
                   "ai_external_consent"):
        if toggle in payload:
            settings[toggle] = bool(payload[toggle])
    if isinstance(payload.get("branding"), dict):
        branding = dict(settings.get("branding", {}))
        branding.update(payload["branding"])
        settings["branding"] = branding
    company.settings = json.dumps(settings, default=str)
    audit(db, user, "update_settings", "companies", company.id,
          f"allow_self_confirm={settings.get('allow_self_confirm')}")
    db.commit(); db.refresh(company)
    return settings_out(company)

# ---------- audit / notifications / platform ----------
@router.get("/audit")
def list_audit(action: str = "", resource: str = "", limit: int = 200, offset: int = 0,
               user=Depends(require_company), db: Session = Depends(get_db)):
    if user.role not in ("company_manager", "accountant", "auditor"):
        raise HTTPException(403, "Audit log is available to company_manager, accountant and auditor")
    rows = db.query(AuditLog).filter(AuditLog.company_id == user.company_id) \
             .order_by(AuditLog.id.desc()).all()
    if action:
        rows = [r for r in rows if r.action == action]
    if resource:
        rows = [r for r in rows if r.resource == resource]
    total = len(rows)
    rows = rows[max(offset, 0):max(offset, 0) + max(1, min(limit, 1000))]
    items = [{"id": r.id, "company_id": r.company_id, "user_id": r.user_id,
              "actor_id": r.user_id, "actor_email": r.actor_email,
              "action": r.action, "resource": r.resource, "entity_type": r.resource,
              "resource_id": r.resource_id, "entity_id": r.resource_id,
              "detail": r.detail, "prev_hash": r.prev_hash, "hash": r.entry_hash,
              "entry_hash": r.entry_hash,
              "created_at": r.created_at.isoformat() if r.created_at else None}
             for r in rows]
    return {"items": items, "audit": items, "total": total,
            "limit": limit, "offset": offset}

def notification_out(n):
    return {"id": n.id, "company_id": n.company_id, "user_id": n.user_id,
            "title": n.title, "body": n.body, "message": n.body, "type": n.type,
            "resource": n.resource, "resource_id": n.resource_id,
            "is_read": bool(n.is_read), "read": bool(n.is_read),
            "status": "read" if n.is_read else "unread",
            "created_at": n.created_at.isoformat() if n.created_at else None}

@router.get("/notifications")
def list_notifications(limit: int = 100, offset: int = 0,
                       user=Depends(require_company), db: Session = Depends(get_db)):
    rows = db.query(Notification).filter(
        Notification.company_id == user.company_id,
        or_(Notification.user_id == user.id, Notification.user_id.is_(None))) \
        .order_by(Notification.id.desc()).all()
    total = len(rows)
    unread = len([r for r in rows if not r.is_read])
    rows = rows[max(offset, 0):max(offset, 0) + max(1, min(limit, 1000))]
    items = [notification_out(r) for r in rows]
    return {"items": items, "notifications": items, "total": total,
            "unread": unread, "unread_count": unread}

@router.post("/notifications/{notification_id}/read")
def mark_notification_read(notification_id: int, user=Depends(require_company),
                           db: Session = Depends(get_db)):
    n = db.query(Notification).filter(
        Notification.id == notification_id,
        Notification.company_id == user.company_id,
        or_(Notification.user_id == user.id, Notification.user_id.is_(None))).first()
    if not n:
        raise HTTPException(404, "notification not found")
    n.is_read = True
    db.commit()
    return notification_out(n)

@router.get("/platform/companies")
def platform_companies(user=Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "platform_admin":
        raise HTTPException(403, "Only platform_admin can list platform companies")
    rows = []
    for c in db.query(Company).order_by(Company.id).all():
        rows.append({"id": c.id, "name": c.name, "slug": c.slug,
                     "hosting_mode": c.hosting_mode, "plan": c.plan,
                     "status": c.status, "language": c.language,
                     "currency": c.currency, "timezone": c.timezone,
                     "user_count": db.query(User).filter(User.company_id == c.id).count(),
                     "created_at": c.created_at.isoformat() if c.created_at else None})
    return {"items": rows, "companies": rows, "total": len(rows)}

# =====================================================================
# Enhancements: currencies, B2B/B2C, contacts/accounts, custom fields,
# CSV import, lead forms, lead scoring, AI assistant + credits +
# approval-gated actions, briefings, forecast, smart targets,
# automations, developer API keys/webhooks/connected apps,
# integrations catalog with manager approval, billing/usage.
# All tenant-scoped; secrets stored only as sha256 hashes under
# ``_``-prefixed data keys (stripped by serialize) and shown once.
# =====================================================================

def _hash_secret(secret):
    return hashlib.sha256((secret or "").encode()).hexdigest()

def _mask(secret):
    s = secret or ""
    return ("••••" + s[-4:]) if len(s) > 4 else "••••"

def _require_manager(user):
    if user.role != "company_manager":
        raise HTTPException(403, "Only company_manager can perform this action")

def _require_write_role(user):
    if user.role in READ_ONLY_ROLES or user.role == "platform_admin":
        raise HTTPException(403, f"Role {user.role} is read-only here")

def _tenant_row(db, user, resource, rid):
    model = RESOURCE_MODELS[resource]
    obj = db.query(model).filter(model.company_id == user.company_id,
                                 model.id == rid).first()
    if not obj:
        raise HTTPException(404, f"{resource[:-1]} not found")
    return obj

def _merge_data(obj, updates):
    data = data_of(obj)
    data.update(updates)
    obj.data = json.dumps(data, default=str)
    return data

# ---------- currencies ----------
@router.get("/currencies")
def list_currencies(user=Depends(require_company)):
    return {"items": CURRENCIES, "currencies": CURRENCIES,
            "total": len(CURRENCIES)}

@router.get("/currencies/{code}")
def get_currency(code: str, user=Depends(require_company)):
    cur = CURRENCY_BY_CODE.get((code or "").upper())
    if not cur:
        raise HTTPException(404, f"Unknown currency {code}")
    return cur

# ---------- contacts & accounts (dedicated aliases over generic logic) ----------
def _alias_list(resource, user, db, q="", status="", limit=200, offset=0):
    return list_resource(resource, q=q, status=status, limit=limit,
                         offset=offset, user=user, db=db)

@router.get("/contacts")
def list_contacts(q: str = "", status: str = "", limit: int = 200,
                  offset: int = 0, user=Depends(require_company),
                  db: Session = Depends(get_db)):
    return _alias_list("contacts", user, db, q, status, limit, offset)

@router.post("/contacts", status_code=201)
def create_contact(payload: dict, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    require_write(user, "contacts")
    return serialize(create_resource_obj(db, user, "contacts", payload),
                     db, "contacts")

@router.get("/contacts/{rid}")
def get_contact(rid: int, user=Depends(require_company),
                db: Session = Depends(get_db)):
    return serialize(get_obj(db, user, "contacts", rid), db, "contacts")

@router.patch("/contacts/{rid}")
def update_contact(rid: int, payload: dict, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    return update_resource("contacts", rid, payload, user=user, db=db)

@router.delete("/contacts/{rid}")
def delete_contact(rid: int, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    return delete_resource("contacts", rid, user=user, db=db)

@router.get("/accounts")
def list_accounts(q: str = "", status: str = "", limit: int = 200,
                  offset: int = 0, user=Depends(require_company),
                  db: Session = Depends(get_db)):
    return _alias_list("accounts", user, db, q, status, limit, offset)

@router.post("/accounts", status_code=201)
def create_account(payload: dict, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    require_write(user, "accounts")
    return serialize(create_resource_obj(db, user, "accounts", payload),
                     db, "accounts")

@router.get("/accounts/{rid}")
def get_account(rid: int, user=Depends(require_company),
                db: Session = Depends(get_db)):
    return serialize(get_obj(db, user, "accounts", rid), db, "accounts")

@router.patch("/accounts/{rid}")
def update_account(rid: int, payload: dict, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    return update_resource("accounts", rid, payload, user=user, db=db)

@router.delete("/accounts/{rid}")
def delete_account(rid: int, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    return delete_resource("accounts", rid, user=user, db=db)

# ---------- custom lead fields ----------
CUSTOM_FIELD_TYPES = {"text", "number", "date", "select", "boolean", "email",
                      "phone", "url"}

def custom_field_out(obj):
    out = serialize(obj, None, "custom_fields")
    d = data_of(obj)
    out.update({"key": d.get("key") or obj.code, "label": d.get("label") or obj.name,
                "field_type": d.get("field_type", "text"),
                "required": bool(d.get("required")),
                "options": d.get("options", [])})
    return out

def custom_field_defs(db, company_id):
    return [f for f in tenant_objs(db, company_id, "custom_fields")
            if f.status != "disabled"]

def validate_custom_field_values(db, user, values):
    defs = {data_of(f).get("key") or f.code: f
            for f in custom_field_defs(db, user.company_id)}
    errors = []
    for key, value in (values or {}).items():
        f = defs.get(key)
        if not f:
            errors.append(f"Unknown custom field: {key}")
            continue
        d = data_of(f)
        ftype = d.get("field_type", "text")
        if value in (None, ""):
            if d.get("required"):
                errors.append(f"Custom field {key} is required")
            continue
        if ftype == "number":
            try:
                Decimal(str(value))
            except Exception:
                errors.append(f"Custom field {key} must be a number")
        elif ftype == "date":
            try:
                date.fromisoformat(str(value)[:10])
            except ValueError:
                errors.append(f"Custom field {key} must be a date (YYYY-MM-DD)")
        elif ftype == "select" and d.get("options") and value not in d["options"]:
            errors.append(f"Custom field {key} must be one of {d['options']}")
        elif ftype == "boolean" and not isinstance(value, bool):
            errors.append(f"Custom field {key} must be true/false")
        elif ftype == "email" and "@" not in str(value):
            errors.append(f"Custom field {key} must be an email")
    if errors:
        raise HTTPException(422, "; ".join(errors))
    return True

@router.get("/custom-fields")
def list_custom_fields(user=Depends(require_company),
                       db: Session = Depends(get_db)):
    rows = [custom_field_out(f) for f in tenant_objs(db, user.company_id,
                                                     "custom_fields")]
    return {"items": rows, "fields": rows, "total": len(rows)}

@router.post("/custom-fields", status_code=201)
def create_custom_field(payload: dict, user=Depends(require_company),
                        db: Session = Depends(get_db)):
    require_write(user, "custom_fields")
    key = re.sub(r"[^a-z0-9_]+", "_",
                 (payload.get("key") or payload.get("label")
                  or payload.get("name") or "").strip().lower()).strip("_")
    if not key:
        raise HTTPException(422, "key or label is required")
    ftype = payload.get("field_type") or payload.get("type") or "text"
    if ftype not in CUSTOM_FIELD_TYPES:
        raise HTTPException(422, f"field_type must be one of {sorted(CUSTOM_FIELD_TYPES)}")
    for f in tenant_objs(db, user.company_id, "custom_fields"):
        if (data_of(f).get("key") or f.code) == key:
            raise HTTPException(409, f"Custom field {key} already exists")
    obj, _ = raw_create(db, user, "custom_fields", normalize_payload(
        "custom_fields",
        {"name": payload.get("label") or payload.get("name") or key,
         "title": payload.get("label") or payload.get("name") or key,
         "code": key, "status": "active", "key": key,
         "label": payload.get("label") or payload.get("name") or key,
         "field_type": ftype, "required": bool(payload.get("required")),
         "options": payload.get("options") or []}, user))
    audit(db, user, "create", "custom_fields", obj.id, key)
    db.commit(); db.refresh(obj)
    return custom_field_out(obj)

@router.patch("/custom-fields/{rid}")
def update_custom_field(rid: int, payload: dict, user=Depends(require_company),
                        db: Session = Depends(get_db)):
    require_write(user, "custom_fields")
    obj = _tenant_row(db, user, "custom_fields", rid)
    d = data_of(obj)
    for field in ("label", "required", "options"):
        if field in payload:
            d[field] = payload[field]
    if payload.get("field_type") or payload.get("type"):
        ftype = payload.get("field_type") or payload.get("type")
        if ftype not in CUSTOM_FIELD_TYPES:
            raise HTTPException(422, "Invalid field_type")
        d["field_type"] = ftype
    if payload.get("label") or payload.get("name"):
        obj.name = obj.title = payload.get("label") or payload.get("name")
        d["label"] = obj.name
    if payload.get("status") in ("active", "disabled"):
        obj.status = payload["status"]
    obj.data = json.dumps(d, default=str)
    audit(db, user, "update", "custom_fields", obj.id, d.get("key", ""))
    db.commit(); db.refresh(obj)
    return custom_field_out(obj)

@router.delete("/custom-fields/{rid}")
def delete_custom_field(rid: int, user=Depends(require_company),
                        db: Session = Depends(get_db)):
    require_write(user, "custom_fields")
    obj = _tenant_row(db, user, "custom_fields", rid)
    db.delete(obj)
    audit(db, user, "delete", "custom_fields", rid)
    db.commit()
    return {"deleted": True, "id": rid}

@router.get("/leads/{lead_id}/custom-fields")
def get_lead_custom_fields(lead_id: int, user=Depends(require_company),
                           db: Session = Depends(get_db)):
    lead = get_obj(db, user, "leads", lead_id)
    values = data_of(lead).get("custom_fields") or {}
    return {"lead_id": lead.id, "values": values, "custom_fields": values,
            "definitions": [custom_field_out(f) for f in
                            custom_field_defs(db, user.company_id)]}

@router.post("/leads/{lead_id}/custom-fields")
def set_lead_custom_fields(lead_id: int, payload: dict,
                           user=Depends(require_company),
                           db: Session = Depends(get_db)):
    require_write(user, "leads")
    lead = get_obj(db, user, "leads", lead_id)
    values = payload.get("values") or payload.get("custom_fields") or payload
    if not isinstance(values, dict):
        raise HTTPException(422, "values object is required")
    validate_custom_field_values(db, user, values)
    d = data_of(lead)
    merged = dict(d.get("custom_fields") or {})
    merged.update(values)
    d["custom_fields"] = merged
    lead.data = json.dumps(d, default=str)
    audit(db, user, "update_custom_fields", "leads", lead.id,
          ",".join(sorted(values)))
    db.commit(); db.refresh(lead)
    return {"lead_id": lead.id, "values": merged, "custom_fields": merged,
            "lead": serialize(lead, db, "leads")}

# ---------- CSV import (leads / contacts) ----------
IMPORT_FIELDS = {
    "leads": ["name", "email", "phone", "company_name", "source", "status",
              "amount", "currency", "description", "notes"],
    "contacts": ["name", "email", "phone", "company_name", "title",
                 "description", "notes"],
}
_IMPORT_ALIASES = {"full_name": "name", "lead_name": "name",
                   "contact_name": "name", "e_mail": "email",
                   "mobile": "phone", "telephone": "phone",
                   "company": "company_name", "organization": "company_name",
                   "value": "amount", "estimated_value": "amount",
                   "note": "notes"}

def _parse_csv(payload):
    text = payload.get("csv_text") or payload.get("csv") \
        or payload.get("content") or ""
    if not text or not str(text).strip():
        raise HTTPException(422, "csv_text is required")
    reader = csv.DictReader(io.StringIO(str(text).lstrip("\ufeff")))
    if not reader.fieldnames:
        raise HTTPException(422, "CSV header row is required")
    headers = [h.strip() for h in reader.fieldnames if h and h.strip()]
    rows = []
    for raw in reader:
        row = {(k.strip() if k else k): (v.strip() if isinstance(v, str) else v)
               for k, v in raw.items() if k and k.strip()}
        if any(row.values()):
            rows.append(row)
    return headers, rows

def _suggest_mapping(headers, resource):
    mapping = {}
    allowed = IMPORT_FIELDS[resource]
    for h in headers:
        norm = re.sub(r"[^a-z0-9]+", "_", h.strip().lower()).strip("_")
        target = norm if norm in allowed else _IMPORT_ALIASES.get(norm)
        if target and target not in mapping.values():
            mapping[h] = target
    return mapping

def _import_plan(payload, user):
    resource = (payload.get("resource") or "leads").replace("-", "_")
    if resource not in IMPORT_FIELDS:
        raise HTTPException(422, "resource must be leads or contacts")
    headers, rows = _parse_csv(payload)
    mapping = payload.get("mapping") or _suggest_mapping(headers, resource)
    if not isinstance(mapping, dict):
        raise HTTPException(422, "mapping must be an object {csv_header: field}")
    for src, dst in mapping.items():
        if dst and dst not in IMPORT_FIELDS[resource]:
            raise HTTPException(422, f"Cannot map to unknown field {dst!r}")
    planned, errors = [], []
    for i, row in enumerate(rows, start=2):  # row 1 is the header
        item = {}
        for src, dst in mapping.items():
            if dst and row.get(src) not in (None, ""):
                item[dst] = row[src]
        row_errors = []
        if not item.get("name") and not item.get("email"):
            row_errors.append("name or email is required")
        if item.get("email") and "@" not in item["email"]:
            row_errors.append("invalid email")
        if item.get("amount"):
            try:
                if Decimal(str(item["amount"]).replace(",", "")) < 0:
                    row_errors.append("amount cannot be negative")
                item["amount"] = str(Decimal(str(item["amount"]).replace(",", "")))
            except Exception:
                row_errors.append("invalid amount")
        if item.get("currency"):
            item["currency"] = item["currency"].upper()
            if item["currency"] not in CURRENCY_CODES:
                row_errors.append(f"unknown currency {item['currency']}")
        if row_errors:
            errors.append({"row": i, "errors": row_errors, "data": row})
        else:
            planned.append(item)
    return resource, headers, mapping, planned, errors

@router.post("/imports/preview")
def import_preview(payload: dict, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    _require_write_role(user)
    resource, headers, mapping, planned, errors = _import_plan(payload, user)
    return {"resource": resource, "headers": headers, "mapping": mapping,
            "suggested_mapping": _suggest_mapping(headers, resource),
            "available_fields": IMPORT_FIELDS[resource],
            "preview": planned[:10], "valid_rows": len(planned),
            "invalid_rows": len(errors), "errors": errors,
            "total_rows": len(planned) + len(errors)}

@router.post("/imports/commit", status_code=201)
def import_commit(payload: dict, user=Depends(require_company),
                  db: Session = Depends(get_db)):
    require_write(user, "leads" if (payload.get("resource") or "leads") == "leads"
                  else "contacts")
    resource, headers, mapping, planned, errors = _import_plan(payload, user)
    created_ids = []
    for item in planned:
        item = dict(item)
        item.setdefault("source", "csv_import") if resource == "leads" else None
        item.setdefault("name", item.get("email", ""))
        obj = create_resource_obj(db, user, resource, item)
        created_ids.append(obj.id)
    job, _ = raw_create(db, user, "import_jobs", normalize_payload(
        "import_jobs",
        {"name": f"CSV import {resource}", "title": f"CSV import {resource}",
         "status": "completed", "resource": resource, "mapping": mapping,
         "created_ids": created_ids, "created_count": len(created_ids),
         "error_count": len(errors), "errors": errors}, user))
    audit(db, user, "csv_import", resource, job.id,
          f"created={len(created_ids)} errors={len(errors)}")
    db.commit(); db.refresh(job)
    return {"id": job.id, "resource": resource, "mapping": mapping,
            "created": len(created_ids), "created_ids": created_ids,
            "errors": errors, "error_count": len(errors),
            "total_rows": len(planned) + len(errors)}

@router.get("/imports")
def list_imports(user=Depends(require_company), db: Session = Depends(get_db)):
    rows = [serialize(r, db, "import_jobs")
            for r in tenant_objs(db, user.company_id, "import_jobs")]
    return {"items": rows, "total": len(rows)}

# ---------- lead forms + public submit ----------
def lead_form_out(obj, include_token=True):
    out = serialize(obj, None, "lead_forms")
    d = data_of(obj)
    out.update({"slug": d.get("slug") or obj.code,
                "fields": d.get("fields") or
                [{"key": "name", "label": "Name", "required": True},
                 {"key": "email", "label": "Email", "required": True},
                 {"key": "phone", "label": "Phone", "required": False},
                 {"key": "company_name", "label": "Company", "required": False},
                 {"key": "message", "label": "Message", "required": False}],
                "redirect_url": d.get("redirect_url", ""),
                "success_message": d.get("success_message",
                                         "Thank you, we will contact you soon.")})
    if include_token:
        out["public_token"] = d.get("public_token", "")
    slug = out["slug"]
    out["public_url"] = f"/api/public/forms/{slug}"
    out["embed_snippet"] = (
        f'<form method="post" action="/api/public/forms/{slug}/submit">'
        f'<input type="hidden" name="token" value="{d.get("public_token", "")}">'
        f'<!-- add inputs named: name, email, phone, company_name, message -->'
        f'<button type="submit">Submit</button></form>')
    out["embed_info"] = {"method": "POST",
                         "endpoint": f"/api/public/forms/{slug}/submit",
                         "content_type": "application/json",
                         "fields": [f["key"] for f in out["fields"]]}
    return out

def _unique_form_slug(db, base):
    slug, n = slugify(base) or "form", 1
    existing = {data_of(f).get("slug")
                for f in db.query(RESOURCE_MODELS["lead_forms"]).all()}
    candidate = slug
    while candidate in existing:
        n += 1
        candidate = f"{slug}-{n}"
    return candidate

@router.get("/lead-forms")
def list_lead_forms(user=Depends(require_company),
                    db: Session = Depends(get_db)):
    rows = [lead_form_out(f) for f in tenant_objs(db, user.company_id,
                                                  "lead_forms")]
    return {"items": rows, "forms": rows, "total": len(rows)}

@router.post("/lead-forms", status_code=201)
def create_lead_form(payload: dict, user=Depends(require_company),
                     db: Session = Depends(get_db)):
    require_write(user, "lead_forms")
    name = payload.get("name") or payload.get("title") or "Lead form"
    slug = _unique_form_slug(db, payload.get("slug") or name)
    fields = payload.get("fields") if isinstance(payload.get("fields"), list) else None
    obj, _ = raw_create(db, user, "lead_forms", normalize_payload(
        "lead_forms",
        {"name": name, "title": name, "code": slug,
         "status": payload.get("status") or "active",
         "description": payload.get("description", ""),
         "slug": slug, "public_token": secrets.token_urlsafe(24),
         "fields": fields, "redirect_url": payload.get("redirect_url", ""),
         "success_message": payload.get("success_message", "")}, user))
    audit(db, user, "create", "lead_forms", obj.id, slug)
    db.commit(); db.refresh(obj)
    return lead_form_out(obj)

@router.get("/lead-forms/{rid}")
def get_lead_form(rid: int, user=Depends(require_company),
                  db: Session = Depends(get_db)):
    return lead_form_out(_tenant_row(db, user, "lead_forms", rid))

@router.patch("/lead-forms/{rid}")
def update_lead_form(rid: int, payload: dict, user=Depends(require_company),
                     db: Session = Depends(get_db)):
    require_write(user, "lead_forms")
    obj = _tenant_row(db, user, "lead_forms", rid)
    if payload.get("name") or payload.get("title"):
        obj.name = obj.title = payload.get("name") or payload.get("title")
    if payload.get("status") in ("active", "disabled", "draft"):
        obj.status = payload["status"]
    if "description" in payload:
        obj.description = payload["description"]
    d = data_of(obj)
    for field in ("fields", "redirect_url", "success_message"):
        if field in payload:
            d[field] = payload[field]
    if payload.get("regenerate_token"):
        d["public_token"] = secrets.token_urlsafe(24)
    obj.data = json.dumps(d, default=str)
    audit(db, user, "update", "lead_forms", obj.id, d.get("slug", ""))
    db.commit(); db.refresh(obj)
    return lead_form_out(obj)

@router.delete("/lead-forms/{rid}")
def delete_lead_form(rid: int, user=Depends(require_company),
                     db: Session = Depends(get_db)):
    require_write(user, "lead_forms")
    obj = _tenant_row(db, user, "lead_forms", rid)
    db.delete(obj)
    audit(db, user, "delete", "lead_forms", rid)
    db.commit()
    return {"deleted": True, "id": rid}

def _public_form(db, slug):
    for f in db.query(RESOURCE_MODELS["lead_forms"]).all():
        if data_of(f).get("slug") == slug or f.code == slug:
            if f.status != "active":
                break
            return f
    raise HTTPException(404, "Form not found")

@router.get("/public/forms/{slug}")
def public_form(slug: str, db: Session = Depends(get_db)):
    form = _public_form(db, slug)
    out = lead_form_out(form, include_token=False)
    # Never leak tenant identity through the public endpoint.
    return {"slug": out["slug"], "name": out["name"],
            "description": out["description"], "fields": out["fields"],
            "success_message": out["success_message"]}

@router.post("/public/forms/{slug}/submit", status_code=201)
def public_form_submit(slug: str, payload: dict, request: Request,
                       db: Session = Depends(get_db)):
    rate_limit(request, f"form:{slug}")
    form = _public_form(db, slug)
    d = data_of(form)
    token = payload.get("token") or payload.get("public_token") or ""
    if d.get("public_token") and token != d["public_token"]:
        raise HTTPException(403, "Invalid form token")
    if payload.get("website"):  # honeypot: pretend success, create nothing
        return {"ok": True, "message": d.get("success_message") or "Thank you."}
    fields = d.get("fields") or lead_form_out(form)["fields"]
    values = payload.get("values") if isinstance(payload.get("values"), dict) \
        else payload
    missing = [f["key"] for f in fields
               if f.get("required") and not str(values.get(f["key"]) or "").strip()]
    if missing:
        raise HTTPException(422, f"Missing required fields: {', '.join(missing)}")
    email = str(values.get("email") or "").strip().lower()
    if email and "@" not in email:
        raise HTTPException(422, "Invalid email")
    owner = db.query(User).filter(User.id == form.owner_id).first() \
        or db.query(User).filter(User.company_id == form.company_id,
                                 User.role == "company_manager").first()
    if not owner:
        raise HTTPException(404, "Form not found")
    lead_payload = {"name": values.get("name") or email or "Web lead",
                    "title": values.get("name") or email or "Web lead",
                    "email": email, "phone": values.get("phone", ""),
                    "company_name": values.get("company_name", ""),
                    "description": values.get("message", ""),
                    "source": "lead_form", "status": "new",
                    "owner_id": owner.id, "lead_form_id": form.id,
                    "lead_form_slug": slug}
    if isinstance(values.get("custom_fields"), dict):
        lead_payload["custom_fields"] = values["custom_fields"]
    lead = create_resource_obj(db, owner, "leads", lead_payload)
    audit(db, owner, "lead_form_submit", "leads", lead.id, slug)
    notify(db, form.company_id, f"New lead from form: {lead.name}",
           f"Form {slug}", user_id=owner.id, type_="lead_form",
           resource="leads", rid=lead.id)
    db.commit()
    return {"ok": True, "message": d.get("success_message") or "Thank you."}

# ---------- lead scoring (deterministic, explained) ----------
def score_lead(db, lead):
    d = data_of(lead)
    signals = []
    def add(points, signal, detail=""):
        signals.append({"signal": signal, "points": points, "detail": detail})
        return points
    score = 0
    if lead.email:
        score += add(15, "has_email", lead.email)
    if lead.phone:
        score += add(15, "has_phone")
    if d.get("company_name"):
        score += add(10, "has_company", str(d["company_name"]))
    amount = D(lead.amount or lead.total_amount or 0)
    if amount >= 50000:
        score += add(20, "high_value", money(amount))
    elif amount >= 10000:
        score += add(15, "medium_value", money(amount))
    elif amount > 0:
        score += add(8, "has_value", money(amount))
    source = str(d.get("source") or "").lower()
    if source in ("referral", "partner"):
        score += add(15, "referral_source", source)
    elif source in ("lead_form", "website", "meta_lead_ads"):
        score += add(8, "inbound_source", source)
    elif source:
        score += add(4, "known_source", source)
    status = (lead.status or "").lower()
    if status in ("qualified", "hot"):
        score += add(15, "qualified_status", status)
    elif status in ("contacted", "working"):
        score += add(8, "contacted_status", status)
    elif status == "converted":
        score += add(20, "converted", status)
    activities = [a for a in tenant_objs(db, lead.company_id, "activities")
                  if a.lead_id == lead.id]
    if activities:
        score += add(min(15, 5 * len(activities)), "engagement_activities",
                     f"{len(activities)} activities")
    if lead.description and len(lead.description) >= 20:
        score += add(5, "detailed_notes")
    custom = d.get("custom_fields") or {}
    if custom:
        score += add(min(10, 2 * len(custom)), "custom_fields_filled",
                     f"{len(custom)} fields")
    if lead.created_at:
        created = lead.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - created).days
        if age_days <= 7:
            score += add(5, "recent_lead", f"{age_days}d old")
        elif age_days > 60 and status in ("new", ""):
            score += add(-10, "stale_new_lead", f"{age_days}d old")
    score = max(0, min(100, score))
    band = "hot" if score >= 70 else "warm" if score >= 40 else "cold"
    return {"lead_id": lead.id, "score": score, "band": band,
            "temperature": band, "signals": signals,
            "explanation": "; ".join(
                f"{s['signal']} {'+' if s['points'] >= 0 else ''}{s['points']}"
                for s in signals) or "No positive signals yet."}

def persist_score(db, lead, result):
    d = data_of(lead)
    d.update({"score": result["score"], "score_band": result["band"],
              "score_signals": result["signals"],
              "scored_at": datetime.now(timezone.utc).isoformat()})
    lead.data = json.dumps(d, default=str)
    return result

def maybe_auto_score(db, user, lead):
    company = get_company(db, user)
    settings = company.settings_dict() if company else {}
    if settings.get("auto_score", True):
        persist_score(db, lead, score_lead(db, lead))

@router.post("/leads/score-all")
def score_all_leads(user=Depends(require_company),
                    db: Session = Depends(get_db)):
    _require_write_role(user)
    rows = all_objs(db, user, "leads")
    results = [persist_score(db, lead, score_lead(db, lead)) for lead in rows]
    audit(db, user, "score_all", "leads", None, f"count={len(results)}")
    db.commit()
    bands = {"hot": 0, "warm": 0, "cold": 0}
    for r in results:
        bands[r["band"]] += 1
    return {"scored": len(results), "bands": bands, "items": results,
            "results": results}

@router.post("/leads/{lead_id}/score")
def score_one_lead(lead_id: int, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    _require_write_role(user)
    lead = get_obj(db, user, "leads", lead_id)
    result = persist_score(db, lead, score_lead(db, lead))
    audit(db, user, "score_lead", "leads", lead.id, f"score={result['score']}")
    db.commit(); db.refresh(lead)
    return {**result, "lead": serialize(lead, db, "leads")}

@router.get("/leads/{lead_id}/score")
def get_lead_score(lead_id: int, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    lead = get_obj(db, user, "leads", lead_id)
    d = data_of(lead)
    if d.get("score") is not None:
        return {"lead_id": lead.id, "score": d["score"],
                "band": d.get("score_band"), "temperature": d.get("score_band"),
                "signals": d.get("score_signals", []),
                "scored_at": d.get("scored_at")}
    return score_lead(db, lead)

# ---------- AI credits ledger ----------
def credit_rows(db, company_id):
    return tenant_objs(db, company_id, "ai_credit_ledger")

def ensure_credit_account(db, user):
    rows = credit_rows(db, user.company_id)
    if not rows:  # pre-enhancement tenants get the trial grant once
        obj, _ = raw_create(db, user, "ai_credit_ledger", normalize_payload(
            "ai_credit_ledger",
            {"name": "Trial AI credits grant", "title": "Trial AI credits grant",
             "status": "posted", "amount": str(TRIAL_AI_CREDITS),
             "kind": "grant", "credits": TRIAL_AI_CREDITS,
             "reason": "trial_grant"}, user))
        db.flush()
        rows = [obj]
    return rows

def credit_balance(db, user):
    return sum(int(data_of(r).get("credits", 0)) for r in ensure_credit_account(db, user))

def charge_credits(db, user, action, detail=""):
    cost = AI_CREDIT_COSTS.get(action, 1)
    balance = credit_balance(db, user)
    if cost > 0 and balance < cost:
        raise HTTPException(402, f"Insufficient AI credits: balance {balance}, "
                                 f"{action} costs {cost}")
    if cost > 0:
        raw_create(db, user, "ai_credit_ledger", normalize_payload(
            "ai_credit_ledger",
            {"name": f"AI {action}", "title": f"AI {action}", "status": "posted",
             "kind": "usage", "credits": -cost,
             "action": action, "detail": detail}, user))
        db.flush()
    return {"cost": cost, "balance": balance - cost}

def credits_out(db, user):
    rows = ensure_credit_account(db, user)
    balance = sum(int(data_of(r).get("credits", 0)) for r in rows)
    used = -sum(int(data_of(r).get("credits", 0)) for r in rows
                if int(data_of(r).get("credits", 0)) < 0)
    ledger = [{"id": r.id, "kind": data_of(r).get("kind"),
               "credits": int(data_of(r).get("credits", 0)),
               "action": data_of(r).get("action"),
               "reason": data_of(r).get("reason"),
               "detail": data_of(r).get("detail", ""),
               "created_at": r.created_at.isoformat() if r.created_at else None}
              for r in reversed(rows)]
    return {"balance": balance, "credits_balance": balance,
            "used": used, "credits_used": used,
            "costs": AI_CREDIT_COSTS, "ledger": ledger, "items": ledger}

@router.get("/ai/credits")
def ai_credits(user=Depends(require_company), db: Session = Depends(get_db)):
    out = credits_out(db, user)
    db.commit()
    return out

@router.get("/ai/config")
def ai_config(user=Depends(require_company), db: Session = Depends(get_db)):
    company = get_company(db, user)
    settings = company.settings_dict() if company else {}
    external_configured = bool(os.getenv("AI_PROVIDER_API_KEY")
                               or os.getenv("OPENAI_API_KEY"))
    consent = bool(settings.get("ai_external_consent", False))
    return {"mode": "local_deterministic",
            "provider": "nova-crm-local",
            "actions_enabled": bool(settings.get("ai_actions_enabled", True)),
            "auto_score": bool(settings.get("auto_score", True)),
            "costs": AI_CREDIT_COSTS,
            "external_llm": {
                "configured": external_configured,
                "consent": consent,
                "live": bool(external_configured and consent),
                "status": "live" if (external_configured and consent)
                          else "not_live",
                "message": "External LLM is used only when a provider key is "
                           "configured AND the company enables "
                           "ai_external_consent; otherwise the deterministic "
                           "local assistant answers from tenant data only. "
                           "No tenant data is sent externally by default."}}

@router.get("/ai/suggestions")
def ai_suggestions(user=Depends(require_company),
                   db: Session = Depends(get_db)):
    suggestions = [
        "Summarize my pipeline", "Which deals are at risk?",
        "What follow-ups are due?", "Show revenue by currency",
        "Forecast next 3 months", "Which leads are hot?",
        "Search for <name>", "Show overdue invoices",
        "Create a lead for <name>", "Move deal <id> to Proposal"]
    return {"items": suggestions, "suggestions": suggestions,
            "prompts": suggestions}

# ---------- AI assistant (deterministic, tenant data only) ----------
def _stage_probabilities(db, company_id):
    probs = {}
    for s in tenant_objs(db, company_id, "pipeline_stages"):
        probs[(s.name or "").lower()] = s.probability if s.probability is not None else 10
    for s in DEFAULT_PIPELINE_STAGES:
        probs.setdefault(s["name"].lower(), s["probability"])
    return probs

def _deal_probability(deal, probs):
    # Stage probability wins (forecast is weighted by stage); the deal's own
    # probability is only a fallback for unknown/custom stages.
    stage_prob = probs.get((deal.stage or "").lower())
    if stage_prob is not None:
        return stage_prob
    return deal.probability if deal.probability is not None else 10

def _is_open_deal(d):
    return d.status not in ("won", "lost") and (d.stage or "").lower() not in ("won", "lost")

def _stale_days(obj):
    ts = obj.updated_at or obj.created_at
    if not ts:
        return 0
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - ts).days

def forecast_data(db, user, months=3):
    probs = _stage_probabilities(db, user.company_id)
    deals = [d for d in all_objs(db, user, "deals") if _is_open_deal(d)]
    by_currency, by_period, at_risk, stale = {}, {}, [], []
    today = date.today()
    for d in deals:
        cur = d.currency or "USD"
        value = D(d.amount or d.total_amount or 0)
        prob = _deal_probability(d, probs)
        weighted = value * Decimal(prob) / Decimal(100)
        b = by_currency.setdefault(cur, {"currency": cur, "open_deals": 0,
            "pipeline_value": Decimal(0), "weighted_value": Decimal(0)})
        b["open_deals"] += 1
        b["pipeline_value"] += value
        b["weighted_value"] += weighted
        close_raw = data_of(d).get("expected_close_date") or d.due_date
        close = None
        if close_raw:
            try:
                close = date.fromisoformat(str(close_raw)[:10])
            except ValueError:
                close = None
        period = close.strftime("%Y-%m") if close else "unscheduled"
        p = by_period.setdefault(period, {})
        pb = p.setdefault(cur, {"currency": cur, "deals": 0,
                                "pipeline_value": Decimal(0),
                                "weighted_value": Decimal(0)})
        pb["deals"] += 1
        pb["pipeline_value"] += value
        pb["weighted_value"] += weighted
        idle = _stale_days(d)
        reasons = []
        if idle >= 14:
            reasons.append(f"no update for {idle} days")
            stale.append(d)
        if close and close < today:
            reasons.append(f"expected close {close.isoformat()} has passed")
        if prob <= 25 and value >= 10000:
            reasons.append("high value, low probability")
        if reasons:
            item = serialize(d, db, "deals")
            item.update({"probability": prob, "weighted_value": money(weighted),
                         "idle_days": idle, "risk_reasons": reasons})
            at_risk.append(item)
    def _fmt(bucket):
        return {cur: {**b, "pipeline_value": money(b["pipeline_value"]),
                      "weighted_value": money(b["weighted_value"])}
                for cur, b in sorted(bucket.items())}
    periods = []
    cursor = date(today.year, today.month, 1)
    for _ in range(max(1, min(months, 12))):
        key = cursor.strftime("%Y-%m")
        periods.append({"period": key,
                        "by_currency": _fmt(by_period.get(key, {}))})
        cursor = date(cursor.year + (cursor.month // 12),
                      cursor.month % 12 + 1, 1)
    if "unscheduled" in by_period:
        periods.append({"period": "unscheduled",
                        "by_currency": _fmt(by_period["unscheduled"])})
    return {"by_currency": _fmt(by_currency), "periods": periods,
            "by_period": {p["period"]: p["by_currency"] for p in periods},
            "open_deals": len(deals),
            "at_risk": at_risk, "at_risk_count": len(at_risk),
            "stale_deals": [serialize(d, db, "deals") for d in stale],
            "stale_count": len(stale),
            "note": "Weighted value = deal value x stage probability, "
                    "grouped per currency (never summed across currencies)."}

@router.get("/forecast")
def get_forecast(months: int = 3, user=Depends(require_company),
                 db: Session = Depends(get_db)):
    return forecast_data(db, user, months)

def _assistant_answer(db, user, prompt):
    text = (prompt or "").strip()
    low = text.lower()
    summary = report_summary(db, user)
    if any(w in low for w in ("at risk", "at-risk", "risk", "stale")):
        fc = forecast_data(db, user)
        return ("at_risk",
                f"{fc['at_risk_count']} open deal(s) are at risk "
                f"({fc['stale_count']} stale for 14+ days).",
                {"at_risk": fc["at_risk"], "stale_count": fc["stale_count"]})
    if any(w in low for w in ("follow", "due", "task", "activity", "activities")):
        acts = [a for a in tenant_objs(db, user.company_id, "activities")
                if a.status in ("pending", "open", "scheduled")]
        if user.role == "sales_agent":
            acts = [a for a in acts if a.owner_id == user.id
                    or a.created_by == user.id]
        overdue = [a for a in acts if a.due_date
                   and parse_date(a.due_date) < date.today()]
        return ("follow_ups",
                f"{len(acts)} pending follow-up(s), {len(overdue)} overdue.",
                {"follow_ups": [serialize(a, db, "activities") for a in acts[:20]],
                 "overdue_count": len(overdue)})
    if any(w in low for w in ("revenue", "sales", "collected", "money",
                              "invoice", "overdue")):
        return ("revenue",
                "Revenue by currency (confirmed payments only for collected): "
                + ", ".join(f"{cur} collected {b['collected_confirmed']}, "
                            f"outstanding {b['outstanding']}"
                            for cur, b in summary["by_currency"].items())
                or "No invoices yet.",
                {"by_currency": summary["by_currency"],
                 "overdue_count": summary["overdue_count"]})
    if "forecast" in low or "weighted" in low or "projected" in low:
        fc = forecast_data(db, user)
        return ("forecast",
                "Weighted pipeline by currency: "
                + ", ".join(f"{cur} {b['weighted_value']} of "
                            f"{b['pipeline_value']}"
                            for cur, b in fc["by_currency"].items())
                or "No open deals.",
                {"forecast": fc})
    if any(w in low for w in ("hot", "score", "best lead")):
        leads = all_objs(db, user, "leads")
        scored = sorted((score_lead(db, l) for l in leads),
                        key=lambda r: -r["score"])[:10]
        names = {l.id: l.name for l in leads}
        for s in scored:
            s["name"] = names.get(s["lead_id"])
        return ("hot_leads",
                f"Top {len(scored)} lead(s) by deterministic score.",
                {"leads": scored})
    if low.startswith("search") or "find " in low:
        term = re.sub(r"^(search|find)( for)?\s+", "", low).strip()
        hits = {}
        for resource in ("leads", "deals", "contacts", "accounts", "customers"):
            rows = [serialize(r, db, resource) for r in all_objs(db, user, resource)
                    if term and term in f"{r.name} {r.title} {r.email} {r.phone} {r.code} {r.data}".lower()]
            if rows:
                hits[resource] = rows[:10]
        total = sum(len(v) for v in hits.values())
        return ("search", f"Found {total} match(es) for '{term}'.",
                {"results": hits, "term": term})
    # default: pipeline summary
    leads = all_objs(db, user, "leads")
    deals = all_objs(db, user, "deals")
    open_deals = [d for d in deals if _is_open_deal(d)]
    by_cur = {}
    for d in open_deals:
        cur = d.currency or "USD"
        by_cur[cur] = by_cur.get(cur, Decimal(0)) + D(d.amount or 0)
    return ("pipeline_summary",
            f"{len(leads)} lead(s), {len(open_deals)} open deal(s) worth "
            + (", ".join(f"{cur} {money(v)}" for cur, v in sorted(by_cur.items()))
               or "nothing yet")
            + f"; conversion rate {summary['conversion_rate']}%.",
            {"leads_count": len(leads), "open_deals": len(open_deals),
             "open_value_by_currency": {c: money(v) for c, v in by_cur.items()},
             "by_currency": summary["by_currency"],
             "conversion_rate": summary["conversion_rate"]})

@router.post("/ai/ask")
def ai_ask(payload: dict, user=Depends(require_company),
           db: Session = Depends(get_db)):
    prompt = payload.get("prompt") or payload.get("question") \
        or payload.get("message") or ""
    if not str(prompt).strip():
        raise HTTPException(422, "prompt is required")
    charge = charge_credits(db, user, "ask", str(prompt)[:200])
    intent, answer, data = _assistant_answer(db, user, str(prompt))
    audit(db, user, "ai_ask", "ai_assistant", None, intent)
    db.commit()
    return {"intent": intent, "answer": answer, "response": answer,
            "data": data, "mode": "local_deterministic",
            "credits_charged": charge["cost"],
            "credits_balance": charge["balance"]}

# ---------- AI proposed actions (explicit approval before applying) ----------
AI_ACTION_TYPES = {"create_lead", "create_note", "create_followup",
                   "move_stage", "create_quote", "create_invoice",
                   "record_payment"}

def proposal_out(obj):
    out = serialize(obj, None, "ai_proposals")
    d = data_of(obj)
    out.update({"action_type": d.get("action_type"), "params": d.get("params", {}),
                "summary": d.get("summary", ""), "result": d.get("result"),
                "approved_by": d.get("approved_by"),
                "rejected_by": d.get("rejected_by")})
    return out

def _ai_actions_enabled(db, user):
    company = get_company(db, user)
    settings = company.settings_dict() if company else {}
    return bool(settings.get("ai_actions_enabled", True))

@router.post("/ai/proposals", status_code=201)
def create_proposal(payload: dict, user=Depends(require_company),
                    db: Session = Depends(get_db)):
    _require_write_role(user)
    if not _ai_actions_enabled(db, user):
        raise HTTPException(403, "AI actions are disabled for this company "
                                 "(settings.ai_actions_enabled)")
    action_type = payload.get("action_type") or payload.get("action") \
        or payload.get("type")
    if action_type not in AI_ACTION_TYPES:
        raise HTTPException(422, f"action_type must be one of {sorted(AI_ACTION_TYPES)}")
    params = payload.get("params") if isinstance(payload.get("params"), dict) \
        else {k: v for k, v in payload.items()
              if k not in ("action_type", "action", "type", "summary")}
    charge = charge_credits(db, user, "proposal", action_type)
    obj, _ = raw_create(db, user, "ai_proposals", normalize_payload(
        "ai_proposals",
        {"name": payload.get("summary") or f"AI proposal: {action_type}",
         "title": payload.get("summary") or f"AI proposal: {action_type}",
         "status": "pending_approval", "action_type": action_type,
         "params": params,
         "summary": payload.get("summary") or f"{action_type} {params}"}, user))
    audit(db, user, "ai_propose", "ai_proposals", obj.id, action_type)
    db.commit(); db.refresh(obj)
    out = proposal_out(obj)
    out.update({"credits_charged": charge["cost"],
                "credits_balance": charge["balance"],
                "requires_approval": True})
    return out

@router.get("/ai/proposals")
def list_proposals(status: str = "", user=Depends(require_company),
                   db: Session = Depends(get_db)):
    rows = tenant_objs(db, user.company_id, "ai_proposals")
    if user.role == "sales_agent":
        rows = [r for r in rows if r.created_by == user.id]
    if status:
        rows = [r for r in rows if r.status == status]
    items = [proposal_out(r) for r in rows]
    return {"items": items, "proposals": items, "total": len(items)}

def _apply_proposal(db, user, obj):
    d = data_of(obj)
    action, params = d.get("action_type"), dict(d.get("params") or {})
    if action == "create_lead":
        lead = create_resource_obj(db, user, "leads", params)
        return {"lead_id": lead.id, "lead": serialize(lead, db, "leads")}
    if action in ("create_note", "create_followup"):
        note = params.pop("note", None) or params.pop("description", "")
        activity = create_resource_obj(db, user, "activities", {
            "name": params.pop("title", None) or params.pop("name", None)
                    or ("Follow-up" if action == "create_followup" else "Note"),
            "description": note, "note": note,
            "type": "follow_up" if action == "create_followup" else "note",
            "activity_type": "follow_up" if action == "create_followup" else "note",
            "status": "pending", **params})
        return {"activity_id": activity.id,
                "activity": serialize(activity, db, "activities")}
    if action == "move_stage":
        deal_id = params.get("deal_id") or params.get("id")
        stage = params.get("stage") or params.get("to_stage")
        if not deal_id or not stage:
            raise HTTPException(422, "deal_id and stage are required")
        deal = get_obj(db, user, "deals", int(deal_id))
        old_stage = deal.stage
        deal.stage = stage
        if stage.lower() in ("won", "lost"):
            deal.status = stage.lower()
        probs = _stage_probabilities(db, user.company_id)
        if stage.lower() in probs:
            deal.probability = probs[stage.lower()]
        audit(db, user, "ai_move_stage", "deals", deal.id,
              f"{old_stage} -> {stage}")
        evaluate_automations(db, user, "stage_changed", deal, "deals",
                             extra={"from_stage": old_stage, "to_stage": stage})
        db.flush()
        return {"deal_id": deal.id, "deal": serialize(deal, db, "deals")}
    if action == "create_quote":
        quote = create_resource_obj(db, user, "quotations", params)
        return {"quotation_id": quote.id,
                "quotation": serialize(quote, db, "quotations")}
    if action == "create_invoice":
        invoice = create_resource_obj(db, user, "invoices", params)
        return {"invoice_id": invoice.id,
                "invoice": serialize(invoice, db, "invoices")}
    if action == "record_payment":
        # Same rules as manual recording: pending until accountant confirms.
        payment = create_payment(db, user, params)
        return {"payment_id": payment.id,
                "payment": serialize(payment, db, "payments"),
                "note": "Payment recorded as pending_confirmation; an "
                        "accountant/company_manager must confirm it."}
    raise HTTPException(422, f"Unknown action_type {action}")

@router.post("/ai/proposals/{rid}/approve")
def approve_proposal(rid: int, payload: dict = None,
                     user=Depends(require_company),
                     db: Session = Depends(get_db)):
    _require_write_role(user)
    if not _ai_actions_enabled(db, user):
        raise HTTPException(403, "AI actions are disabled for this company")
    obj = _tenant_row(db, user, "ai_proposals", rid)
    if user.role == "sales_agent" and obj.created_by != user.id:
        raise HTTPException(404, "ai_proposal not found")
    if obj.status != "pending_approval":
        raise HTTPException(409, f"Proposal is {obj.status}, not pending_approval")
    result = _apply_proposal(db, user, obj)
    obj.status = "applied"
    _merge_data(obj, {"result": result, "approved_by": user.id,
                      "approved_at": datetime.now(timezone.utc).isoformat()})
    audit(db, user, "ai_approve", "ai_proposals", obj.id,
          data_of(obj).get("action_type", ""))
    db.commit(); db.refresh(obj)
    out = proposal_out(obj)
    out["result"] = result
    return out

@router.post("/ai/proposals/{rid}/reject")
def reject_proposal(rid: int, payload: dict = None,
                    user=Depends(require_company),
                    db: Session = Depends(get_db)):
    _require_write_role(user)
    obj = _tenant_row(db, user, "ai_proposals", rid)
    if user.role == "sales_agent" and obj.created_by != user.id:
        raise HTTPException(404, "ai_proposal not found")
    if obj.status != "pending_approval":
        raise HTTPException(409, f"Proposal is {obj.status}, not pending_approval")
    obj.status = "rejected"
    _merge_data(obj, {"rejected_by": user.id,
                      "rejection_reason": (payload or {}).get("reason", "")})
    audit(db, user, "ai_reject", "ai_proposals", obj.id,
          data_of(obj).get("action_type", ""))
    db.commit(); db.refresh(obj)
    return proposal_out(obj)

# ---------- AI briefing per lead/deal ----------
def _briefing(db, user, kind, obj):
    d = data_of(obj)
    lines, facts = [], {}
    if kind == "lead":
        result = score_lead(db, obj)
        facts = {"score": result["score"], "band": result["band"],
                 "signals": result["signals"], "status": obj.status,
                 "source": d.get("source"), "company_name": d.get("company_name"),
                 "email": obj.email, "phone": obj.phone,
                 "value": money(obj.amount or 0), "currency": obj.currency}
        lines = [f"Lead {obj.name} ({obj.code}) is {result['band']} "
                 f"(score {result['score']}/100).",
                 f"Status: {obj.status}; source: {d.get('source') or 'unknown'}; "
                 f"company: {d.get('company_name') or '-'}; "
                 f"value: {obj.currency or ''} {money(obj.amount or 0)}.",
                 f"Signals: {result['explanation']}"]
        acts = [a for a in tenant_objs(db, user.company_id, "activities")
                if a.lead_id == obj.id]
        lines.append(f"{len(acts)} activit(ies) logged; "
                     + ("next step: contact promptly while warm."
                        if result["band"] in ("hot", "warm")
                        else "next step: nurture or qualify contact details."))
    else:
        probs = _stage_probabilities(db, user.company_id)
        prob = _deal_probability(obj, probs)
        value = D(obj.amount or obj.total_amount or 0)
        weighted = value * Decimal(prob) / Decimal(100)
        idle = _stale_days(obj)
        quotes = [q for q in tenant_objs(db, user.company_id, "quotations")
                  if q.deal_id == obj.id]
        invoices = [i for i in tenant_objs(db, user.company_id, "invoices")
                    if i.deal_id == obj.id]
        outstanding = sum((invoice_totals(db, i)[2] for i in invoices),
                          Decimal(0))
        facts = {"stage": obj.stage, "probability": prob,
                 "value": money(value), "currency": obj.currency,
                 "weighted_value": money(weighted), "idle_days": idle,
                 "quotations": len(quotes), "invoices": len(invoices),
                 "outstanding": money(outstanding)}
        lines = [f"Deal {obj.name} ({obj.code}) is in stage {obj.stage} "
                 f"at {prob}% probability.",
                 f"Value: {obj.currency or ''} {money(value)} "
                 f"(weighted {money(weighted)}); idle {idle} day(s).",
                 f"{len(quotes)} quotation(s), {len(invoices)} invoice(s), "
                 f"outstanding {obj.currency or ''} {money(outstanding)}.",
                 "Risk: stale - follow up now." if idle >= 14
                 else "No staleness risk detected."]
    return "\n".join(lines), facts

@router.post("/ai/briefing")
def ai_briefing(payload: dict, user=Depends(require_company),
                db: Session = Depends(get_db)):
    if payload.get("lead_id"):
        kind, obj = "lead", get_obj(db, user, "leads", int(payload["lead_id"]))
    elif payload.get("deal_id"):
        kind, obj = "deal", get_obj(db, user, "deals", int(payload["deal_id"]))
    else:
        raise HTTPException(422, "lead_id or deal_id is required")
    charge = charge_credits(db, user, "briefing", f"{kind}={obj.id}")
    text, facts = _briefing(db, user, kind, obj)
    audit(db, user, "ai_briefing", f"{kind}s", obj.id, "")
    db.commit()
    return {"kind": kind, f"{kind}_id": obj.id, "briefing": text,
            "summary": text, "facts": facts, "mode": "local_deterministic",
            "credits_charged": charge["cost"],
            "credits_balance": charge["balance"]}

# ---------- smart targets ----------
def target_out(obj):
    out = serialize(obj, None, "sales_targets")
    d = data_of(obj)
    out.update({"period": d.get("period"), "month": d.get("period"),
                "metric": d.get("metric", "revenue"),
                "target_amount": money(obj.amount or obj.total_amount or 0),
                "user_id": d.get("user_id") or obj.owner_id})
    return out

@router.get("/targets")
def list_targets(period: str = "", user=Depends(require_company),
                 db: Session = Depends(get_db)):
    rows = tenant_objs(db, user.company_id, "sales_targets")
    if period:
        rows = [r for r in rows if data_of(r).get("period") == period]
    items = [target_out(r) for r in rows]
    return {"items": items, "targets": items, "total": len(items)}

@router.post("/targets", status_code=201)
def create_target(payload: dict, user=Depends(require_company),
                  db: Session = Depends(get_db)):
    require_write(user, "sales_targets")
    period = payload.get("period") or payload.get("month") \
        or date.today().strftime("%Y-%m")
    if not re.match(r"^\d{4}-\d{2}$", str(period)):
        raise HTTPException(422, "period must be YYYY-MM")
    amount = payload.get("target_amount", payload.get("amount"))
    if amount is None or D(amount) < 0:
        raise HTTPException(422, "target_amount (>=0) is required")
    company = get_company(db, user)
    obj, _ = raw_create(db, user, "sales_targets", normalize_payload(
        "sales_targets",
        {"name": payload.get("name") or f"Target {period}",
         "title": payload.get("name") or f"Target {period}",
         "status": "active", "amount": str(D(amount)),
         "total_amount": str(D(amount)),
         "currency": (payload.get("currency")
                      or (company.currency if company else "USD")),
         "owner_id": payload.get("user_id") or payload.get("owner_id") or user.id,
         "period": period, "metric": payload.get("metric", "revenue"),
         "user_id": payload.get("user_id") or payload.get("owner_id")}, user))
    audit(db, user, "create", "sales_targets", obj.id, str(period))
    db.commit(); db.refresh(obj)
    return target_out(obj)

@router.patch("/targets/{rid}")
def update_target(rid: int, payload: dict, user=Depends(require_company),
                  db: Session = Depends(get_db)):
    require_write(user, "sales_targets")
    obj = _tenant_row(db, user, "sales_targets", rid)
    if payload.get("target_amount") is not None or payload.get("amount") is not None:
        amount = D(payload.get("target_amount", payload.get("amount")))
        if amount < 0:
            raise HTTPException(422, "target_amount cannot be negative")
        obj.amount = obj.total_amount = amount
    if payload.get("currency"):
        cur = str(payload["currency"]).upper()
        if cur not in CURRENCY_CODES:
            raise HTTPException(422, f"Unknown currency {cur!r}")
        obj.currency = cur
    d = data_of(obj)
    for field in ("period", "metric", "user_id"):
        if field in payload:
            d[field] = payload[field]
    if payload.get("month"):
        d["period"] = payload["month"]
    if payload.get("status") in ("active", "disabled", "completed"):
        obj.status = payload["status"]
    obj.data = json.dumps(d, default=str)
    audit(db, user, "update", "sales_targets", obj.id, "")
    db.commit(); db.refresh(obj)
    return target_out(obj)

@router.delete("/targets/{rid}")
def delete_target(rid: int, user=Depends(require_company),
                  db: Session = Depends(get_db)):
    require_write(user, "sales_targets")
    obj = _tenant_row(db, user, "sales_targets", rid)
    db.delete(obj)
    audit(db, user, "delete", "sales_targets", rid)
    db.commit()
    return {"deleted": True, "id": rid}

def _period_bounds(period):
    year, month = int(period[:4]), int(period[5:7])
    start = date(year, month, 1)
    end = date(year + (month // 12), month % 12 + 1, 1) - timedelta(days=1)
    return start, end

def _actuals_for_period(db, user, period, currency, user_id=None):
    start, end = _period_bounds(period)
    collected = Decimal(0)
    for p in tenant_objs(db, user.company_id, "payments"):
        if p.status != "confirmed" or (p.currency or "USD") != currency:
            continue
        confirmed_at = data_of(p).get("confirmed_at")
        pdate = None
        if confirmed_at:
            try:
                pdate = date.fromisoformat(str(confirmed_at)[:10])
            except ValueError:
                pdate = None
        if pdate is None and p.created_at:
            pdate = p.created_at.date()
        if pdate and start <= pdate <= end \
                and (user_id is None or p.recorded_by == user_id):
            collected += D(p.amount or 0)
    won_value, won_count = Decimal(0), 0
    for d in tenant_objs(db, user.company_id, "deals"):
        if not (d.status == "won" or (d.stage or "").lower() == "won"):
            continue
        if (d.currency or "USD") != currency:
            continue
        if user_id is not None and d.owner_id != user_id \
                and d.created_by != user_id:
            continue
        ddate = d.updated_at.date() if d.updated_at else \
            (d.created_at.date() if d.created_at else None)
        if ddate and start <= ddate <= end:
            won_value += D(d.amount or d.total_amount or 0)
            won_count += 1
    return collected, won_value, won_count

@router.get("/targets/progress")
def targets_progress(period: str = "", user=Depends(require_company),
                     db: Session = Depends(get_db)):
    period = period or date.today().strftime("%Y-%m")
    rows = [r for r in tenant_objs(db, user.company_id, "sales_targets")
            if data_of(r).get("period") == period and r.status != "disabled"]
    items = []
    for r in rows:
        d = data_of(r)
        currency = r.currency or "USD"
        collected, won_value, won_count = _actuals_for_period(
            db, user, period, currency, d.get("user_id"))
        metric = d.get("metric", "revenue")
        actual = won_value if metric == "won_deals_value" else collected
        target = D(r.amount or r.total_amount or 0)
        pct = float((actual * 100 / target).quantize(Decimal("0.01"))) \
            if target > 0 else 0.0
        items.append({**target_out(r), "actual_amount": money(actual),
                      "collected_confirmed": money(collected),
                      "won_deals_value": money(won_value),
                      "won_deals_count": won_count,
                      "progress_percent": pct,
                      "remaining_amount": money(max(target - actual, Decimal(0)))})
    return {"period": period, "items": items, "targets": items,
            "total": len(items)}

@router.get("/targets/suggested")
def targets_suggested(period: str = "", user=Depends(require_company),
                      db: Session = Depends(get_db)):
    period = period or date.today().strftime("%Y-%m")
    start, _ = _period_bounds(period)
    history = []
    cursor = start
    for _ in range(3):
        cursor = date(cursor.year - (1 if cursor.month == 1 else 0),
                      12 if cursor.month == 1 else cursor.month - 1, 1)
        history.append(cursor.strftime("%Y-%m"))
    currencies = sorted({(p.currency or "USD") for p in
                         tenant_objs(db, user.company_id, "payments")
                         if p.status == "confirmed"}
                        | {(get_company(db, user).currency or "USD")})
    suggestions = []
    for currency in currencies:
        monthly = [_actuals_for_period(db, user, p, currency)[0]
                   for p in history]
        nonzero = [m for m in monthly if m > 0]
        avg = (sum(nonzero, Decimal(0)) / len(nonzero)) if nonzero else Decimal(0)
        suggested = (avg * Decimal("1.10")).quantize(Decimal("0.01"))
        suggestions.append({
            "period": period, "currency": currency, "metric": "revenue",
            "suggested_amount": money(suggested),
            "based_on_months": history,
            "monthly_collected": [money(m) for m in monthly],
            "basis": "average confirmed collections of last 3 months +10%"
                     if nonzero else "no confirmed-payment history yet; "
                                     "suggestion is 0 until history exists"})
    return {"period": period, "items": suggestions,
            "suggestions": suggestions, "total": len(suggestions)}

# ---------- automations ----------
AUTOMATION_TRIGGERS = {"lead_created", "deal_created", "stage_changed",
                       "payment_confirmed", "followup_due", "stale_check"}
AUTOMATION_ACTIONS = {"notify", "assign", "move_stage", "add_note",
                      "add_tag", "create_task", "webhook"}

def automation_out(obj):
    out = serialize(obj, None, "automation_rules")
    d = data_of(obj)
    out.update({"trigger": d.get("trigger"), "conditions": d.get("conditions", []),
                "actions": d.get("actions", []),
                "enabled": obj.status == "enabled"})
    return out

def _validate_automation(payload):
    trigger = payload.get("trigger")
    if trigger not in AUTOMATION_TRIGGERS:
        raise HTTPException(422, f"trigger must be one of {sorted(AUTOMATION_TRIGGERS)}")
    actions = payload.get("actions")
    if not isinstance(actions, list) or not actions:
        raise HTTPException(422, "actions (non-empty list) is required")
    for a in actions:
        if not isinstance(a, dict) or a.get("type") not in AUTOMATION_ACTIONS:
            raise HTTPException(422, f"action type must be one of {sorted(AUTOMATION_ACTIONS)}")
    conditions = payload.get("conditions") or []
    if isinstance(conditions, dict):
        conditions = [conditions]
    if not isinstance(conditions, list):
        raise HTTPException(422, "conditions must be a list")
    return trigger, conditions, actions

@router.get("/automations")
def list_automations(user=Depends(require_company),
                     db: Session = Depends(get_db)):
    rows = [automation_out(r) for r in tenant_objs(db, user.company_id,
                                                   "automation_rules")]
    return {"items": rows, "automations": rows, "rules": rows,
            "total": len(rows), "triggers": sorted(AUTOMATION_TRIGGERS),
            "action_types": sorted(AUTOMATION_ACTIONS)}

@router.post("/automations", status_code=201)
def create_automation(payload: dict, user=Depends(require_company),
                      db: Session = Depends(get_db)):
    require_write(user, "automation_rules")
    trigger, conditions, actions = _validate_automation(payload)
    name = payload.get("name") or payload.get("title") or f"Automation: {trigger}"
    enabled = payload.get("enabled", True)
    obj, _ = raw_create(db, user, "automation_rules", normalize_payload(
        "automation_rules",
        {"name": name, "title": name,
         "status": "enabled" if enabled else "disabled",
         "description": payload.get("description", ""),
         "trigger": trigger, "conditions": conditions, "actions": actions},
        user))
    audit(db, user, "create", "automation_rules", obj.id, trigger)
    db.commit(); db.refresh(obj)
    return automation_out(obj)

@router.patch("/automations/{rid}")
def update_automation(rid: int, payload: dict, user=Depends(require_company),
                      db: Session = Depends(get_db)):
    require_write(user, "automation_rules")
    obj = _tenant_row(db, user, "automation_rules", rid)
    d = data_of(obj)
    merged = {"trigger": payload.get("trigger", d.get("trigger")),
              "conditions": payload.get("conditions", d.get("conditions", [])),
              "actions": payload.get("actions", d.get("actions", []))}
    trigger, conditions, actions = _validate_automation(merged)
    d.update({"trigger": trigger, "conditions": conditions, "actions": actions})
    if payload.get("name") or payload.get("title"):
        obj.name = obj.title = payload.get("name") or payload.get("title")
    if "enabled" in payload:
        obj.status = "enabled" if payload["enabled"] else "disabled"
    if payload.get("status") in ("enabled", "disabled"):
        obj.status = payload["status"]
    obj.data = json.dumps(d, default=str)
    audit(db, user, "update", "automation_rules", obj.id, trigger)
    db.commit(); db.refresh(obj)
    return automation_out(obj)

@router.delete("/automations/{rid}")
def delete_automation(rid: int, user=Depends(require_company),
                      db: Session = Depends(get_db)):
    require_write(user, "automation_rules")
    obj = _tenant_row(db, user, "automation_rules", rid)
    db.delete(obj)
    audit(db, user, "delete", "automation_rules", rid)
    db.commit()
    return {"deleted": True, "id": rid}

@router.post("/automations/{rid}/enable")
def enable_automation(rid: int, payload: dict = None,
                      user=Depends(require_company),
                      db: Session = Depends(get_db)):
    require_write(user, "automation_rules")
    obj = _tenant_row(db, user, "automation_rules", rid)
    obj.status = "enabled"
    audit(db, user, "enable", "automation_rules", obj.id, "")
    db.commit(); db.refresh(obj)
    return automation_out(obj)

@router.post("/automations/{rid}/disable")
def disable_automation(rid: int, payload: dict = None,
                       user=Depends(require_company),
                       db: Session = Depends(get_db)):
    require_write(user, "automation_rules")
    obj = _tenant_row(db, user, "automation_rules", rid)
    obj.status = "disabled"
    audit(db, user, "disable", "automation_rules", obj.id, "")
    db.commit(); db.refresh(obj)
    return automation_out(obj)

def _condition_matches(condition, context):
    field = condition.get("field")
    operator = condition.get("operator") or condition.get("op") or "eq"
    expected = condition.get("value")
    actual = context.get(field)
    if operator == "exists":
        return actual not in (None, "")
    if operator == "eq":
        return str(actual).lower() == str(expected).lower() \
            if isinstance(actual, str) or isinstance(expected, str) \
            else actual == expected
    if operator == "neq":
        return not _condition_matches({**condition, "operator": "eq"}, context)
    if operator == "contains":
        return str(expected).lower() in str(actual or "").lower()
    if operator in ("gt", "gte", "lt", "lte"):
        try:
            a, e = Decimal(str(actual)), Decimal(str(expected))
        except Exception:
            return False
        return {"gt": a > e, "gte": a >= e, "lt": a < e, "lte": a <= e}[operator]
    if operator == "in":
        return actual in (expected or [])
    return False

def _run_automation_action(db, user, rule, action, context_obj, resource):
    atype = action.get("type")
    params = action.get("params") if isinstance(action.get("params"), dict) \
        else {k: v for k, v in action.items() if k != "type"}
    name = getattr(context_obj, "name", "") or ""
    if atype == "notify":
        notify(db, user.company_id,
               params.get("title") or f"Automation: {rule.name}",
               params.get("body") or params.get("message")
               or f"{resource} {name}",
               user_id=params.get("user_id") or getattr(context_obj, "owner_id", None),
               type_="automation", resource=resource, rid=context_obj.id)
        return "notification created (in-app only; no external sending)"
    if atype == "assign":
        target = params.get("user_id") or params.get("assigned_user_id")
        if target and db.query(User).filter(
                User.id == target, User.company_id == user.company_id).first():
            context_obj.owner_id = int(target)
            context_obj.assigned_user_id = int(target)
            return f"assigned to user {target}"
        return "assign skipped: user not in tenant"
    if atype == "move_stage":
        stage = params.get("stage") or params.get("to_stage")
        if resource == "deals" and stage:
            context_obj.stage = stage
            if stage.lower() in ("won", "lost"):
                context_obj.status = stage.lower()
            return f"deal moved to stage {stage}"
        return "move_stage skipped: not a deal or no stage"
    if atype == "add_note":
        note = params.get("note") or params.get("body") or f"Automation: {rule.name}"
        raw_create(db, user, "activities", normalize_payload("activities", {
            "name": f"Note: {name}", "title": f"Note: {name}",
            "description": note, "note": note, "type": "note",
            "activity_type": "note", "status": "completed",
            "lead_id": context_obj.id if resource == "leads" else getattr(context_obj, "lead_id", None),
            "deal_id": context_obj.id if resource == "deals" else getattr(context_obj, "deal_id", None),
            "owner_id": getattr(context_obj, "owner_id", None) or user.id}, user))
        return "note activity created"
    if atype == "add_tag":
        tag = params.get("tag")
        d = data_of(context_obj)
        tags = list(d.get("tags") or [])
        if tag and tag not in tags:
            tags.append(tag)
        d["tags"] = tags
        context_obj.data = json.dumps(d, default=str)
        return f"tag {tag!r} added"
    if atype == "create_task":
        raw_create(db, user, "activities", normalize_payload("activities", {
            "name": params.get("title") or f"Task: {name}",
            "title": params.get("title") or f"Task: {name}",
            "description": params.get("description", ""), "type": "task",
            "activity_type": "task", "status": "pending",
            "due_date": params.get("due_date"),
            "lead_id": context_obj.id if resource == "leads" else getattr(context_obj, "lead_id", None),
            "deal_id": context_obj.id if resource == "deals" else getattr(context_obj, "deal_id", None),
            "owner_id": params.get("user_id")
                        or getattr(context_obj, "owner_id", None) or user.id},
            user))
        return "task activity created"
    if atype == "webhook":
        delivery = queue_webhook_delivery(
            db, user, event=f"automation.{data_of(rule).get('trigger')}",
            payload={"resource": resource, "id": context_obj.id, "name": name},
            webhook_id=params.get("webhook_id"), url=params.get("url"))
        return f"webhook delivery queued (id={delivery.id}); not sent yet"
    return f"unknown action {atype}"

def evaluate_automations(db, user, trigger, context_obj, resource, extra=None):
    """Run enabled rules for a trigger. Never raises into the caller path
    for a single bad rule; every run is logged."""
    try:
        rules = [r for r in tenant_objs(db, user.company_id, "automation_rules")
                 if r.status == "enabled"
                 and data_of(r).get("trigger") == trigger]
    except Exception:
        return []
    executions = []
    context = serialize(context_obj, db, resource) if context_obj else {}
    context.update(extra or {})
    for rule in rules:
        d = data_of(rule)
        conditions = d.get("conditions") or []
        if not all(_condition_matches(c, context) for c in conditions
                   if isinstance(c, dict)):
            continue
        results, status = [], "completed"
        for action in d.get("actions") or []:
            try:
                results.append(_run_automation_action(
                    db, user, rule, action, context_obj, resource))
            except Exception as exc:  # log honestly, keep going
                status = "failed"
                results.append(f"{action.get('type')}: {exc}")
        execution, _ = raw_create(db, user, "automation_executions",
            normalize_payload("automation_executions", {
                "name": f"{rule.name} on {resource} {context_obj.id}",
                "title": f"{rule.name} on {resource} {context_obj.id}",
                "status": status, "parent_id": rule.id,
                "rule_id": rule.id, "trigger": trigger, "resource": resource,
                "resource_id": context_obj.id, "results": results}, user))
        executions.append(execution)
    return executions

@router.get("/automations/executions")
def list_automation_executions(user=Depends(require_company),
                               db: Session = Depends(get_db)):
    rows = [serialize(r, db, "automation_executions")
            for r in reversed(tenant_objs(db, user.company_id,
                                          "automation_executions"))]
    return {"items": rows, "executions": rows, "total": len(rows)}

@router.post("/automations/evaluate")
def evaluate_automations_endpoint(payload: dict = None,
                                  user=Depends(require_company),
                                  db: Session = Depends(get_db)):
    _require_write_role(user)
    payload = payload or {}
    trigger = payload.get("trigger") or "stale_check"
    if trigger not in ("followup_due", "stale_check"):
        raise HTTPException(422, "Manual evaluation supports followup_due "
                                 "and stale_check; other triggers fire on events")
    stale_days = int(payload.get("stale_days", 14))
    matched, executions = 0, []
    if trigger == "followup_due":
        candidates = [("activities", a) for a in
                      tenant_objs(db, user.company_id, "activities")
                      if a.status in ("pending", "open", "scheduled")
                      and a.due_date and parse_date(a.due_date) <= date.today()]
    else:
        candidates = [("deals", d) for d in tenant_objs(db, user.company_id, "deals")
                      if _is_open_deal(d) and _stale_days(d) >= stale_days]
        candidates += [("leads", l) for l in tenant_objs(db, user.company_id, "leads")
                       if l.status in ("new", "contacted")
                       and _stale_days(l) >= stale_days]
    for resource, obj in candidates:
        ran = evaluate_automations(db, user, trigger, obj, resource)
        if ran:
            matched += 1
            executions.extend(serialize(e, db, "automation_executions")
                              for e in ran)
    audit(db, user, "evaluate_automations", "automation_rules", None,
          f"{trigger} matched={matched}")
    db.commit()
    return {"trigger": trigger, "candidates": len(candidates),
            "matched": matched, "executions": executions,
            "execution_count": len(executions)}

# ---------- developer: API keys ----------
def api_key_out(obj):
    d = data_of(obj)
    return {"id": obj.id, "name": obj.name, "prefix": d.get("prefix"),
            "scopes": d.get("scopes", []), "status": obj.status,
            "last_used_at": d.get("last_used_at"),
            "expires_at": d.get("expires_at"),
            "created_at": obj.created_at.isoformat() if obj.created_at else None}

@router.get("/developer/api-keys")
def list_api_keys(user=Depends(require_company), db: Session = Depends(get_db)):
    _require_manager(user)
    rows = [api_key_out(r) for r in tenant_objs(db, user.company_id, "api_keys")]
    return {"items": rows, "api_keys": rows, "total": len(rows),
            "available_scopes": API_KEY_SCOPES}

@router.post("/developer/api-keys", status_code=201)
def create_api_key(payload: dict, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    _require_manager(user)
    scopes = payload.get("scopes") or ["leads:read"]
    if not isinstance(scopes, list) or any(s not in API_KEY_SCOPES for s in scopes):
        raise HTTPException(422, f"scopes must be a subset of {API_KEY_SCOPES}")
    secret = "nova_crm_" + secrets.token_urlsafe(32)
    obj, _ = raw_create(db, user, "api_keys", normalize_payload("api_keys", {
        "name": payload.get("name") or "API key",
        "title": payload.get("name") or "API key", "status": "active",
        "code": secret[:16], "prefix": secret[:16], "scopes": scopes,
        "expires_at": payload.get("expires_at"),
        "_key_hash": _hash_secret(secret)}, user))
    audit(db, user, "create_api_key", "api_keys", obj.id, ",".join(scopes))
    db.commit(); db.refresh(obj)
    out = api_key_out(obj)
    out.update({"api_key": secret, "key": secret,
                "warning": "Shown once. Store it securely; only its hash is kept."})
    return out

@router.post("/developer/api-keys/{rid}/revoke")
def revoke_api_key(rid: int, payload: dict = None,
                   user=Depends(require_company),
                   db: Session = Depends(get_db)):
    _require_manager(user)
    obj = _tenant_row(db, user, "api_keys", rid)
    obj.status = "revoked"
    audit(db, user, "revoke_api_key", "api_keys", obj.id, "")
    db.commit(); db.refresh(obj)
    return api_key_out(obj)

@router.delete("/developer/api-keys/{rid}")
def delete_api_key(rid: int, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    return revoke_api_key(rid, None, user=user, db=db)

def _api_key_auth(request: Request, db):
    key = request.headers.get("x-api-key") or ""
    if not key:
        raise HTTPException(401, "X-API-Key header is required")
    prefix = key[:16]
    for obj in db.query(RESOURCE_MODELS["api_keys"]).filter(
            RESOURCE_MODELS["api_keys"].code == prefix).all():
        d = data_of(obj)
        if d.get("_key_hash") == _hash_secret(key):
            if obj.status != "active":
                raise HTTPException(403, "API key is revoked")
            if d.get("expires_at") and str(d["expires_at"])[:10] < date.today().isoformat():
                raise HTTPException(403, "API key is expired")
            _merge_data(obj, {"last_used_at": datetime.now(timezone.utc).isoformat()})
            db.commit()
            return obj
    raise HTTPException(401, "Invalid API key")

def _require_scope(key_obj, scope):
    if scope not in (data_of(key_obj).get("scopes") or []):
        raise HTTPException(403, f"API key lacks scope {scope}")

@router.get("/developer/whoami")
def developer_whoami(request: Request, db: Session = Depends(get_db)):
    key = _api_key_auth(request, db)
    company = db.query(Company).filter(Company.id == key.company_id).first()
    return {"company_id": key.company_id,
            "company": company.name if company else None,
            "business_mode": getattr(company, "business_mode", "b2b") if company else None,
            "scopes": data_of(key).get("scopes", []), "key_id": key.id}

@router.get("/developer/leads")
def developer_leads(request: Request, limit: int = 100,
                    db: Session = Depends(get_db)):
    key = _api_key_auth(request, db)
    _require_scope(key, "leads:read")
    rows = tenant_objs(db, key.company_id, "leads")[:max(1, min(limit, 1000))]
    items = [serialize(r, db, "leads") for r in rows]
    return {"items": items, "total": len(items)}

# ---------- developer: webhooks ----------
WEBHOOK_EVENTS = ["lead.created", "deal.stage_changed", "payment.confirmed",
                  "invoice.created", "quotation.created", "automation"]

def webhook_out(obj):
    d = data_of(obj)
    return {"id": obj.id, "name": obj.name, "url": d.get("url"),
            "events": d.get("events", []), "status": obj.status,
            "secret_masked": d.get("secret_masked"),
            "created_at": obj.created_at.isoformat() if obj.created_at else None}

@router.get("/developer/webhooks")
def list_webhooks(user=Depends(require_company), db: Session = Depends(get_db)):
    _require_manager(user)
    rows = [webhook_out(r) for r in tenant_objs(db, user.company_id, "webhooks")]
    return {"items": rows, "webhooks": rows, "total": len(rows),
            "available_events": WEBHOOK_EVENTS}

@router.post("/developer/webhooks", status_code=201)
def create_webhook(payload: dict, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    _require_manager(user)
    url = (payload.get("url") or "").strip()
    if not url.startswith(("https://", "http://")):
        raise HTTPException(422, "url must start with https:// or http://")
    events = payload.get("events") or ["lead.created"]
    secret = "whsec_" + secrets.token_urlsafe(32)
    obj, _ = raw_create(db, user, "webhooks", normalize_payload("webhooks", {
        "name": payload.get("name") or url, "title": payload.get("name") or url,
        "status": "active", "url": url, "events": events,
        "secret_masked": _mask(secret), "_secret_hash": _hash_secret(secret)},
        user))
    audit(db, user, "create_webhook", "webhooks", obj.id, url)
    db.commit(); db.refresh(obj)
    out = webhook_out(obj)
    out.update({"signing_secret": secret,
                "warning": "Shown once. Deliveries are queued and signed with "
                           "HMAC-SHA256 (X-NOVA-Signature) by the delivery "
                           "worker; no delivery is claimed sent until a "
                           "delivery record shows a response."})
    return out

@router.patch("/developer/webhooks/{rid}")
def update_webhook(rid: int, payload: dict, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    _require_manager(user)
    obj = _tenant_row(db, user, "webhooks", rid)
    d = data_of(obj)
    if payload.get("url"):
        if not str(payload["url"]).startswith(("https://", "http://")):
            raise HTTPException(422, "url must start with https:// or http://")
        d["url"] = payload["url"]
    if isinstance(payload.get("events"), list):
        d["events"] = payload["events"]
    if payload.get("name"):
        obj.name = obj.title = payload["name"]
    if payload.get("status") in ("active", "disabled"):
        obj.status = payload["status"]
    obj.data = json.dumps(d, default=str)
    audit(db, user, "update_webhook", "webhooks", obj.id, "")
    db.commit(); db.refresh(obj)
    return webhook_out(obj)

@router.delete("/developer/webhooks/{rid}")
def delete_webhook(rid: int, user=Depends(require_company),
                   db: Session = Depends(get_db)):
    _require_manager(user)
    obj = _tenant_row(db, user, "webhooks", rid)
    db.delete(obj)
    audit(db, user, "delete_webhook", "webhooks", rid)
    db.commit()
    return {"deleted": True, "id": rid}

def queue_webhook_delivery(db, user, event, payload, webhook_id=None, url=None):
    hooks = tenant_objs(db, user.company_id, "webhooks")
    target = None
    if webhook_id:
        target = next((h for h in hooks if h.id == int(webhook_id)), None)
    if target is None and hooks:
        target = next((h for h in hooks if h.status == "active"
                       and (event in (data_of(h).get("events") or [])
                            or event.startswith("automation"))), None)
    delivery_url = url or (data_of(target).get("url") if target else None)
    delivery, _ = raw_create(db, user, "webhook_deliveries", normalize_payload(
        "webhook_deliveries", {
            "name": f"{event} delivery", "title": f"{event} delivery",
            "status": "queued", "parent_id": target.id if target else None,
            "webhook_id": target.id if target else None,
            "event": event, "url": delivery_url, "payload": payload,
            "attempts": 0,
            "note": "Queued only; no HTTP request has been sent by this API. "
                    "A delivery worker must attempt and record the response."},
        user))
    db.flush()
    return delivery

@router.get("/developer/webhooks/deliveries")
def list_webhook_deliveries(user=Depends(require_company),
                            db: Session = Depends(get_db)):
    _require_manager(user)
    rows = [serialize(r, db, "webhook_deliveries") for r in reversed(
        tenant_objs(db, user.company_id, "webhook_deliveries"))]
    return {"items": rows, "deliveries": rows, "total": len(rows)}

@router.post("/developer/webhooks/{rid}/test", status_code=201)
def test_webhook(rid: int, payload: dict = None,
                 user=Depends(require_company), db: Session = Depends(get_db)):
    _require_manager(user)
    hook = _tenant_row(db, user, "webhooks", rid)
    delivery = queue_webhook_delivery(
        db, user, event=(payload or {}).get("event", "test"),
        payload={"test": True, "webhook_id": hook.id}, webhook_id=hook.id)
    audit(db, user, "test_webhook", "webhooks", hook.id,
          f"delivery={delivery.id} queued")
    db.commit(); db.refresh(delivery)
    return serialize(delivery, db, "webhook_deliveries")

# ---------- developer: connected AI apps (OAuth-like scoped tokens) ----------
def connected_app_out(obj):
    d = data_of(obj)
    return {"id": obj.id, "name": obj.name, "client_id": d.get("client_id"),
            "scopes": d.get("scopes", []), "status": obj.status,
            "approved_by": d.get("approved_by"),
            "last_used_at": d.get("last_used_at"),
            "created_at": obj.created_at.isoformat() if obj.created_at else None}

@router.get("/developer/connected-apps")
def list_connected_apps(user=Depends(require_company),
                        db: Session = Depends(get_db)):
    _require_manager(user)
    rows = [connected_app_out(r) for r in tenant_objs(db, user.company_id,
                                                      "connected_apps")]
    return {"items": rows, "apps": rows, "total": len(rows),
            "available_scopes": API_KEY_SCOPES}

@router.post("/developer/connected-apps", status_code=201)
def create_connected_app(payload: dict, user=Depends(require_company),
                         db: Session = Depends(get_db)):
    _require_manager(user)
    scopes = payload.get("scopes") or ["leads:read"]
    if not isinstance(scopes, list) or any(s not in API_KEY_SCOPES for s in scopes):
        raise HTTPException(422, f"scopes must be a subset of {API_KEY_SCOPES}")
    client_id = "nova_app_" + secrets.token_urlsafe(16)
    client_secret = secrets.token_urlsafe(32)
    obj, _ = raw_create(db, user, "connected_apps", normalize_payload(
        "connected_apps", {
            "name": payload.get("name") or "Connected app",
            "title": payload.get("name") or "Connected app",
            "status": "pending_approval", "code": client_id,
            "client_id": client_id, "scopes": scopes,
            "description": payload.get("description", ""),
            "_client_secret_hash": _hash_secret(client_secret)}, user))
    audit(db, user, "create_connected_app", "connected_apps", obj.id,
          ",".join(scopes))
    db.commit(); db.refresh(obj)
    out = connected_app_out(obj)
    out.update({"client_secret": client_secret,
                "warning": "Shown once. The app has no access until a "
                           "company_manager approves it."})
    return out

@router.post("/developer/connected-apps/{rid}/approve")
def approve_connected_app(rid: int, payload: dict = None,
                          user=Depends(require_company),
                          db: Session = Depends(get_db)):
    _require_manager(user)
    obj = _tenant_row(db, user, "connected_apps", rid)
    if obj.status not in ("pending_approval", "revoked"):
        raise HTTPException(409, f"App is {obj.status}")
    token = "nova_at_" + secrets.token_urlsafe(32)
    obj.status = "approved"
    _merge_data(obj, {"_token_hash": _hash_secret(token),
                      "token_prefix": token[:16], "approved_by": user.id,
                      "approved_at": datetime.now(timezone.utc).isoformat()})
    audit(db, user, "approve_connected_app", "connected_apps", obj.id, "")
    db.commit(); db.refresh(obj)
    out = connected_app_out(obj)
    out.update({"access_token": token, "token_type": "bearer",
                "warning": "Shown once; only its hash is stored."})
    return out

@router.post("/developer/connected-apps/{rid}/revoke")
def revoke_connected_app(rid: int, payload: dict = None,
                         user=Depends(require_company),
                         db: Session = Depends(get_db)):
    _require_manager(user)
    obj = _tenant_row(db, user, "connected_apps", rid)
    obj.status = "revoked"
    d = data_of(obj)
    d.pop("_token_hash", None)
    obj.data = json.dumps(d, default=str)
    audit(db, user, "revoke_connected_app", "connected_apps", obj.id, "")
    db.commit(); db.refresh(obj)
    return connected_app_out(obj)

@router.get("/developer/app/whoami")
def connected_app_whoami(request: Request, db: Session = Depends(get_db)):
    token = request.headers.get("x-app-token") or ""
    auth = request.headers.get("authorization", "")
    if not token and auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    if not token:
        raise HTTPException(401, "X-App-Token header is required")
    for obj in db.query(RESOURCE_MODELS["connected_apps"]).all():
        d = data_of(obj)
        if d.get("_token_hash") and d["_token_hash"] == _hash_secret(token):
            if obj.status != "approved":
                raise HTTPException(403, "Connected app is not approved")
            _merge_data(obj, {"last_used_at":
                              datetime.now(timezone.utc).isoformat()})
            db.commit()
            return {"company_id": obj.company_id, "app_id": obj.id,
                    "name": obj.name, "client_id": d.get("client_id"),
                    "scopes": d.get("scopes", [])}
    raise HTTPException(401, "Invalid app token")

# ---------- integrations catalog + manager approval ----------
def integration_out(db, user, cat):
    row = next((r for r in tenant_objs(db, user.company_id, "tenant_integrations")
                if data_of(r).get("key") == cat["key"]), None)
    d = data_of(row) if row else {}
    status = row.status if row else "not_connected"
    return {**cat, "id": row.id if row else None, "status": status,
            "enabled": status in ("configured_mock", "live"),
            "config": d.get("config", {}),
            "secrets_masked": d.get("secrets_masked", {}),
            "requested_by": d.get("requested_by"),
            "approved_by": d.get("approved_by"),
            "verified": bool(d.get("verified")),
            "status_note": {
                "not_connected": "Not connected.",
                "pending_approval": "Awaiting company_manager approval.",
                "configured_mock": "Approved with stored configuration; no "
                                   "live external connection is claimed.",
                "live": "Credentials supplied and verified flag set by the "
                        "tenant; external behaviour depends on the provider.",
                "disabled": "Disabled by the tenant.",
                "rejected": "Rejected by company_manager.",
            }.get(status, status)}

@router.get("/integrations")
def list_integrations(user=Depends(require_company),
                      db: Session = Depends(get_db)):
    rows = [integration_out(db, user, cat) for cat in INTEGRATION_CATALOG]
    return {"items": rows, "integrations": rows, "catalog": rows,
            "total": len(rows)}

def _integration_row(db, user, key, create=False):
    if key not in INTEGRATION_KEYS:
        raise HTTPException(404, f"Unknown integration {key}")
    row = next((r for r in tenant_objs(db, user.company_id, "tenant_integrations")
                if data_of(r).get("key") == key), None)
    if row is None and create:
        cat = INTEGRATION_BY_KEY[key]
        row, _ = raw_create(db, user, "tenant_integrations", normalize_payload(
            "tenant_integrations",
            {"name": cat["name"], "title": cat["name"], "code": key,
             "status": "not_connected", "key": key, "config": {},
             "secrets_masked": {}}, user))
        db.flush()
    return row

@router.post("/integrations/{key}/request-enable")
def request_integration(key: str, payload: dict = None,
                        user=Depends(require_company),
                        db: Session = Depends(get_db)):
    _require_write_role(user)
    payload = payload or {}
    row = _integration_row(db, user, key, create=True)
    config = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    # Non-secret config only: anything secret-looking is hashed + masked.
    secrets_in = payload.get("secrets") if isinstance(payload.get("secrets"), dict) else {}
    clean_config, masked, hashes = {}, {}, {}
    for k, v in config.items():
        if any(s in k.lower() for s in ("secret", "token", "password", "api_key", "key")):
            secrets_in[k] = v
        else:
            clean_config[k] = v
    for k, v in secrets_in.items():
        masked[k] = _mask(str(v))
        hashes[k] = _hash_secret(str(v))
    row.status = "pending_approval"
    _merge_data(row, {"key": key, "config": clean_config,
                      "secrets_masked": masked, "_secret_hashes": hashes,
                      "has_credentials": bool(hashes),
                      "verified": bool(payload.get("verified")),
                      "requested_by": user.id,
                      "requested_at": datetime.now(timezone.utc).isoformat()})
    audit(db, user, "request_integration", "tenant_integrations", row.id, key)
    db.commit(); db.refresh(row)
    return integration_out(db, user, INTEGRATION_BY_KEY[key])

@router.post("/integrations/{key}/approve")
def approve_integration(key: str, payload: dict = None,
                        user=Depends(require_company),
                        db: Session = Depends(get_db)):
    _require_manager(user)
    row = _integration_row(db, user, key)
    if row is None or row.status != "pending_approval":
        raise HTTPException(409, "Integration is not pending approval")
    d = data_of(row)
    verified = bool((payload or {}).get("verified", d.get("verified")))
    # Honest status: live ONLY with credentials + explicit verified flag.
    row.status = "live" if (d.get("has_credentials") and verified) \
        else "configured_mock"
    _merge_data(row, {"approved_by": user.id, "verified": verified,
                      "approved_at": datetime.now(timezone.utc).isoformat()})
    audit(db, user, "approve_integration", "tenant_integrations", row.id,
          f"{key} status={row.status}")
    db.commit(); db.refresh(row)
    return integration_out(db, user, INTEGRATION_BY_KEY[key])

@router.post("/integrations/{key}/reject")
def reject_integration(key: str, payload: dict = None,
                       user=Depends(require_company),
                       db: Session = Depends(get_db)):
    _require_manager(user)
    row = _integration_row(db, user, key)
    if row is None or row.status != "pending_approval":
        raise HTTPException(409, "Integration is not pending approval")
    row.status = "rejected"
    _merge_data(row, {"rejected_by": user.id,
                      "rejection_reason": (payload or {}).get("reason", "")})
    audit(db, user, "reject_integration", "tenant_integrations", row.id, key)
    db.commit(); db.refresh(row)
    return integration_out(db, user, INTEGRATION_BY_KEY[key])

@router.post("/integrations/{key}/disable")
def disable_integration(key: str, payload: dict = None,
                        user=Depends(require_company),
                        db: Session = Depends(get_db)):
    _require_manager(user)
    row = _integration_row(db, user, key)
    if row is None:
        raise HTTPException(404, "Integration not connected")
    row.status = "disabled"
    audit(db, user, "disable_integration", "tenant_integrations", row.id, key)
    db.commit(); db.refresh(row)
    return integration_out(db, user, INTEGRATION_BY_KEY[key])

# ---------- billing / usage (no live payment claim) ----------
@router.get("/billing/plans")
def billing_plans(user=Depends(require_company)):
    return {"items": PLANS, "plans": PLANS, "total": len(PLANS),
            "credit_packs": CREDIT_PACKS}

@router.get("/billing/credit-packs")
def billing_credit_packs(user=Depends(require_company)):
    return {"items": CREDIT_PACKS, "credit_packs": CREDIT_PACKS,
            "total": len(CREDIT_PACKS)}

def _subscription_out(db, user):
    company = get_company(db, user)
    plan = next((p for p in PLANS if p["key"] == company.plan), PLANS[0])
    created = company.created_at
    trial_ends = None
    if created:
        trial_ends = (created + timedelta(days=14)).date().isoformat()
    status = "trial" if company.plan == "trial" else \
        ("self_hosted" if company.plan == "self_hosted" else "active")
    return {"company_id": company.id, "plan": company.plan,
            "plan_detail": plan, "status": status,
            "trial": trial_out(company),
            "no_card_required": True, "card_required": False,
            "trial_ends_at": trial_ends if status == "trial" else None,
            "hosting_mode": company.hosting_mode,
            "business_mode": getattr(company, "business_mode", "b2b"),
            "currency": company.currency,
            "payment_provider_configured": bool(
                os.getenv("BILLING_PROVIDER") and os.getenv("BILLING_API_KEY")),
            "note": "No live payment is charged by this API; checkout returns "
                    "not_configured until a billing provider is configured "
                    "and verified."}

@router.get("/billing/subscription")
def billing_subscription(user=Depends(require_company),
                         db: Session = Depends(get_db)):
    return _subscription_out(db, user)

@router.get("/billing/usage")
def billing_usage(user=Depends(require_company), db: Session = Depends(get_db)):
    company = get_company(db, user)
    plan = next((p for p in PLANS if p["key"] == company.plan), PLANS[0])
    credits = credits_out(db, user)
    seats = db.query(User).filter(User.company_id == user.company_id,
                                  User.status != "disabled").count()
    usage = {"seats": seats, "seats_included": plan["seats_included"],
             "leads": len(tenant_objs(db, user.company_id, "leads")),
             "leads_included": plan["leads_included"],
             "contacts": len(tenant_objs(db, user.company_id, "contacts")),
             "accounts": len(tenant_objs(db, user.company_id, "accounts")),
             "deals": len(tenant_objs(db, user.company_id, "deals")),
             "invoices": len(tenant_objs(db, user.company_id, "invoices")),
             "ai_credits_balance": credits["balance"],
             "ai_credits_used": credits["used"],
             "ai_credits_monthly_included": plan["ai_credits_monthly"]}
    db.commit()
    return {"plan": company.plan, "subscription": _subscription_out(db, user),
            "usage": usage, **usage}

@router.post("/billing/checkout")
def billing_checkout(payload: dict, user=Depends(require_company),
                     db: Session = Depends(get_db)):
    _require_manager(user)
    plan_key = payload.get("plan") or payload.get("plan_key")
    pack_key = payload.get("credit_pack") or payload.get("pack")
    if plan_key and plan_key not in [p["key"] for p in PLANS]:
        raise HTTPException(422, f"Unknown plan {plan_key}")
    if pack_key and pack_key not in [p["key"] for p in CREDIT_PACKS]:
        raise HTTPException(422, f"Unknown credit pack {pack_key}")
    if not plan_key and not pack_key:
        raise HTTPException(422, "plan or credit_pack is required")
    configured = bool(os.getenv("BILLING_PROVIDER")
                      and os.getenv("BILLING_API_KEY"))
    audit(db, user, "billing_checkout_request", "billing", None,
          f"plan={plan_key} pack={pack_key} configured={configured}")
    db.commit()
    if not configured:
        return {"status": "not_configured", "checkout_url": None,
                "plan": plan_key, "credit_pack": pack_key,
                "message": "Billing provider is not configured; no payment "
                           "was taken and no subscription/credits changed."}
    return {"status": "provider_configured_no_live_session",
            "checkout_url": None, "plan": plan_key, "credit_pack": pack_key,
            "message": "A billing provider is configured in the environment "
                       "but live checkout sessions are not implemented in "
                       "this API; no payment was taken."}


app.include_router(router, prefix="/api")
app.include_router(router, prefix="/api/v1")

@app.on_event("startup")
def _startup():
    if os.getenv("CREATE_TABLES_ON_STARTUP", "1") == "1":
        Base.metadata.create_all(bind=engine)
    # Optional platform-admin bootstrap from the environment (never via API).
    email = os.getenv("PLATFORM_ADMIN_EMAIL", "").strip().lower()
    password = os.getenv("PLATFORM_ADMIN_PASSWORD", "")
    if email and password:
        db = SessionLocal()
        try:
            if not db.query(User).filter(User.email == email).first():
                db.add(User(company_id=None, email=email, name="Platform Admin",
                            password_hash=hash_password(password),
                            role="platform_admin", status="active"))
                db.commit()
        finally:
            db.close()
