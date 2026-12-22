"""Примерная дата окончания ремонта техники (repair_expected_end_date)."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a9c4e2b81f50"
down_revision: str | Sequence[str] | None = "f7a2d9c14e83"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "vehicles",
        sa.Column("repair_expected_end_date", sa.Date(), nullable=True),
    )
    op.add_column(
        "daily_report_vehicles",
        sa.Column("repair_expected_end_date", sa.Date(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("daily_report_vehicles", "repair_expected_end_date")
    op.drop_column("vehicles", "repair_expected_end_date")
