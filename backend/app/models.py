"""Models. Core entities explicit; CRM domain resources are real per-resource
tables built by a factory with a shared tenant-scoped shape (Decimal money
columns + JSON `data` for resource-specific attributes, merged on
serialization). Money is always serialized as strings."""
import json
from datetime import datetime, timezone
from sqlalchemy import (Column, Integer, String, Text, DateTime, Numeric,
                        Boolean, UniqueConstraint, Index)
from .db import Base

def now():
    return datetime.now(timezone.utc)

class Company(Base):
    __tablename__ = "companies"
    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False)
    slug = Column(String(120), unique=True, nullable=False, index=True)
    hosting_mode = Column(String(30), default="cloud")  # cloud | self_hosted
    business_mode = Column(String(10), default="b2b")  # b2b | b2c
    plan = Column(String(50), default="trial")
    entitlements = Column(Text, default='["crm"]')
    language = Column(String(10), default="ar")
    currency = Column(String(10), default="USD")
    timezone = Column(String(80), default="UTC")
    logo_url = Column(Text, default="")
    settings = Column(Text, default="{}")
    status = Column(String(30), default="active")
    created_at = Column(DateTime(timezone=True), default=now)
    updated_at = Column(DateTime(timezone=True), default=now, onupdate=now)
    def entitlements_list(self):
        try: return json.loads(self.entitlements or "[]")
        except Exception: return []
    def settings_dict(self):
        try: return json.loads(self.settings or "{}")
        except Exception: return {}

class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("identity_iss", "identity_sub", name="uq_identity_subject"),)
    id = Column(Integer, primary_key=True)
    company_id = Column(Integer, nullable=True, index=True)  # null = pending SSO / platform
    email = Column(String(255), unique=True, nullable=False, index=True)
    name = Column(String(255), default="")
    password_hash = Column(String(512), default="")
    role = Column(String(50), default="pending")
    status = Column(String(30), default="active")  # active | pending | invited | disabled
    language = Column(String(10), default="ar")
    invite_token = Column(String(255), nullable=True, index=True)
    # Password reset: only the sha256 hash is stored, with expiry (0003).
    password_reset_token_hash = Column(String(64), nullable=True, index=True)
    password_reset_expires_at = Column(DateTime(timezone=True), nullable=True)
    identity_iss = Column(String(512), nullable=True)
    identity_sub = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=now)
    updated_at = Column(DateTime(timezone=True), default=now, onupdate=now)

class AuditLog(Base):
    """Hash-chained per company: entry_hash = sha256(prev_hash + fields)."""
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True)
    company_id = Column(Integer, nullable=True, index=True)
    user_id = Column(Integer, nullable=True)
    actor_email = Column(String(255), default="")
    action = Column(String(120))
    resource = Column(String(120))
    resource_id = Column(Integer, nullable=True)
    detail = Column(Text, default="")
    prev_hash = Column(String(64), default="")
    entry_hash = Column(String(64), default="")
    created_at = Column(DateTime(timezone=True), default=now)

class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True)
    company_id = Column(Integer, nullable=False, index=True)
    user_id = Column(Integer, nullable=True, index=True)  # null = whole tenant
    title = Column(String(500), default="")
    body = Column(Text, default="")
    type = Column(String(80), default="info")
    resource = Column(String(120), default="")
    resource_id = Column(Integer, nullable=True)
    is_read = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=now)

# resource name -> write roles (company_manager always allowed; auditor never
# writes; platform_admin never touches tenant data)
_SALES = ["sales_manager", "sales_agent"]
RESOURCES = {
    "leads": _SALES,
    "deals": _SALES,
    "customers": _SALES + ["accountant"],
    "activities": _SALES + ["accountant"],
    "quotations": _SALES,
    "quotation_items": _SALES,
    "invoices": _SALES + ["accountant"],
    # Recording a payment is open to sales + accountant; confirming/rejecting/
    # reversing is restricted to accountant/company_manager (domain endpoints).
    "payments": _SALES + ["accountant"],
    "pipeline_stages": ["sales_manager"],
    "feature_flags": [],  # company_manager only (plus /features approve|disable)
    # --- enhancements (migration 0002) ---
    "contacts": _SALES + ["accountant"],
    "accounts": _SALES + ["accountant"],
    "custom_fields": ["sales_manager"],
    "lead_forms": ["sales_manager"],
    "sales_targets": ["sales_manager"],
    "automation_rules": ["sales_manager"],
    # Sensitive / system-managed: dedicated endpoints only, never generic CRUD
    # (secrets are stored hashed under ``_``-prefixed data keys, which the
    # serializer strips).
    "automation_executions": [],
    "api_keys": [],
    "webhooks": [],
    "webhook_deliveries": [],
    "connected_apps": [],
    "tenant_integrations": [],
    "ai_proposals": _SALES,
    "ai_credit_ledger": [],
    "import_jobs": _SALES,
}

def _make_resource(name):
    attrs = {
        "__tablename__": name,
        "__table_args__": (Index(f"ix_{name}_company_status", "company_id", "status"),
                           Index(f"ix_{name}_company_owner", "company_id", "owner_id"),
                           UniqueConstraint("company_id", "idempotency_key", name=f"uq_{name}_idem")),
        "id": Column(Integer, primary_key=True),
        "company_id": Column(Integer, nullable=False, index=True),
        "owner_id": Column(Integer, nullable=True, index=True),
        "customer_id": Column(Integer, nullable=True, index=True),
        "lead_id": Column(Integer, nullable=True, index=True),
        "deal_id": Column(Integer, nullable=True, index=True),
        "quotation_id": Column(Integer, nullable=True, index=True),
        "invoice_id": Column(Integer, nullable=True, index=True),
        "parent_id": Column(Integer, nullable=True),
        "reference_id": Column(Integer, nullable=True),
        "assigned_user_id": Column(Integer, nullable=True),
        "recorded_by": Column(Integer, nullable=True),
        "confirmed_by": Column(Integer, nullable=True),
        "status": Column(String(50), default="draft"),
        "stage": Column(String(120), default=""),
        "code": Column(String(120), default=""),
        "name": Column(String(500), default=""),
        "title": Column(String(500), default=""),
        "description": Column(Text, default=""),
        "email": Column(String(255), default=""),
        "phone": Column(String(80), default=""),
        "currency": Column(String(10), default=""),
        "amount": Column(Numeric(18, 2), nullable=True),
        "total_amount": Column(Numeric(18, 2), nullable=True),
        "subtotal": Column(Numeric(18, 2), nullable=True),
        "discount_amount": Column(Numeric(18, 2), nullable=True),
        "tax_amount": Column(Numeric(18, 2), nullable=True),
        "paid_amount": Column(Numeric(18, 2), nullable=True),
        "outstanding_amount": Column(Numeric(18, 2), nullable=True),
        "quantity": Column(Numeric(18, 3), nullable=True),
        "unit_price": Column(Numeric(18, 2), nullable=True),
        "probability": Column(Integer, nullable=True),
        "sort_order": Column(Integer, default=0),
        "due_date": Column(String(50), nullable=True),
        "issue_date": Column(String(50), nullable=True),
        "valid_until": Column(String(50), nullable=True),
        "idempotency_key": Column(String(255), nullable=True),
        "data": Column(Text, default="{}"),
        "created_by": Column(Integer, nullable=True),
        "created_at": Column(DateTime(timezone=True), default=now),
        "updated_at": Column(DateTime(timezone=True), default=now, onupdate=now),
    }
    return type("".join(p.title() for p in name.split("_")), (Base,), attrs)

RESOURCE_MODELS = {name: _make_resource(name) for name in RESOURCES}
