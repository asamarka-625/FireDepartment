"""Единая выборка среза поданных записок и области видимости подразделений."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.security import get_user_scope
from app.domain.duty import format_date_ru, get_current_duty_date, repair_days
from app.domain.enums import (
    FIRE_CATEGORIES,
    RedeploymentDirection,
    UnitType,
    VehicleStatus,
)
from app.domain.exceptions import ForbiddenError
from app.domain.personnel import effective_staff_present
from app.domain.vehicles import is_ac_family, normalize_status
from app.models import (
    DailyReport,
    PsoDailyMeta,
    Unit,
    User,
)


def snap_psos_list(scope_psos: list[Unit]) -> list[dict[str, Any]]:
    return [{"id": p.id, "name": p.short_name or p.name, "code": p.code} for p in scope_psos]


def resolve_scope_units(
    db: Session,
    user: User,
    pso_id: int = 0,
) -> tuple[str, int | None, int, list[Unit], dict[int, Unit], dict[int, Unit]]:
    """Возвращает область видимости пользователя, доступные ПСО и справочники подразделений."""
    scope, scope_uid = get_user_scope(user)
    all_units = db.scalars(select(Unit).order_by(Unit.sort_order, Unit.id)).all()
    pso_map = {u.id: u for u in all_units if u.unit_type == UnitType.PSO}
    psch_map = {u.id: u for u in all_units if u.unit_type == UnitType.PSCH}

    if scope == "garrison":
        scope_psos = [u for u in pso_map.values() if u.is_active]
        selected_pso_id = pso_id if pso_id in pso_map else 0
    elif scope == "pso" and scope_uid:
        selected_pso_id = scope_uid
        scope_psos = [pso_map[scope_uid]] if scope_uid in pso_map else []
    elif scope == "psch" and scope_uid:
        u = psch_map.get(scope_uid)
        selected_pso_id = u.parent_id if (u and u.parent_id) else 0
        scope_psos = [pso_map[selected_pso_id]] if selected_pso_id in pso_map else []
    else:
        raise ForbiddenError("Нет доступа к отчётам")

    return scope, scope_uid, selected_pso_id, scope_psos, pso_map, psch_map


def period_units(
    db: Session,
    scope: str,
    scope_uid: int | None,
    selected_pso_id: int,
    psch_map: dict[int, Unit],
    date_from: dt.date,
    date_to: dt.date,
    pso_map: dict[int, Unit] | None = None,
) -> list[dict[str, Any]]:
    """Список частей (и ПСО с собственной техникой) для фильтра за период."""
    units: dict[int, dict[str, Any]] = {}
    all_map = {**psch_map, **(pso_map or {})}
    if date_to >= get_current_duty_date():
        for u in psch_map.values():
            if not u.is_active or not u.participates_in_report:
                continue
            if scope == "psch" and u.id != scope_uid:
                continue
            if selected_pso_id and u.parent_id != selected_pso_id:
                continue
            units[u.id] = {
                "id": u.id,
                "name": u.short_name or u.name,
                "pso_id": u.parent_id or 0,
            }
    q = (
        select(
            DailyReport.unit_id,
            DailyReport.pso_unit_id,
            DailyReport.unit_short_name,
        )
        .where(
            DailyReport.duty_date.between(date_from, date_to),
            DailyReport.is_submitted.is_(True),
        )
        .order_by(DailyReport.duty_date.desc())
    )
    if scope == "psch":
        q = q.where(DailyReport.unit_id == scope_uid)
    elif selected_pso_id:
        q = q.where(DailyReport.pso_unit_id == selected_pso_id)
    for uid, pid, name in db.execute(q):
        if uid not in units and uid in all_map:
            units[uid] = {
                "id": uid,
                "name": name or all_map[uid].short_name,
                "pso_id": pid or (all_map[uid].parent_id or uid),
            }
    return sorted(units.values(), key=lambda item: (all_map[item["id"]].sort_order, item["id"]))


def _build_snapshot_vehicle_dict(
    drv: Any,
    *,
    unit_id: int,
    unit_name: str,
    unit_order: int,
    pso_id: int,
    pso_name: str,
    pso_code: str,
    pso_order: int,
    selected_date: dt.date,
) -> dict[str, Any]:
    """Единая сборка словаря машины для среза аналитики (ПСЧ, ПСО и OUTGOING)."""
    since = drv.comment_date
    expected_end = drv.repair_expected_end_date
    return {
        "vehicle_id": drv.vehicle_id,
        "unit_id": unit_id,
        "effective_unit_id": unit_id,
        "unit_name": unit_name,
        "pso_id": pso_id,
        "pso_name": pso_name,
        "pso_code": pso_code,
        "pso_order": pso_order,
        "unit_order": unit_order,
        "type_id": drv.vehicle_type_id,
        "type_code": drv.short_label,
        "type_name": drv.full_type_label,
        "family_code": drv.family_code,
        "category": drv.category,
        "is_ac": is_ac_family(drv.family_code, drv.short_label),
        "is_aerial": bool(drv.is_aerial),
        "type_order": drv.type_sort_order,
        "short_label": drv.short_label,
        "full_type_label": drv.full_type_label,
        "model": drv.model,
        "plate": drv.plate_number,
        "status": drv.status,
        "canon": normalize_status(drv.status),
        "reason": (drv.comment_reason or "").strip(),
        "since_iso": since.isoformat() if since else "",
        "since_ru": format_date_ru(since) if since else "",
        "expected_end_iso": expected_end.isoformat() if expected_end else "",
        "expected_end_ru": format_date_ru(expected_end) if expected_end else "",
        "repair_days": (
            repair_days(since, selected_date) if drv.status == VehicleStatus.REPAIR else None
        ),
    }


def load_submitted_snapshot(
    db: Session,
    user: User,
    selected_date: dt.date,
    pso_id: int = 0,
    *,
    include_non_fire: bool = False,
) -> dict[str, Any]:
    """Единый источник истины на дату: строго поданные записки (is_submitted=True) и их снимки."""
    scope, scope_uid, selected_pso_id, scope_psos, pso_map, psch_map = resolve_scope_units(
        db, user, pso_id
    )
    cur_date = get_current_duty_date()

    reports = (
        db.scalars(
            select(DailyReport)
            .options(joinedload(DailyReport.vehicles))
            .where(DailyReport.duty_date == selected_date)
        )
        .unique()
        .all()
    )
    roster = {r.unit_id: r for r in reports}
    # Счётчик сдачи отражает факт подачи за сутки. После передачи машины
    # needs_resubmit требует сверки, но сама подача остаётся в сводке.
    report_by_unit = {r.unit_id: r for r in reports if r.is_submitted}
    pso_names: dict[int, str] = {
        row[0]: row[1]
        for row in db.execute(
            select(PsoDailyMeta.pso_unit_id, PsoDailyMeta.pso_short_name).where(
                PsoDailyMeta.duty_date == selected_date
            )
        ).all()
    }

    if selected_date < cur_date:
        pso_ids = {r.pso_unit_id for r in reports}
        if scope == "garrison":
            scope_psos = [p for p in pso_map.values() if p.id in pso_ids or p.id == selected_pso_id]
        elif scope == "psch" and scope_uid in roster:
            selected_pso_id = roster[scope_uid].pso_unit_id or selected_pso_id
            scope_psos = [pso_map[selected_pso_id]] if selected_pso_id in pso_map else []

    target_psch_ids: list[int] = []

    def _matches_scope(u: Unit, rep: DailyReport | None) -> bool:
        eff_pso = (rep.pso_unit_id if (rep and rep.pso_unit_id) else u.parent_id) or 0
        if scope == "psch":
            return u.id == scope_uid
        if selected_pso_id:
            return eff_pso == selected_pso_id
        return True

    for u in psch_map.values():
        rep = report_by_unit.get(u.id)
        if not _matches_scope(u, roster.get(u.id)):
            continue
        expected = (
            u.id in roster
            if selected_date < cur_date
            else (u.is_active and u.participates_in_report)
        )
        if rep is not None or expected:
            target_psch_ids.append(u.id)

    submitted_psch_ids: list[int] = []
    submitted_units_meta: list[dict[str, Any]] = []
    missing_psch_names: list[str] = []
    vehicles: list[dict[str, Any]] = []
    seen_veh_ids: set[int] = set()

    staff_on_duty = 0
    staff_listed = 0
    staff_in_br = 0
    staff_gdzs = 0

    for uid in target_psch_ids:
        u = psch_map[uid]
        rep = report_by_unit.get(uid)
        if rep is None:
            saved = roster.get(uid)
            missing_psch_names.append((saved and saved.unit_short_name) or u.short_name or u.name)
            continue

        submitted_psch_ids.append(uid)
        eff_pso_id = rep.pso_unit_id or u.parent_id or 0
        pso_u = pso_map.get(eff_pso_id)
        pso_name = pso_names.get(eff_pso_id) or (pso_u.short_name if pso_u else "Без ПСО")
        unit_name = rep.unit_short_name or u.short_name or u.name
        submitted_units_meta.append(
            {
                "id": uid,
                "name": unit_name,
                "pso_id": eff_pso_id,
                "pso": pso_name,
                "pso_order": pso_u.sort_order if pso_u else 999,
                "unit_order": u.sort_order,
                "order": [pso_u.sort_order if pso_u else 999, u.sort_order, uid],
            }
        )

        staff_on_duty += effective_staff_present(rep)
        staff_listed += rep.staff_listed

        for drv in rep.vehicles:
            if drv.redeployment_direction == RedeploymentDirection.OUTGOING:
                continue
            if not include_non_fire and drv.category not in FIRE_CATEGORIES:
                continue
            if drv.vehicle_id in seen_veh_ids:
                continue
            seen_veh_ids.add(drv.vehicle_id)

            if drv.status == VehicleStatus.INCLUDED and drv.category in FIRE_CATEGORIES:
                staff_in_br += drv.crew_count
                staff_gdzs += drv.gdzs_count

            vehicles.append(
                _build_snapshot_vehicle_dict(
                    drv,
                    unit_id=uid,
                    unit_name=unit_name,
                    unit_order=u.sort_order,
                    pso_id=eff_pso_id,
                    pso_name=pso_name,
                    pso_code=pso_name
                    if selected_date < cur_date
                    else (pso_u.code if pso_u else "—"),
                    pso_order=pso_u.sort_order if pso_u else 999,
                    selected_date=selected_date,
                )
            )

    # Собственная техника ПСО (поданная через экран ПСО)
    if scope != "psch":
        target_pso_ids = [selected_pso_id] if selected_pso_id else [p.id for p in scope_psos]
        for pid in target_pso_ids:
            pso_u = pso_map.get(pid)
            rep = report_by_unit.get(pid)
            if pso_u is None or rep is None:
                continue
            pso_name = pso_names.get(pid) or rep.unit_short_name or pso_u.short_name
            submitted_units_meta.append(
                {
                    "id": pid,
                    "name": pso_name,
                    "pso_id": pid,
                    "pso": pso_name,
                    "pso_order": pso_u.sort_order,
                    "unit_order": -1,
                    "order": [pso_u.sort_order, -1, pid],
                }
            )
            for drv in rep.vehicles:
                if drv.redeployment_direction == RedeploymentDirection.OUTGOING:
                    continue
                if not include_non_fire and drv.category not in FIRE_CATEGORIES:
                    continue
                if drv.vehicle_id in seen_veh_ids:
                    continue
                seen_veh_ids.add(drv.vehicle_id)
                vehicles.append(
                    _build_snapshot_vehicle_dict(
                        drv,
                        unit_id=pid,
                        unit_name=pso_name,
                        unit_order=-1,
                        pso_id=pid,
                        pso_name=pso_name,
                        pso_code=pso_name if selected_date < cur_date else pso_u.code,
                        pso_order=pso_u.sort_order,
                        selected_date=selected_date,
                    )
                )

    # Второй проход: переданные машины (OUTGOING), когда принимающая часть ещё не подала записку.
    # Привязываем к effective_unit_id (принимающей части), чтобы уехавшая АЛ не закрывала отдавшую ПСЧ.
    for uid in submitted_psch_ids:
        rep = report_by_unit[uid]
        for drv in rep.vehicles:
            if drv.redeployment_direction != RedeploymentDirection.OUTGOING:
                continue
            if (
                not include_non_fire and drv.category not in FIRE_CATEGORIES
            ) or drv.vehicle_id in seen_veh_ids:
                continue
            seen_veh_ids.add(drv.vehicle_id)

            eff_uid = drv.effective_unit_id or uid
            eff_u = psch_map.get(eff_uid)
            eff_rep = roster.get(eff_uid)
            eff_pso_id = (
                (eff_rep.pso_unit_id if eff_rep and eff_rep.pso_unit_id else None)
                or (eff_u.parent_id if eff_u else None)
                or rep.pso_unit_id
                or 0
            )
            eff_pso_u = pso_map.get(eff_pso_id)
            eff_pso_name = pso_names.get(eff_pso_id) or (
                eff_pso_u.short_name if eff_pso_u else "Без ПСО"
            )
            eff_unit_name = (
                (eff_rep.unit_short_name if eff_rep and eff_rep.unit_short_name else None)
                or (eff_u.short_name if eff_u else None)
                or (eff_u.name if eff_u else f"ПСЧ #{eff_uid}")
            )

            vehicles.append(
                _build_snapshot_vehicle_dict(
                    drv,
                    unit_id=eff_uid,
                    unit_name=eff_unit_name,
                    unit_order=eff_u.sort_order if eff_u else 999,
                    pso_id=eff_pso_id,
                    pso_name=eff_pso_name,
                    pso_code=eff_pso_name
                    if selected_date < cur_date
                    else (eff_pso_u.code if eff_pso_u else "—"),
                    pso_order=eff_pso_u.sort_order if eff_pso_u else 999,
                    selected_date=selected_date,
                )
            )

    aerial_by_unit: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for v in vehicles:
        if v["is_aerial"]:
            aerial_by_unit[v["unit_id"]].append(v)

    uncovered_units: list[dict[str, Any]] = []
    uncovered_unit_ids: set[int] = set()
    for uid, a_vehs in aerial_by_unit.items():
        if not any(v["canon"] == "combat" for v in a_vehs):
            uncovered_unit_ids.add(uid)
            first = a_vehs[0]
            c_rep = sum(1 for v in a_vehs if v["canon"] == "repair")
            c_res = sum(1 for v in a_vehs if v["canon"] == "reserve")
            c_oth = sum(1 for v in a_vehs if v["canon"] == "other")
            parts_txt = []
            if c_rep:
                parts_txt.append(f"{c_rep} в ремонте")
            if c_res:
                parts_txt.append(f"{c_res} резерв")
            if c_oth:
                parts_txt.append(f"{c_oth} ТО/выкл.")
            uncovered_units.append(
                {
                    "unit_id": uid,
                    "unit_name": first["unit_name"],
                    "pso_id": first["pso_id"],
                    "pso_name": first["pso_name"],
                    "pso_order": first["pso_order"],
                    "unit_order": first["unit_order"],
                    "total_aerial": len(a_vehs),
                    "status_summary": " · ".join(parts_txt) if parts_txt else "нет в БР",
                }
            )
    uncovered_units.sort(key=lambda x: (x["pso_order"], x["unit_order"], x["unit_name"]))

    return {
        "scope": scope,
        "scope_uid": scope_uid,
        "selected_pso_id": selected_pso_id,
        "scope_psos": [
            {
                "id": p.id,
                "name": pso_names.get(p.id) or p.short_name or p.name,
                "code": p.code,
            }
            for p in scope_psos
        ],
        "selected_date": selected_date,
        "cur_date": cur_date,
        "target_psch_ids": target_psch_ids,
        "submitted_psch_ids": submitted_psch_ids,
        "submitted_units_meta": submitted_units_meta,
        "missing_psch_names": missing_psch_names,
        "pso_map": pso_map,
        "psch_map": psch_map,
        "vehicles": vehicles,
        "uncovered_units": uncovered_units,
        "uncovered_unit_ids": uncovered_unit_ids,
        "staff": {
            "on_duty": staff_on_duty,
            "listed": staff_listed,
            "in_br": staff_in_br,
            "gdzs": staff_gdzs,
            "duty_pct": round(staff_on_duty * 100 / staff_listed) if staff_listed > 0 else 0,
            "submitted_count": len(submitted_psch_ids),
            "expected_count": len(target_psch_ids),
        },
    }
