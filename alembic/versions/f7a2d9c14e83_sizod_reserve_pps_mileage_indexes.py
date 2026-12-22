"""Резерв СИЗОД по типам, заморозка unit_pps_name, Numeric(8, 1) для пробега ФПС и индексы PostgreSQL."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f7a2d9c14e83"
down_revision: str | Sequence[str] | None = "e8f1c3a94b12"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "vehicles",
        sa.Column(
            "sizod_air_reserve_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "vehicles",
        sa.Column(
            "sizod_oxygen_reserve_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "daily_report_vehicles",
        sa.Column(
            "sizod_air_reserve_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "daily_report_vehicles",
        sa.Column(
            "sizod_oxygen_reserve_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "daily_reports",
        sa.Column(
            "unit_pps_name",
            sa.String(length=300),
            nullable=False,
            server_default="",
        ),
    )

    op.alter_column(
        "fps_engagements",
        "mileage_km",
        existing_type=sa.Float(),
        type_=sa.Numeric(precision=8, scale=1),
        existing_nullable=True,
        postgresql_using="ROUND(mileage_km::numeric, 1)",
    )

    op.create_index("ix_drv_vehicle_id", "daily_report_vehicles", ["vehicle_id"])
    op.create_index(
        "ix_drv_effective_unit_id", "daily_report_vehicles", ["effective_unit_id"]
    )
    op.create_index("ix_vehicles_vp_source", "vehicles", ["vp_source_vehicle_id"])
    op.create_index("ix_vehicles_type_id", "vehicles", ["vehicle_type_id"])
    op.create_index(
        "ix_revisions_unit_date", "daily_report_revisions", ["unit_id", "duty_date"]
    )
    op.create_index(
        "ix_fps_active_date", "fps_engagements", ["is_deleted", "duty_date"]
    )


def downgrade() -> None:
    op.drop_index("ix_fps_active_date", table_name="fps_engagements")
    op.drop_index("ix_revisions_unit_date", table_name="daily_report_revisions")
    op.drop_index("ix_vehicles_type_id", table_name="vehicles")
    op.drop_index("ix_vehicles_vp_source", table_name="vehicles")
    op.drop_index("ix_drv_effective_unit_id", table_name="daily_report_vehicles")
    op.drop_index("ix_drv_vehicle_id", table_name="daily_report_vehicles")

    op.alter_column(
        "fps_engagements",
        "mileage_km",
        existing_type=sa.Numeric(precision=8, scale=1),
        type_=sa.Float(),
        existing_nullable=True,
        postgresql_using="mileage_km::double precision",
    )

    op.drop_column("daily_reports", "unit_pps_name")
    op.drop_column("daily_report_vehicles", "sizod_oxygen_reserve_count")
    op.drop_column("daily_report_vehicles", "sizod_air_reserve_count")
    op.drop_column("vehicles", "sizod_oxygen_reserve_count")
    op.drop_column("vehicles", "sizod_air_reserve_count")
