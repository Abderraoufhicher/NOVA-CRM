"""password reset token hash + expiry on users (idempotent, reversible)"""
from alembic import op
import sqlalchemy as sa

revision = "0003_password_reset"
down_revision = "0002_enhancements"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns("users")}
    if "password_reset_token_hash" not in columns:
        op.add_column("users", sa.Column("password_reset_token_hash",
                                         sa.String(64), nullable=True))
        op.create_index("ix_users_password_reset_token_hash", "users",
                        ["password_reset_token_hash"])
    if "password_reset_expires_at" not in columns:
        op.add_column("users", sa.Column("password_reset_expires_at",
                                         sa.DateTime(timezone=True),
                                         nullable=True))


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns("users")}
    indexes = {i["name"] for i in inspector.get_indexes("users")}
    if "ix_users_password_reset_token_hash" in indexes:
        op.drop_index("ix_users_password_reset_token_hash", table_name="users")
    with op.batch_alter_table("users") as batch:
        for column in ("password_reset_expires_at",
                       "password_reset_token_hash"):
            if column in columns:
                batch.drop_column(column)
