"""Store versioned habit templates and user habits."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003_habits"
down_revision = "0002_activities"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "habit_templates",
        sa.Column("id", sa.Uuid(), primary_key=True),
    )
    op.create_table(
        "habit_template_versions",
        sa.Column(
            "template_id",
            sa.Uuid(),
            sa.ForeignKey("habit_templates.id"),
            primary_key=True,
        ),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "category_id", sa.Uuid(), sa.ForeignKey("categories.id"), nullable=False
        ),
        sa.Column(
            "activity_template_id",
            sa.Uuid(),
            sa.ForeignKey("activity_templates.id"),
            nullable=False,
        ),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("rule", JSONB(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_habit_template_version_positive"),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_habit_template_version_status",
        ),
    )
    op.create_index(
        "uq_habit_template_active_status",
        "habit_template_versions",
        ["template_id", "status"],
        unique=True,
        postgresql_where=sa.text("status IN ('draft', 'published')"),
    )

    op.create_table(
        "habits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.Column("template_version", sa.Integer(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("goal_parameters", JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("deactivated_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["template_id", "template_version"],
            ["habit_template_versions.template_id", "habit_template_versions.version"],
            name="fk_habit_template_version",
        ),
    )
    op.create_index("ix_habits_owner_id", "habits", ["owner_id", "id"])


def downgrade() -> None:
    op.drop_table("habits")
    op.drop_table("habit_template_versions")
    op.drop_table("habit_templates")
