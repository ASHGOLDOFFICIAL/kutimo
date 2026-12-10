"""Store versioned activity templates and user records."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002_activities"
down_revision = "0001_categories"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "activity_templates",
        sa.Column("id", sa.Uuid(), primary_key=True),
    )
    op.create_table(
        "activity_template_versions",
        sa.Column(
            "template_id",
            sa.Uuid(),
            sa.ForeignKey("activity_templates.id"),
            primary_key=True,
        ),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "category_id", sa.Uuid(), sa.ForeignKey("categories.id"), nullable=False
        ),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("fields", JSONB(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_activity_template_version_positive"),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_activity_template_version_status",
        ),
    )
    op.create_index(
        "uq_activity_template_active_status",
        "activity_template_versions",
        ["template_id", "status"],
        unique=True,
        postgresql_where=sa.text("status IN ('draft', 'published')"),
    )
    op.create_table(
        "activity_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.Column("template_version", sa.Integer(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("values", JSONB(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["template_id", "template_version"],
            [
                "activity_template_versions.template_id",
                "activity_template_versions.version",
            ],
            name="fk_activity_record_template_version",
        ),
    )
    op.create_index(
        "ix_activity_records_owner_occurred_at",
        "activity_records",
        ["owner_id", "occurred_at"],
    )


def downgrade() -> None:
    op.drop_table("activity_records")
    op.drop_table("activity_template_versions")
    op.drop_table("activity_templates")
