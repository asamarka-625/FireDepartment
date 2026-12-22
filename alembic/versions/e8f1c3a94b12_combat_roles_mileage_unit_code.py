"""Исторический код ПСЧ, поля БР для Word, пробег ФПС, многострочный ответственный и удаление лишнего архива ремонтов."""

from alembic import op
import sqlalchemy as sa

revision = "e8f1c3a94b12"
down_revision = "bd91726a08d4"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "daily_reports",
        sa.Column("unit_code", sa.String(64), nullable=False, server_default=""),
    )
    op.execute(
        "UPDATE daily_reports r SET unit_code = u.code FROM units u WHERE u.id = r.unit_id"
    )
    op.add_column(
        "daily_reports",
        sa.Column("use_combat_roles", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "daily_reports",
        sa.Column("combat_ko_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "daily_reports",
        sa.Column("combat_drivers_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "daily_reports",
        sa.Column("combat_firefighters_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.alter_column(
        "daily_reports",
        "responsible_officer",
        existing_type=sa.String(200),
        type_=sa.Text(),
        existing_nullable=True,
    )
    op.alter_column(
        "pso_daily_meta",
        "responsible_officer",
        existing_type=sa.String(200),
        type_=sa.Text(),
        existing_nullable=False,
    )
    op.add_column(
        "fps_engagements",
        sa.Column("mileage_km", sa.Float(), nullable=True),
    )
    op.drop_table("repair_duty_snapshots")


def downgrade():
    op.create_table(
        "repair_duty_snapshots",
        sa.Column("duty_date", sa.Date(), primary_key=True),
        sa.Column("is_incomplete", sa.Boolean(), server_default="false"),
        sa.Column("data", sa.JSON(), nullable=True),
    )
    op.drop_column("fps_engagements", "mileage_km")
    op.alter_column(
        "pso_daily_meta",
        "responsible_officer",
        existing_type=sa.Text(),
        type_=sa.String(200),
        existing_nullable=False,
    )
    op.alter_column(
        "daily_reports",
        "responsible_officer",
        existing_type=sa.Text(),
        type_=sa.String(200),
        existing_nullable=True,
    )
    op.drop_column("daily_reports", "combat_firefighters_count")
    op.drop_column("daily_reports", "combat_drivers_count")
    op.drop_column("daily_reports", "combat_ko_count")
    op.drop_column("daily_reports", "use_combat_roles")
    op.drop_column("daily_reports", "unit_code")
