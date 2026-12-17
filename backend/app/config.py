import os

def env(name, default=""):
    return os.getenv(name, default)

DATABASE_URL = env("DATABASE_URL", "sqlite:///./nova_crm.db")
JWT_SECRET = env("JWT_SECRET", "dev-only-change-me")
JWT_EXPIRE_MINUTES = int(env("JWT_EXPIRE_MINUTES", "10080"))
CORS_ORIGINS = [o.strip() for o in env("CORS_ORIGINS", "*").split(",") if o.strip()]
APP_ENV = env("APP_ENV", "development")
HOSTING_MODE = env("HOSTING_MODE", "cloud")
AUTH_RATE_LIMIT = int(env("AUTH_RATE_LIMIT", "30"))  # per minute per ip+identifier

ROLES = ["company_manager", "sales_manager", "sales_agent", "accountant",
         "platform_admin", "auditor"]
TENANT_ROLES = ["company_manager", "sales_manager", "sales_agent", "accountant", "auditor"]
READ_ONLY_ROLES = {"auditor"}
# Roles that see every lead/deal/payment in the tenant (agents are owner-scoped).
UNSCOPED_ROLES = {"company_manager", "sales_manager", "accountant", "auditor"}

DEFAULT_PIPELINE_STAGES = [
    {"name": "New", "probability": 10, "color": "#64748b"},
    {"name": "Contacted", "probability": 25, "color": "#0ea5e9"},
    {"name": "Qualified", "probability": 50, "color": "#6366f1"},
    {"name": "Proposal", "probability": 75, "color": "#f59e0b"},
    {"name": "Won", "probability": 100, "color": "#16a34a", "is_won": True, "is_closed": True},
    {"name": "Lost", "probability": 0, "color": "#dc2626", "is_lost": True, "is_closed": True},
]

FEATURE_CATALOG = [
    {"key": "whatsapp", "name": "WhatsApp", "description": "WhatsApp messaging with leads and customers (requires external provider configuration)."},
    {"key": "email", "name": "Email", "description": "Email sending and tracking (requires SMTP/provider configuration)."},
    {"key": "ai_assistant", "name": "AI Assistant", "description": "AI assistance for sales work (requires external AI provider and consent)."},
    {"key": "forecasting", "name": "Forecasting", "description": "Sales forecasting from pipeline data."},
    {"key": "mobile", "name": "Mobile", "description": "Mobile access for the sales team."},
    {"key": "e_signature", "name": "E-Signature", "description": "Electronic signature for quotations (requires a signing provider)."},
    {"key": "integrations", "name": "Integrations", "description": "Third-party integrations and API access."},
    {"key": "customer_portal", "name": "Customer Portal", "description": "Customer-facing portal for quotations and invoices."},
    {"key": "automation", "name": "Automation", "description": "Workflow automation rules for leads, deals and follow-ups."},
]
FEATURE_KEYS = [f["key"] for f in FEATURE_CATALOG]

def identity_config():
    """Read dynamically so deployment/tests can set env without code changes."""
    issuer = env("IDENTITY_ISSUER", "").rstrip("/")
    return {
        "issuer": issuer,
        "client_id": env("IDENTITY_CLIENT_ID", "nova-crm"),
        "audience": env("IDENTITY_AUDIENCE", "nova-crm"),
        "client_secret": env("IDENTITY_CLIENT_SECRET", ""),
        "jwks_url": env("IDENTITY_JWKS_URL", f"{issuer}/.well-known/jwks.json" if issuer else ""),
        "redirect_uris": [u.strip() for u in env("IDENTITY_REDIRECT_URIS", "").split(",") if u.strip()],
        "enabled": bool(issuer),
    }
