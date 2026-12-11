"""Add definitions and durable backfill cursors for activity metrics."""

import sqlalchemy as sa
from alembic import op

revision = "0006_activity_metrics"
down_revision = "0005_metric_outbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "metric_definitions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("metric_key", sa.Text(), nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.Column("aggregation", sa.Text(), nullable=False),
        sa.Column("field_key", sa.Text()),
        sa.Column("unit", sa.Text()),
        sa.Column("backfill_after_owner", sa.Text()),
        sa.Column(
            "backfill_complete", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="metric_definitions_pk"),
        sa.UniqueConstraint("metric_key", name="metric_definitions_metric_key_unique"),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["activity_templates.id"],
            name="metric_definitions_template_fk",
        ),
        sa.CheckConstraint(
            "(aggregation = 'count' AND field_key IS NULL AND unit IS NULL)"
            " OR (aggregation = 'sum' AND field_key IS NOT NULL)",
            name="metric_definitions_aggregation_fields",
        ),
    )
    op.create_index(
        "metric_definitions_template_idx", "metric_definitions", ["template_id"]
    )
    op.create_index(
        "activity_records_metric_source_idx",
        "activity_records",
        ["template_id", "owner_id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("activity_records_metric_source_idx", table_name="activity_records")
    op.drop_table("metric_definitions")
