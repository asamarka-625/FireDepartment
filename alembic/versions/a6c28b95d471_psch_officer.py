"""Ответственный по отряду в записке отдельной ПСЧ."""

from alembic import op
import sqlalchemy as sa

revision = "a6c28b95d471"
down_revision = "f0387b24ce61"
branch_labels = None
depends_on = None


def upgrade():
    # Для прежних записок сохраняется прежний источник данных — ПСО.
    op.add_column("daily_reports", sa.Column("responsible_officer", sa.String(200), nullable=True))


def downgrade():
    op.drop_column("daily_reports", "responsible_officer")
