"""Store the calendar time zone for each habit."""

import sqlalchemy as sa
from alembic import op

revision = "0004_habit_time_zone"
down_revision = "0003_habits"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "habits",
        sa.Column("time_zone", sa.Text(), server_default="UTC", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("habits", "time_zone")
