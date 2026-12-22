"""Ограничения целостности справочников и метаданные типа в снимках техники.

Revision ID: c4a91e507d1b
Revises: 81c32c203ebf
Create Date: 2026-12-02 16:30:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c4a91e507d1b"
down_revision: Union[str, Sequence[str], None] = "81c32c203ebf"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "daily_report_vehicles",
        sa.Column("family_code", sa.String(length=32), server_default="", nullable=False),
    )
    op.add_column(
        "daily_report_vehicles",
        sa.Column(
            "kind", sa.String(length=8), server_default="SPECIAL", nullable=False
        ),
    )
    op.add_column(
        "daily_report_vehicles",
        sa.Column(
            "is_aerial", sa.Boolean(), server_default="false", nullable=False
        ),
    )

    op.execute(
        sa.text(
            """
            UPDATE daily_report_vehicles
            SET
                family_code = COALESCE(
                    (SELECT vt.family_code FROM vehicle_types vt WHERE vt.id = daily_report_vehicles.vehicle_type_id),
                    daily_report_vehicles.short_label
                ),
                kind = COALESCE(
                    (SELECT vt.kind FROM vehicle_types vt WHERE vt.id = daily_report_vehicles.vehicle_type_id),
                    CASE WHEN daily_report_vehicles.category IN ('MAIN', 'SPECIAL') THEN 'SPECIAL' ELSE 'OTHER' END
                ),
                is_aerial = COALESCE(
                    (SELECT vt.is_aerial FROM vehicle_types vt WHERE vt.id = daily_report_vehicles.vehicle_type_id),
                    FALSE
                )
            """
        )
    )

    op.create_index(
        "uq_users_username_lower",
        "users",
        [sa.literal_column("lower(username)")],
        unique=True,
    )
    op.create_index(
        "uq_vehicles_active_dispatch_order",
        "vehicles",
        ["home_unit_id", "vehicle_type_id", "dispatch_order"],
        unique=True,
        sqlite_where=sa.text("dispatch_order IS NOT NULL AND is_active = 1"),
        postgresql_where=sa.text("dispatch_order IS NOT NULL AND is_active IS TRUE"),
    )

    with op.batch_alter_table("units") as batch_op:
        batch_op.create_check_constraint(
            "ck_units_unit_type",
            "unit_type IN ('PSO', 'PSCH')",
        )
        batch_op.create_check_constraint(
            "ck_units_parent_by_type",
            "(unit_type = 'PSO' AND parent_id IS NULL) "
            "OR (unit_type = 'PSCH' AND parent_id IS NOT NULL)",
        )
        batch_op.create_check_constraint(
            "ck_units_no_self_parent",
            "parent_id IS NULL OR id <> parent_id",
        )

    with op.batch_alter_table("users") as batch_op:
        batch_op.create_check_constraint(
            "ck_users_role_valid",
            "role IN ('ADMIN', 'PSO_DISPATCHER', 'PSCH_DISPATCHER', 'VIEWER')",
        )
        batch_op.create_check_constraint(
            "ck_users_role_unit",
            "(role = 'ADMIN' AND unit_id IS NULL) "
            "OR (role IN ('PSO_DISPATCHER', 'PSCH_DISPATCHER') AND unit_id IS NOT NULL) "
            "OR (role = 'VIEWER')",
        )

    with op.batch_alter_table("vehicle_types") as batch_op:
        batch_op.create_check_constraint(
            "ck_vehicle_types_kind_category",
            "(kind = 'SPECIAL' AND category IN ('MAIN','SPECIAL')) "
            "OR (kind = 'OTHER' AND category IN ('AUXILIARY','OTHER') "
            "AND NOT is_aerial AND NOT has_dispatch_order)",
        )

    with op.batch_alter_table("vehicles") as batch_op:
        batch_op.create_check_constraint(
            "ck_vehicles_dispatch_order_pos",
            "dispatch_order IS NULL OR dispatch_order >= 1",
        )

    with op.batch_alter_table("redeployments") as batch_op:
        batch_op.create_check_constraint(
            "ck_redeployments_diff_units",
            "from_unit_id <> to_unit_id",
        )
        batch_op.create_check_constraint(
            "ck_redeployments_valid_dates",
            "end_duty_date IS NULL OR end_duty_date >= start_duty_date",
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("redeployments") as batch_op:
        batch_op.drop_constraint("ck_redeployments_valid_dates", type_="check")
        batch_op.drop_constraint("ck_redeployments_diff_units", type_="check")

    with op.batch_alter_table("vehicles") as batch_op:
        batch_op.drop_constraint("ck_vehicles_dispatch_order_pos", type_="check")

    with op.batch_alter_table("vehicle_types") as batch_op:
        batch_op.drop_constraint("ck_vehicle_types_kind_category", type_="check")

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_constraint("ck_users_role_unit", type_="check")
        batch_op.drop_constraint("ck_users_role_valid", type_="check")

    with op.batch_alter_table("units") as batch_op:
        batch_op.drop_constraint("ck_units_no_self_parent", type_="check")
        batch_op.drop_constraint("ck_units_parent_by_type", type_="check")
        batch_op.drop_constraint("ck_units_unit_type", type_="check")

    op.drop_index(
        "uq_vehicles_active_dispatch_order",
        table_name="vehicles",
        sqlite_where=sa.text("dispatch_order IS NOT NULL AND is_active = 1"),
        postgresql_where=sa.text("dispatch_order IS NOT NULL AND is_active IS TRUE"),
    )
    op.drop_index("uq_users_username_lower", table_name="users")

    op.drop_column("daily_report_vehicles", "is_aerial")
    op.drop_column("daily_report_vehicles", "kind")
    op.drop_column("daily_report_vehicles", "family_code")
