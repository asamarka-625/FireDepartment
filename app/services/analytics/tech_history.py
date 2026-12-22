"""Аналитика раздела «История по технике» (эпизоды ремонта за период)."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.duty import format_date_ru, get_current_duty_date, repair_days
from app.domain.enums import (
    FIRE_CATEGORIES,
    RedeploymentDirection,
    VehicleStatus,
)
from app.domain.repairs import analyze_vehicle_episodes
from app.domain.vehicles import is_ac_family, normalize_status
from app.models import DailyReport, DailyReportVehicle, PsoDailyMeta, User
from app.services.analytics.snapshot import (
    period_units,
    resolve_scope_units,
    snap_psos_list,
)


def build_tech_history_payload(
    db: Session,
    user: User,
    date_from: dt.date,
    date_to: dt.date,
    pso_id: int = 0,
    psch_id: int = 0,
    vehicle_id: int | None = None,
    include_other: bool = False,
) -> dict[str, Any]:
    """Данные для экрана «История по технике» (таблица и/или карточка конкретной машины)."""
    if date_from > date_to:
        date_from, date_to = date_to, date_from

    scope, scope_uid, selected_pso_id, scope_psos, pso_map, psch_map = resolve_scope_units(
        db, user, pso_id
    )
    cur_date = get_current_duty_date()

    scope_pschs = period_units(
        db,
        scope,
        scope_uid,
        selected_pso_id,
        psch_map,
        date_from,
        date_to,
        pso_map=pso_map,
    )
    selected_psch_id = psch_id
    if scope == "psch" and scope_uid:
        selected_psch_id = scope_uid

    # Для проверки переходящих ремонтов (разрыв <= 4 дней) достаточно 5 дней до начала окна
    lookback_from = date_from - dt.timedelta(days=5)
    lookahead_to = date_to + dt.timedelta(days=1)

    q = (
        select(
            DailyReportVehicle.vehicle_id,
            DailyReportVehicle.short_label,
            DailyReportVehicle.full_type_label,
            DailyReportVehicle.model,
            DailyReportVehicle.plate_number,
            DailyReportVehicle.family_code,
            DailyReportVehicle.category,
            DailyReportVehicle.is_aerial,
            DailyReportVehicle.status,
            DailyReportVehicle.comment_reason,
            DailyReportVehicle.comment_date,
            DailyReport.duty_date,
            DailyReport.unit_id,
            DailyReport.pso_unit_id,
            DailyReport.unit_short_name,
            PsoDailyMeta.pso_short_name,
        )
        .join(DailyReport, DailyReportVehicle.daily_report_id == DailyReport.id)
        .outerjoin(
            PsoDailyMeta,
            (PsoDailyMeta.pso_unit_id == DailyReport.pso_unit_id)
            & (PsoDailyMeta.duty_date == DailyReport.duty_date),
        )
        .order_by(DailyReport.duty_date, DailyReportVehicle.id)
        .where(
            DailyReport.is_submitted.is_(True),
            DailyReport.duty_date >= lookback_from,
            DailyReport.duty_date <= lookahead_to,
            DailyReportVehicle.redeployment_direction != RedeploymentDirection.OUTGOING,
        )
    )
    if not include_other:
        q = q.where(DailyReportVehicle.category.in_(FIRE_CATEGORIES))
    if vehicle_id is not None:
        q = q.where(DailyReportVehicle.vehicle_id == vehicle_id)
    # Выбор части сужает область отряда. Оба условия нужны и для архивных записок,
    # где подчинённость на дату подачи могла отличаться от сегодняшней.
    if selected_psch_id:
        q = q.where(DailyReport.unit_id == selected_psch_id)
    if selected_pso_id:
        q = q.where(DailyReport.pso_unit_id == selected_pso_id)

    by_veh_in: dict[int, dict[dt.date, dict[str, Any]]] = defaultdict(dict)
    by_veh_early: dict[int, dict[dt.date, dict[str, Any]]] = defaultdict(dict)
    by_veh_next: dict[int, dict[str, Any]] = {}
    veh_meta: dict[int, dict[str, Any]] = {}

    for (
        vid,
        short_label,
        full_type_label,
        model,
        plate_number,
        family_code,
        category,
        is_aerial,
        status,
        comment_reason,
        comment_date,
        d_date,
        r_uid,
        r_pso_id,
        unit_name,
        pso_name,
    ) in db.execute(q).yield_per(2000):
        u = psch_map.get(r_uid) or pso_map.get(r_uid)
        eff_pso_key = (
            r_pso_id if r_pso_id is not None else (u.parent_id if (u and u.parent_id) else r_uid)
        )
        p = pso_map.get(int(eff_pso_key))
        rec = {
            "status": status,
            "canon": normalize_status(status),
            "reason": (comment_reason or "").strip(),
            "since_iso": comment_date.isoformat() if comment_date else "",
            "repair_days": (
                repair_days(comment_date, d_date) if status == VehicleStatus.REPAIR else None
            ),
        }
        if date_from <= d_date <= date_to:
            by_veh_in[vid][d_date] = rec
            if category not in FIRE_CATEGORIES:
                t_group = "other"
            elif is_aerial:
                t_group = "aerial"
            elif is_ac_family(family_code, short_label):
                t_group = "ac"
            else:
                t_group = "special"
            veh_meta[vid] = {
                "vehicle_id": vid,
                "label": short_label,
                "full_type_label": full_type_label,
                "model": model,
                "plate": plate_number,
                "unit_id": r_uid,
                "unit_name": unit_name or (u.short_name if u else f"ПСЧ #{r_uid}"),
                "pso_id": r_pso_id or (u.parent_id if (u and u.parent_id) else r_uid),
                "pso_name": pso_name or (p.short_name if p else "Без ПСО"),
                "type_group": t_group,
            }
        elif d_date < date_from:
            by_veh_early[vid][d_date] = rec
        elif d_date == lookahead_to:
            by_veh_next[vid] = rec

    total_days = (date_to - date_from).days + 1
    date_list = [date_from + dt.timedelta(days=i) for i in range(total_days)]

    items = []
    for vid, meta in veh_meta.items():
        analysis = analyze_vehicle_episodes(
            date_list,
            by_veh_in[vid],
            by_veh_early[vid],
            by_veh_next.get(vid),
            cur_date,
        )
        item = {**meta, **analysis}
        if vehicle_id is not None:
            item["days_map"] = {
                d.isoformat(): {
                    "canon": by_veh_in[vid][d]["canon"],
                    "status": by_veh_in[vid][d]["status"],
                    "reason": by_veh_in[vid][d]["reason"],
                }
                for d in date_list
                if d in by_veh_in[vid]
            }
        items.append(item)

    items.sort(
        key=lambda x: (
            -x["repair_days"],
            -x["repair_count"],
            x["pso_name"],
            x["unit_name"],
            x["label"],
        )
    )

    return {
        "meta": {
            "scope": scope,
            "selected_pso_id": selected_pso_id,
            "selected_psch_id": selected_psch_id,
            "scope_psos": snap_psos_list(scope_psos),
            "scope_pschs": scope_pschs,
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "date_from_ru": format_date_ru(date_from),
            "date_to_ru": format_date_ru(date_to),
            "current_duty_date": cur_date.isoformat(),
            "include_other": include_other,
        },
        "items": items,
    }
