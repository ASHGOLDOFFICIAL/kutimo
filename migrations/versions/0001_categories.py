"""Store category metadata."""

import sqlalchemy as sa
from alembic import op

revision = "0001_categories"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "categories",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("categories")
