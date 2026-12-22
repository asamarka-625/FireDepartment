"""Пакет аналитических сервисов для 5 экранов отчётов."""

from app.services.analytics.aerial import build_aerial_payload
from app.services.analytics.dashboard import build_dashboard_v2_payload
from app.services.analytics.fps import build_fps_analytics_payload
from app.services.analytics.repairs import (
    build_repairs_excel_report,
    build_repairs_v2_payload,
)
from app.services.analytics.snapshot import (
    load_submitted_snapshot,
    resolve_scope_units,
    snap_psos_list,
)
from app.services.analytics.tech_history import build_tech_history_payload

__all__ = [
    "build_aerial_payload",
    "build_dashboard_v2_payload",
    "build_fps_analytics_payload",
    "build_repairs_excel_report",
    "build_repairs_v2_payload",
    "build_tech_history_payload",
    "load_submitted_snapshot",
    "resolve_scope_units",
    "snap_psos_list",
]
