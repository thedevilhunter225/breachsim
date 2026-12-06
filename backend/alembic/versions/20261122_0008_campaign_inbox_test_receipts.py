"""Store isolated, opt-in scores for fixed-inbox delivery tests."""

import sqlalchemy as sa
from alembic import op


revision = "20261122_0008"
down_revision = "20260824_0007"
branch_labels = None
depends_on = None

_TABLE = "campaign_inbox_test_receipts"


def upgrade() -> None:
    # A fresh install's initial revision creates the current application metadata.
    if sa.inspect(op.get_bind()).has_table(_TABLE):
        return
    op.create_table(
        _TABLE,
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("campaign_id", sa.Uuid(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.Column("points", sa.Integer()),
    )
    op.create_index("ix_campaign_inbox_test_receipts_campaign_id", _TABLE, ["campaign_id"])


def downgrade() -> None:
    op.drop_table(_TABLE)
