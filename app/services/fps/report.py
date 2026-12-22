"""Построение журнала и сводных данных отчёта «Привлечение в ФПС»."""

from __future__ import annotations

import datetime as dt
from collections import Counter
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.security import author_label, can_edit_psch, get_user_scope
from app.domain.enums import RedeploymentStatus, UnitType
from app.domain.exceptions import ForbiddenError
from app.domain.fps import (
    aggregate_fps_records,
    format_duration_ru,
    format_type_breakdown,
)
from app.domain.fps import (
    fps_minutes as _domain_fps_minutes,
)
from app.models import (
    DailyReport,
    ExternalUnit,
    FpsEngagement,
    Redeployment,
    Unit,
    User,
    Vehicle,
    VehicleType,
)
from app.services.duty import get_current_duty_date, get_now_msk
from app.services.fps.validation import _can_modify_fps_for_date


def fps_minutes(eng: FpsEngagement, now_msk: dt.datetime) -> int:
    """Считает полные минуты выезда в границах дежурных суток и текущего момента."""
    return _domain_fps_minutes(eng.duty_date, eng.started_at, eng.ended_at, now_msk)


def submitted_fps():
    """Условие учёта выезда в сводке: наличие поданной записки той же части и смены."""
    return (
        select(DailyReport.id)
        .where(
            DailyReport.unit_id == FpsEngagement.unit_id,
            DailyReport.duty_date == FpsEngagement.duty_date,
            DailyReport.is_submitted.is_(True),
        )
        .exists()
    )


def _mileage_to_float(val: Decimal | float | None) -> float | None:
    return float(val) if val is not None else None


def format_ext_label(eng: FpsEngagement) -> str:
    """Единое чтение наименования федеральной части (из снимка, справочника или ручного ввода)."""
    if eng.snapshot and eng.snapshot.get("external"):
        return str(eng.snapshot["external"])
    if eng.external_unit is not None:
        return eng.external_unit.name
    return eng.external_unit_other or "Другая"


def _load_editable_fps_vehicles(
    db: Session,
    editable_unit_ids: list[int],
    psch_map: dict[int, Unit],
    cur_date: dt.date,
) -> list[dict[str, Any]]:
    """Возвращает машины, фактически находящиеся в редактируемых ПСЧ на текущие сутки."""
    if not editable_unit_ids:
        return []
    editable_set = set(editable_unit_ids)
    active_reds = db.scalars(
        select(Redeployment)
        .options(joinedload(Redeployment.from_unit))
        .where(
            Redeployment.status == RedeploymentStatus.ACTIVE,
            Redeployment.start_duty_date <= cur_date,
        )
    ).all()
    outgoing_veh_ids = {r.vehicle_id for r in active_reds if r.from_unit_id in editable_set}
    incoming_by_veh = {r.vehicle_id: r for r in active_reds if r.to_unit_id in editable_set}

    own_vehicles = db.scalars(
        select(Vehicle)
        .options(joinedload(Vehicle.vehicle_type))
        .where(
            Vehicle.home_unit_id.in_(editable_unit_ids),
            Vehicle.is_active.is_(True),
        )
    ).all()
    inc_vehicles = (
        db.scalars(
            select(Vehicle)
            .options(joinedload(Vehicle.vehicle_type))
            .where(
                Vehicle.id.in_(list(incoming_by_veh.keys())),
                Vehicle.is_active.is_(True),
            )
        ).all()
        if incoming_by_veh
        else []
    )

    unit_order = {uid: (u.sort_order, uid) for uid, u in psch_map.items()}
    entries: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    for v in own_vehicles:
        if v.id in outgoing_veh_ids:
            continue
        order_suffix = (
            f"-{v.dispatch_order}"
            if (v.vehicle_type and v.vehicle_type.has_dispatch_order and v.dispatch_order)
            else ""
        )
        sort_k = (
            unit_order.get(v.home_unit_id, (9999, v.home_unit_id)),
            v.vehicle_type.sort_order if v.vehicle_type else 999,
            v.dispatch_order or 999,
            v.id,
        )
        entries.append(
            (
                sort_k,
                {
                    "id": v.id,
                    "unit_id": v.home_unit_id,
                    "unit_name": psch_map[v.home_unit_id].short_name
                    if v.home_unit_id in psch_map
                    else "",
                    "label": f"{v.short_label}{order_suffix} · {v.model} ({v.plate_number or 'без номера'})",
                    "crew_count": v.crew_count,
                },
            )
        )

    for v in inc_vehicles:
        red = incoming_by_veh[v.id]
        eff_ord = red.assigned_dispatch_order
        order_suffix = (
            f"-{eff_ord}"
            if (v.vehicle_type and v.vehicle_type.has_dispatch_order and eff_ord)
            else ""
        )
        peer_code = red.from_unit.code if red.from_unit else ""
        sort_k = (
            unit_order.get(red.to_unit_id, (9999, red.to_unit_id)),
            v.vehicle_type.sort_order if v.vehicle_type else 999,
            eff_ord or 999,
            v.id,
        )
        entries.append(
            (
                sort_k,
                {
                    "id": v.id,
                    "unit_id": red.to_unit_id,
                    "unit_name": psch_map[red.to_unit_id].short_name
                    if red.to_unit_id in psch_map
                    else "",
                    "label": f"{v.short_label}{order_suffix} (из ПСЧ-{peer_code}) · {v.model} ({v.plate_number or 'без номера'})",
                    "crew_count": v.crew_count,
                },
            )
        )

    entries.sort(key=lambda pair: pair[0])
    return [item for _, item in entries]


def build_fps_report(
    db: Session,
    user: User,
    date_from: dt.date,
    date_to: dt.date,
    pso_id: int = 0,
    psch_id: int = 0,
    external_ref: str = "",
    type_id: int = 0,
    only_open: bool = False,
    journal: bool = False,
) -> dict[str, Any]:
    """Строит данные журнала ПСЧ и Excel-отчёта «Привлечение в ФПС» на общем расчётном ядре."""
    if date_from > date_to:
        date_from, date_to = date_to, date_from

    scope, scope_uid = get_user_scope(user)
    cur_date = get_current_duty_date()

    all_units = db.scalars(select(Unit).order_by(Unit.sort_order, Unit.id)).all()
    all_psos = [u for u in all_units if u.unit_type == UnitType.PSO]
    all_pschs = [u for u in all_units if u.unit_type == UnitType.PSCH]
    active_psos = [u for u in all_psos if u.is_active]
    active_pschs = [u for u in all_pschs if u.is_active]

    if scope == "garrison":
        scope_psos = active_psos
        scope_pschs = active_pschs
    elif scope == "pso":
        scope_psos = [u for u in active_psos if u.id == scope_uid]
        scope_pschs = [u for u in active_pschs if u.parent_id == scope_uid]
    elif scope == "psch":
        my_psch = [u for u in active_pschs if u.id == scope_uid]
        my_pso_ids = {u.parent_id for u in my_psch if u.parent_id}
        scope_psos = [u for u in active_psos if u.id in my_pso_ids]
        scope_pschs = my_psch
    else:
        raise ForbiddenError("Нет доступа к отчёту ФПС")

    pso_map = {u.id: u for u in all_psos}
    psch_map = {u.id: u for u in all_pschs}

    editable_units = [u for u in scope_pschs if can_edit_psch(user, u)]
    editable_vehicles = _load_editable_fps_vehicles(
        db, [u.id for u in editable_units], psch_map, cur_date
    )

    vehicle_types = db.scalars(
        select(VehicleType).order_by(VehicleType.sort_order, VehicleType.id)
    ).all()
    external_units_all = db.scalars(
        select(ExternalUnit).order_by(ExternalUnit.sort_order, ExternalUnit.id)
    ).all()
    external_units_active = [e for e in external_units_all if e.is_active]

    q = (
        select(FpsEngagement)
        .options(
            joinedload(FpsEngagement.unit),
            joinedload(FpsEngagement.pso_unit),
            joinedload(FpsEngagement.vehicle).joinedload(Vehicle.vehicle_type),
            joinedload(FpsEngagement.external_unit),
            joinedload(FpsEngagement.creator),
            joinedload(FpsEngagement.updater),
        )
        .where(
            FpsEngagement.is_deleted.is_(False),
            FpsEngagement.duty_date >= date_from,
            FpsEngagement.duty_date <= date_to,
        )
        .order_by(
            FpsEngagement.duty_date.desc(),
            FpsEngagement.started_at.desc(),
            FpsEngagement.id.desc(),
        )
    )
    if not journal:
        q = q.where(submitted_fps())
    if scope == "pso":
        q = q.where(FpsEngagement.pso_unit_id == scope_uid)
    elif scope == "psch":
        q = q.where(FpsEngagement.unit_id == scope_uid)

    now_msk = get_now_msk()
    raw_rows = db.scalars(q).unique().all()

    records: list[dict[str, Any]] = []
    for eng in raw_rows:
        eff_pso_id = eng.pso_unit_id or (eng.unit.parent_id if eng.unit else None)
        saved = eng.snapshot or {}
        if scope == "garrison" and pso_id and eff_pso_id != pso_id:
            continue
        if psch_id and eng.unit_id != psch_id:
            continue
        if type_id and (saved.get("type_id") or eng.vehicle.vehicle_type_id) != type_id:
            continue
        if external_ref == "other" and eng.external_unit_id is not None:
            continue
        if external_ref.isdigit() and eng.external_unit_id != int(external_ref):
            continue

        is_open = eng.ended_at is None
        if only_open and not is_open:
            continue

        needs_return_time = is_open and eng.duty_date < cur_date
        dur_mins = fps_minutes(eng, now_msk)
        pers_mins = dur_mins * eng.crew_count
        ext_label = format_ext_label(eng)
        ext_district = str(
            saved.get("district") or (eng.external_unit.district if eng.external_unit else "")
        )
        pso_name = saved.get("pso") or (
            eng.pso_unit.short_name
            if eng.pso_unit
            else (pso_map[eff_pso_id].short_name if eff_pso_id in pso_map else "Без ПСО")
        )
        psch_name = saved.get("unit") or (
            eng.unit.short_name if eng.unit else f"ПСЧ #{eng.unit_id}"
        )
        veh_code = saved.get("vehicle", eng.vehicle.short_label)
        veh_model = saved.get("model", eng.vehicle.model)
        veh_plate = saved.get("plate", eng.vehicle.plate_number)

        records.append(
            {
                "id": eng.id,
                "duty_date": eng.duty_date,
                "duty_date_iso": eng.duty_date.isoformat(),
                "unit_id": eng.unit_id,
                "pso_id": eff_pso_id or 0,
                "pso_name": pso_name,
                "psch_name": psch_name,
                "vehicle_id": eng.vehicle_id,
                "veh_code": veh_code,
                "veh_model": veh_model,
                "veh_plate": veh_plate,
                "crew_count": eng.crew_count,
                "mileage_km": _mileage_to_float(eng.mileage_km),
                "external_unit_id": eng.external_unit_id,
                "external_unit_other": eng.external_unit_other,
                "external_label": ext_label,
                "external_district": ext_district,
                "started_at": eng.started_at,
                "ended_at": eng.ended_at,
                "start_hhmm": eng.started_at.strftime("%H:%M"),
                "end_hhmm": eng.ended_at.strftime("%H:%M") if eng.ended_at else "",
                "is_open": is_open,
                "needs_return_time": needs_return_time,
                "dur_mins": dur_mins,
                "pers_mins": pers_mins,
                "duration_str": format_duration_ru(dur_mins) if not is_open else "На выезде",
                "vehicle_hours": dur_mins / 60.0,
                "person_hours": pers_mins / 60.0,
                "note": eng.note,
                "creator_name": author_label(eng.creator),
                "updater_name": author_label(eng.updater) if eng.updater else "",
                "can_edit_row": bool(
                    eng.unit
                    and can_edit_psch(user, eng.unit)
                    and _can_modify_fps_for_date(
                        user, eng.duty_date, cur_date, allow_close_open=is_open
                    )
                ),
            }
        )

    pso_sort = {u.id: (u.sort_order, u.id) for u in all_psos}
    psch_sort = {u.id: (u.sort_order, u.id) for u in all_pschs}
    agg = aggregate_fps_records(records, pso_sort, psch_sort)

    by_units: list[dict[str, Any]] = []
    for pid in sorted(agg["by_pso_groups"].keys(), key=lambda x: pso_sort.get(x, (9999, x))):
        parts = sorted(
            agg["by_pso_groups"][pid],
            key=lambda item: psch_sort.get(item["unit_id"], (9999, item["unit_id"])),
        )
        pso_types: Counter[str] = Counter()
        for p_item in parts:
            pso_types.update(p_item["types"])
        by_units.append(
            {
                "level": "pso",
                "name": parts[0]["pso_name"],
                "cases": sum(p["cases"] for p in parts),
                "open_cases": sum(p["open_cases"] for p in parts),
                "vehicle_hours": round(sum(p["veh_mins"] for p in parts) / 60.0, 2),
                "person_hours": round(sum(p["pers_mins"] for p in parts) / 60.0, 2),
                "mileage_km": round(sum(p["mileage_km"] for p in parts), 1),
                "by_type_text": format_type_breakdown(pso_types),
            }
        )
        for p_item in parts:
            by_units.append(
                {
                    "level": "part",
                    "name": p_item["psch_name"],
                    "cases": p_item["cases"],
                    "open_cases": p_item["open_cases"],
                    "vehicle_hours": p_item["veh_mins"] / 60.0,
                    "person_hours": p_item["pers_mins"] / 60.0,
                    "mileage_km": round(p_item["mileage_km"], 1),
                    "by_type_text": format_type_breakdown(p_item["types"]),
                }
            )

    all_types_total: Counter[str] = Counter()
    for b in agg["unit_stats"].values():
        all_types_total.update(b["types"])
    by_units.append(
        {
            "level": "total",
            "name": "Всего по выборке"
            if (pso_id or psch_id or scope != "garrison")
            else "Всего по гарнизону",
            "cases": agg["total_cases"],
            "open_cases": agg["total_open"],
            "vehicle_hours": round(agg["total_veh_mins"] / 60.0, 2),
            "person_hours": round(agg["total_pers_mins"] / 60.0, 2),
            "mileage_km": round(agg["total_mileage_km"], 1),
            "by_type_text": format_type_breakdown(all_types_total),
        }
    )

    by_external = [
        {
            "external_label": item["external_label"],
            "cases": item["cases"],
            "open_cases": item["open_cases"],
            "vehicle_hours": item["veh_mins"] / 60.0,
            "person_hours": item["pers_mins"] / 60.0,
            "mileage_km": round(item["mileage_km"], 1),
            "by_type_text": format_type_breakdown(item["types"]),
        }
        for item in sorted(
            agg["ext_stats"].values(),
            key=lambda x: (-x["veh_mins"], -x["cases"], x["external_label"]),
        )
    ]

    return {
        "date_from": date_from,
        "date_to": date_to,
        "current_duty_date": cur_date,
        "filters": {
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "pso": pso_id,
            "psch": psch_id,
            "external_id": external_ref,
            "type_id": type_id,
            "only_open": int(only_open),
        },
        "kpis": {
            "cases": agg["total_cases"],
            "open_cases": agg["total_open"],
            "overdue_open_cases": agg["total_overdue_open"],
            "vehicle_hours": round(agg["total_veh_mins"] / 60.0, 2),
            "person_hours": round(agg["total_pers_mins"] / 60.0, 2),
            "mileage_km": round(agg["total_mileage_km"], 1),
        },
        "scope": scope,
        "scope_psos": scope_psos,
        "scope_pschs": scope_pschs,
        "vehicle_types": vehicle_types,
        "external_units": external_units_active,
        "external_units_all": external_units_all,
        "editable_units": editable_units,
        "editable_vehicles": editable_vehicles,
        "records": records,
        "by_units": by_units,
        "by_external": by_external,
        "formed": get_now_msk(),
    }
