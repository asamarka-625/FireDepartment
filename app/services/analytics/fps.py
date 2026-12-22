"""Аналитика раздела «Привлечение в ФПС» на общем расчётном ядре с Excel."""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.domain.duty import format_date_ru, get_current_duty_date, get_now_msk
from app.domain.fps import aggregate_fps_records
from app.models import FpsEngagement, User
from app.services.analytics.snapshot import (
    period_units,
    resolve_scope_units,
    snap_psos_list,
)
from app.services.fps import format_ext_label, fps_minutes, submitted_fps

MONTH_NAMES_RU = (
    "Янв",
    "Фев",
    "Мар",
    "Апр",
    "Май",
    "Июн",
    "Июл",
    "Авг",
    "Сен",
    "Окт",
    "Ноя",
    "Дек",
)


def build_fps_analytics_payload(
    db: Session,
    user: User,
    date_from: dt.date,
    date_to: dt.date,
    pso_id: int = 0,
    psch_id: int = 0,
) -> dict[str, Any]:
    """Данные для экрана и API «Привлечение в ФПС» (12-месячный график + 2 сводные таблицы)."""
    if date_from > date_to:
        date_from, date_to = date_to, date_from

    scope, scope_uid, selected_pso_id, scope_psos, pso_map, psch_map = resolve_scope_units(
        db, user, pso_id
    )
    cur_date = get_current_duty_date()
    now_msk = get_now_msk()

    scope_pschs = period_units(db, scope, scope_uid, selected_pso_id, psch_map, date_from, date_to)
    selected_psch_id = psch_id
    if scope == "psch" and scope_uid:
        selected_psch_id = scope_uid

    year = date_to.year
    year_start = dt.date(year, 1, 1)
    year_end = dt.date(year, 12, 31)
    q_from = min(year_start, date_from)
    q_to = max(year_end, date_to)

    q = (
        select(FpsEngagement)
        .options(
            joinedload(FpsEngagement.external_unit),
            joinedload(FpsEngagement.vehicle),
        )
        .where(
            FpsEngagement.is_deleted.is_(False),
            submitted_fps(),
            FpsEngagement.duty_date >= q_from,
            FpsEngagement.duty_date <= q_to,
        )
    )
    if selected_psch_id:
        q = q.where(FpsEngagement.unit_id == selected_psch_id)
    if selected_pso_id and scope != "psch":
        q = q.where(FpsEngagement.pso_unit_id == selected_pso_id)

    rows = db.scalars(q).unique().all()

    monthly_counts = [0] * 12
    period_records: list[dict[str, Any]] = []

    for eng in rows:
        if eng.duty_date.year == year:
            monthly_counts[eng.duty_date.month - 1] += 1

        if not (date_from <= eng.duty_date <= date_to):
            continue

        dur_mins = fps_minutes(eng, now_msk)
        pers_mins = dur_mins * (eng.crew_count or 0)
        saved = eng.snapshot or {}
        u = psch_map.get(eng.unit_id)
        pid = eng.pso_unit_id or (u.parent_id if u else 0) or 0
        p = pso_map.get(pid)
        ext_label = format_ext_label(eng)
        ext_dist = str(
            saved.get("district") or (eng.external_unit.district if eng.external_unit else "")
        )
        period_records.append(
            {
                "unit_id": eng.unit_id,
                "pso_id": pid,
                "pso_name": saved.get("pso") or (p.short_name if p else "Без ПСО"),
                "psch_name": saved.get("unit") or (u.short_name if u else f"ПСЧ #{eng.unit_id}"),
                "veh_code": saved.get("vehicle", eng.vehicle.short_label if eng.vehicle else ""),
                "dur_mins": dur_mins,
                "pers_mins": pers_mins,
                "mileage_km": float(eng.mileage_km or 0.0),
                "is_open": eng.ended_at is None,
                "external_unit_id": eng.external_unit_id,
                "external_label": ext_label,
                "external_district": ext_dist,
            }
        )

    pso_sort = {uid: (u.sort_order, uid) for uid, u in pso_map.items()}
    psch_sort = {uid: (u.sort_order, uid) for uid, u in psch_map.items()}
    agg = aggregate_fps_records(period_records, pso_sort, psch_sort)

    units_out = []
    pso_groups_sorted = sorted(
        agg["by_pso_groups"].items(),
        key=lambda pair: (
            -sum(p["cases"] for p in pair[1]),
            -sum(p["veh_mins"] for p in pair[1]),
            pso_sort.get(pair[0], (9999, pair[0])),
        ),
    )
    for pid, parts in pso_groups_sorted:
        parts_sorted = sorted(
            parts,
            key=lambda x: (
                -x["cases"],
                -x["veh_mins"],
                psch_sort.get(x["unit_id"], (9999, x["unit_id"])),
            ),
        )
        units_out.append(
            {
                "pso_id": pid,
                "name": parts_sorted[0]["pso_name"],
                "cases": sum(p["cases"] for p in parts_sorted),
                "machine_hours": round(sum(p["veh_mins"] for p in parts_sorted) / 60.0, 2),
                "person_hours": round(sum(p["pers_mins"] for p in parts_sorted) / 60.0, 2),
                "mileage_km": round(sum(p["mileage_km"] for p in parts_sorted), 1),
                "pschs": [
                    {
                        "unit_id": pg["unit_id"],
                        "name": pg["psch_name"],
                        "cases": pg["cases"],
                        "machine_hours": round(pg["veh_mins"] / 60.0, 2),
                        "person_hours": round(pg["pers_mins"] / 60.0, 2),
                        "mileage_km": round(pg["mileage_km"], 1),
                    }
                    for pg in parts_sorted
                ],
            }
        )

    ext_out = sorted(
        (
            {
                "name": e["external_label"],
                "district": e["district"],
                "cases": e["cases"],
                "machine_hours": round(e["veh_mins"] / 60.0, 2),
                "person_hours": round(e["pers_mins"] / 60.0, 2),
                "mileage_km": round(e["mileage_km"], 1),
            }
            for e in agg["ext_stats"].values()
        ),
        key=lambda x: (-x["cases"], -x["machine_hours"], x["name"]),
    )

    months_out = []
    for m in range(1, 13):
        m_start = dt.date(year, m, 1)
        m_end = (
            dt.date(year + 1, 1, 1) - dt.timedelta(days=1)
            if m == 12
            else dt.date(year, m + 1, 1) - dt.timedelta(days=1)
        )
        in_range = not (m_end < date_from or m_start > date_to)
        months_out.append(
            {
                "month": m,
                "label": MONTH_NAMES_RU[m - 1],
                "cases": monthly_counts[m - 1],
                "in_range": in_range,
                "start_iso": m_start.isoformat(),
                "end_iso": min(m_end, cur_date).isoformat(),
            }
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
            "year": year,
        },
        "kpi": {
            "cases": agg["total_cases"],
            "machine_hours": round(agg["total_veh_mins"] / 60.0, 2),
            "person_hours": round(agg["total_pers_mins"] / 60.0, 2),
            "mileage_km": round(agg["total_mileage_km"], 1),
        },
        "months": months_out,
        "by_units": units_out,
        "by_external": ext_out,
    }
