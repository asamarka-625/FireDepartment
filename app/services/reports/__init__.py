"""Пакет сервисов подачи, валидации, конфликтов и истории строевых записок ПСЧ."""

from app.services.reports.conflicts import check_psch_form_conflicts
from app.services.reports.history import (
    _build_snapshot_entity,
    _upsert_snapshot_vehicle,
    build_revision_snapshot,
    count_psch_revisions,
    get_psch_revisions,
    record_report_revision,
    write_report_snapshot,
)
from app.services.reports.submission import (
    submit_psch_report,
    submit_pso_fleet_report,
)
from app.services.reports.validation import (
    validate_header_fields,
    validate_vehicle_rows,
)

__all__ = [
    "_build_snapshot_entity",
    "_upsert_snapshot_vehicle",
    "build_revision_snapshot",
    "check_psch_form_conflicts",
    "count_psch_revisions",
    "get_psch_revisions",
    "record_report_revision",
    "submit_psch_report",
    "submit_pso_fleet_report",
    "validate_header_fields",
    "validate_vehicle_rows",
    "write_report_snapshot",
]
