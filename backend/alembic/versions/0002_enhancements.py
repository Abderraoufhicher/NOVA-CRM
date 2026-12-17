"""enhancements: companies.business_mode + contacts/accounts/custom fields/
lead forms/targets/automations/developer/integrations/AI/billing-usage tables

Currency columns already exist on companies and every money resource
(deals/quotations/invoices/payments/leads) from 0001; this migration adds
the B2B/B2C column and the new tenant tables. It is idempotent so a fresh
database (where 0001's create_all already built the current metadata)
upgrades cleanly, and an existing database gains only what is missing.
"""
from alembic import op
import sqlalchemy as sa
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from app.db import Base
from app import models  # noqa

revision = "0002_enhancements"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

NEW_TABLES = ["contacts", "accounts", "custom_fields", "lead_forms",
              "sales_targets", "automation_rules", "automation_executions",
              "api_keys", "webhooks", "webhook_deliveries", "connected_apps",
              "tenant_integrations", "ai_proposals", "ai_credit_ledger",
              "import_jobs"]


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "companies" in tables:
        columns = {c["name"] for c in inspector.get_columns("companies")}
        if "business_mode" not in columns:
            op.add_column("companies",
                          sa.Column("business_mode", sa.String(10),
                                    server_default="b2b"))
    for name in NEW_TABLES:
        if name not in tables:
            Base.metadata.tables[name].create(bind=bind)


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    for name in reversed(NEW_TABLES):
        if name in tables:
            Base.metadata.tables[name].drop(bind=bind)
    if "companies" in tables:
        columns = {c["name"] for c in inspector.get_columns("companies")}
        if "business_mode" in columns:
            with op.batch_alter_table("companies") as batch:
                batch.drop_column("business_mode")
