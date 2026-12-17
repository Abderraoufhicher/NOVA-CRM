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
                  "feature_flags": "disabled"}
CODE_PREFIX = {"leads": "LEAD", "deals": "DEAL", "customers": "CUST",
               "quotations": "Q", "invoices": "INV", "payments": "PAY",
               "activities": "ACT"}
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
def company_out(c):
    if not c:
        return None
    s = c.settings_dict()
    return {"id": c.id, "name": c.name, "company_name": c.name, "slug": c.slug,
            "hosting_mode": c.hosting_mode, "plan": c.plan,
            "entitlements": c.entitlements_list(), "language": c.language,
            "currency": c.currency, "timezone": c.timezone,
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

@router.get("/config")
def config():
    return {"product": "nova-crm", "name": "NOVA CRM", "version": "1.0.0",
            "hosting": {"mode": HOSTING_MODE, "modes": ["cloud", "self_hosted"],
                        "dual_hosting": True},
            "hosting_mode": HOSTING_MODE,
            "identity": sso_public_config(), "sso": sso_public_config(),
            "roles": ROLES, "languages": ["ar", "en", "fr"],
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
    base_slug = slugify(payload.get("slug") or company_name)
    slug, n = base_slug, 1
    while db.query(Company).filter(Company.slug == slug).first():
        n += 1
        slug = f"{base_slug}-{n}"
    settings = {"allow_self_confirm": False, "branding": {}}
    company = Company(name=company_name, slug=slug, hosting_mode=hosting,
                      plan="self_hosted" if hosting == "self_hosted" else "trial",
                      entitlements=json.dumps(["crm"]), language=language,
                      currency=payload.get("currency", "USD"),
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
    if name not in RESOURCE_MODELS:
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
        if resource in ("leads", "deals", "customers", "activities", "quotations", "invoices"):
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
    payload = normalize_payload(resource, payload, user, creating=False)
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
    return {"stages": grouped, "items": grouped,
            "totals": {"deals": len(deals), "total_value": money(total_value),
                       "open_deals": len(open_deals), "open_value": money(open_value)},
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
    return {"from": date_from.isoformat() if date_from else None,
            "to": date_to.isoformat() if date_to else None,
            "agent_id": agent_id,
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
    return {**kpis, "kpis": kpis,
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
            "logo_url": company.logo_url, "currency": company.currency,
            "language": company.language, "timezone": company.timezone,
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
    for field in ("currency", "language", "timezone"):
        if payload.get(field):
            setattr(company, field, payload[field])
    settings = company.settings_dict()
    if isinstance(payload.get("settings"), dict):
        settings.update(payload["settings"])
    if "allow_self_confirm" in payload:
        settings["allow_self_confirm"] = bool(payload["allow_self_confirm"])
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
