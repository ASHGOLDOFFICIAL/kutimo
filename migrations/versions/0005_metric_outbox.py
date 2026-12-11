"""Persist authoritative metric snapshots and their delivery outbox."""

import sqlalchemy as sa
from alembic import op

revision = "0005_metric_outbox"
down_revision = "0004_habit_time_zone"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "metric_snapshots",
        sa.Column("application_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("metric_key", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint(
            "application_id", "user_id", "metric_key", name="metric_snapshots_pk"
        ),
        sa.CheckConstraint("version > 0", name="metric_snapshots_version_positive"),
    )
    op.create_table(
        "metric_outbox",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("event_id", name="metric_outbox_pk"),
    )
    op.create_index(
        "metric_outbox_delivery_order_idx",
        "metric_outbox",
        ["created_at", "event_id"],
    )


def downgrade() -> None:
    op.drop_table("metric_outbox")
    op.drop_table("metric_snapshots")
