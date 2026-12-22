"""Разделение черновиков по сеансам и сохранение реквизитов выезда."""

from alembic import op
import sqlalchemy as sa

revision = "f0387b24ce61"
down_revision = "d7e4a1b9c203"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("daily_reports", sa.Column("unit_full_name", sa.String(200), nullable=False, server_default=""))
    op.execute("UPDATE daily_reports r SET unit_full_name = u.name FROM units u WHERE u.id = r.unit_id")
    op.add_column("report_drafts", sa.Column("session_hash", sa.String(64), nullable=False, server_default=""))
    op.drop_constraint("report_drafts_pkey", "report_drafts", type_="primary")
    op.create_primary_key("report_drafts_pkey", "report_drafts",
                          ["user_id", "unit_id", "duty_date", "session_hash"])
    op.add_column("fps_engagements", sa.Column("snapshot", sa.JSON()))
    op.execute("""
        UPDATE fps_engagements AS e SET snapshot = (
            SELECT json_build_object(
                'unit', COALESCE(NULLIF(r.unit_short_name, ''), u.short_name),
                'pso', COALESCE(NULLIF(m.pso_short_name, ''), p.short_name),
                'vehicle', COALESCE(s.short_label, v.short_label),
                'plate', COALESCE(s.plate_number, v.plate_number),
                'model', COALESCE(s.model, v.model),
                'type_id', COALESCE(s.vehicle_type_id, v.vehicle_type_id),
                'external', COALESCE(x.name, e.external_unit_other),
                'district', COALESCE(x.district, '')
            )
            FROM units u
            JOIN vehicles v ON v.id = e.vehicle_id
            LEFT JOIN units p ON p.id = e.pso_unit_id
            LEFT JOIN external_units x ON x.id = e.external_unit_id
            LEFT JOIN daily_reports r ON r.unit_id = u.id AND r.duty_date = e.duty_date
            LEFT JOIN daily_report_vehicles s ON s.daily_report_id = r.id AND s.vehicle_id = v.id
            LEFT JOIN pso_daily_meta m ON m.pso_unit_id = p.id AND m.duty_date = e.duty_date
            WHERE u.id = e.unit_id
        )
    """)


def downgrade():
    # При совпадении черновиков откат прервётся без потери данных.
    op.drop_constraint("report_drafts_pkey", "report_drafts", type_="primary")
    op.create_primary_key("report_drafts_pkey", "report_drafts", ["user_id", "unit_id", "duty_date"])
    op.drop_column("report_drafts", "session_hash")
    op.drop_column("fps_engagements", "snapshot")
    op.drop_column("daily_reports", "unit_full_name")
