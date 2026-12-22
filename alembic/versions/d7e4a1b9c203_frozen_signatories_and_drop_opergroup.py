"""Заморозка подписантов в отчётах и удаление рудиментарной заметки опергруппы.

Revision ID: d7e4a1b9c203
Revises: c4a91e507d1b
Create Date: 2026-12-06 15:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d7e4a1b9c203"
down_revision: Union[str, Sequence[str], None] = "c4a91e507d1b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Обновление схемы БД."""
    op.add_column(
        "daily_reports",
        sa.Column("unit_short_name", sa.String(length=200), server_default="", nullable=False),
    )
    op.add_column(
        "daily_reports",
        sa.Column("approver_title", sa.String(length=200), server_default="", nullable=False),
    )
    op.add_column(
        "daily_reports",
        sa.Column("approver_fio", sa.String(length=120), server_default="", nullable=False),
    )
    op.add_column(
        "daily_reports",
        sa.Column("chief_title", sa.String(length=200), server_default="", nullable=False),
    )
    op.add_column(
        "daily_reports",
        sa.Column("chief_fio", sa.String(length=120), server_default="", nullable=False),
    )

    op.execute(
        sa.text(
            """
            UPDATE daily_reports
            SET
                unit_short_name = COALESCE(
                    (SELECT u.short_name FROM units u WHERE u.id = daily_reports.unit_id),
                    ''
                ),
                approver_title = COALESCE(
                    (SELECT u.approver_title FROM units u WHERE u.id = daily_reports.unit_id),
                    ''
                ),
                approver_fio = COALESCE(
                    (SELECT u.approver_fio FROM units u WHERE u.id = daily_reports.unit_id),
                    ''
                ),
                chief_title = COALESCE(
                    (SELECT u.chief_title FROM units u WHERE u.id = daily_reports.unit_id),
                    ''
                ),
                chief_fio = COALESCE(
                    (SELECT u.chief_fio FROM units u WHERE u.id = daily_reports.unit_id),
                    ''
                )
            """
        )
    )

    op.add_column(
        "pso_daily_meta",
        sa.Column("pso_short_name", sa.String(length=200), server_default="", nullable=False),
    )
    op.add_column(
        "pso_daily_meta",
        sa.Column("pso_approver_title", sa.String(length=200), server_default="", nullable=False),
    )
    op.add_column(
        "pso_daily_meta",
        sa.Column("pso_approver_fio", sa.String(length=120), server_default="", nullable=False),
    )

    op.execute(
        sa.text(
            """
            UPDATE pso_daily_meta
            SET
                pso_short_name = COALESCE(
                    (SELECT u.short_name FROM units u WHERE u.id = pso_daily_meta.pso_unit_id),
                    ''
                ),
                pso_approver_title = COALESCE(
                    (SELECT u.approver_title FROM units u WHERE u.id = pso_daily_meta.pso_unit_id),
                    ''
                ),
                pso_approver_fio = COALESCE(
                    (SELECT u.approver_fio FROM units u WHERE u.id = pso_daily_meta.pso_unit_id),
                    ''
                )
            """
        )
    )

    with op.batch_alter_table("pso_daily_meta") as batch_op:
        batch_op.drop_column("opergroup_notes")


def downgrade() -> None:
    """Откат схемы БД."""
    with op.batch_alter_table("pso_daily_meta") as batch_op:
        batch_op.add_column(
            sa.Column("opergroup_notes", sa.Text(), server_default="", nullable=False)
        )

    op.drop_column("pso_daily_meta", "pso_approver_fio")
    op.drop_column("pso_daily_meta", "pso_approver_title")
    op.drop_column("pso_daily_meta", "pso_short_name")

    op.drop_column("daily_reports", "chief_fio")
    op.drop_column("daily_reports", "chief_title")
    op.drop_column("daily_reports", "approver_fio")
    op.drop_column("daily_reports", "approver_title")
    op.drop_column("daily_reports", "unit_short_name")
