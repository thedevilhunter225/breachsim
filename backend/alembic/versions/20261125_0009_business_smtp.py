"""Store tenant-specific business SMTP connections and encrypted credentials."""

import sqlalchemy as sa
from alembic import op

revision = "20261125_0009"
down_revision = "20261122_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TYPE emailproviderkind ADD VALUE IF NOT EXISTS 'BUSINESS_SMTP'")
    present = {column["name"] for column in sa.inspect(bind).get_columns("email_connections")}
    for column in (sa.Column("smtp_host", sa.String(253)), sa.Column("smtp_password", sa.String())):
        if column.name not in present:
            op.add_column("email_connections", column)


def downgrade() -> None:
    # Existing campaign history can reference these connections. An older app
    # cannot deserialize BUSINESS_SMTP, so protect this data on downgrade.
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM email_connections WHERE provider = 'BUSINESS_SMTP' LIMIT 1")).first():
        raise RuntimeError("Remove business SMTP connections before downgrading this revision.")
    op.drop_column("email_connections", "smtp_password")
    op.drop_column("email_connections", "smtp_host")
