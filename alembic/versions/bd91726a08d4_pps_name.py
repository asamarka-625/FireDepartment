"""Полные названия ПСЧ для формы ППС."""

from alembic import op
import sqlalchemy as sa

revision = "bd91726a08d4"
down_revision = "a6c28b95d471"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("units", sa.Column("pps_name", sa.String(300), nullable=False, server_default=""))
    op.execute("""
        UPDATE units AS u
        SET pps_name = u.code || ' ПСЧ СПБ ГКУ «Пожарно-спасательный отряд ППС Санкт-Петербурга по '
            || regexp_replace(p.code, 'ий$|ый$', 'ому') || ' району Санкт-Петербурга»'
        FROM units AS p
        WHERE u.parent_id = p.id AND u.unit_type = 'PSCH'
          AND u.code ~ '^[0-9]+$' AND p.code ~ '(ий|ый)$'
    """)


def downgrade():
    op.drop_column("units", "pps_name")
