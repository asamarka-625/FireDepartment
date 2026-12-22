"""Аналитика раздела «Ремонты»: единый расчёт для экрана, API и выгрузки Excel."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Any

from sqlalchemy.orm import Session

from app.domain.duty import format_date_genitive_ru, format_date_ru
from app.domain.repairs import RepairFilters, build_repair_report
from app.models import User
from app.services.analytics.snapshot import load_submitted_snapshot


def _build_repair_data_from_snapshot(snap: dict[str, Any]) -> dict[str, Any]:
    """Готовит единую структуру подразделений (включая части без техники), типов и машин."""
    units: dict[int, dict[str, Any]] = {
        u["id"]: {
            "id": u["id"],
            "name": u["name"],
            "pso_id": u["pso_id"],
            "pso": u["pso"],
            "order": u["order"],
        }
        for u in snap.get("submitted_units_meta", [])
    }
    types: dict[int, dict[str, Any]] = {}
    vehicles: list[dict[str, Any]] = []
    for v in snap["vehicles"]:
        uid, tid = v["unit_id"], v["type_id"]
        if uid not in units:
            units[uid] = {
                "id": uid,
                "name": v["unit_name"],
                "pso_id": v["pso_id"],
                "pso": v["pso_name"],
                "order": [v["pso_order"], v["unit_order"], uid],
            }
        types[tid] = {
            "id": tid,
            "name": v["type_name"],
            "code": v["type_code"],
            "family": v["family_code"],
            "aerial": v["is_aerial"],
            "order": v["type_order"],
        }
        vehicles.append(
            {
                **v,
                "id": v["vehicle_id"],
                "effective_unit_id": v.get("effective_unit_id", uid),
                "type": types[tid],
                "repair_since": v["since_iso"],
                "repair_expected_end": v.get("expected_end_iso", ""),
            }
        )
    return {
        "units": list(units.values()),
        "types": list(types.values()),
        "vehicles": vehicles,
    }


def build_repairs_excel_report(
    db: Session,
    filters: RepairFilters,
    user: User,
    *,
    include_other: bool = False,
) -> dict[str, Any]:
    """Строит данные для Excel-выгрузки ремонтов на том же ядре, что и экран /repairs."""
    snap = load_submitted_snapshot(
        db, user, filters.date, filters.pso, include_non_fire=include_other
    )
    data = _build_repair_data_from_snapshot(snap)
    return build_repair_report(
        data,
        filters,
        "",
        scope_pso=snap["scope_uid"] if snap["scope"] == "pso" else 0,
        scope_psch=snap["scope_uid"] if snap["scope"] == "psch" else 0,
    )


def build_repairs_v2_payload(
    db: Session,
    user: User,
    selected_date: dt.date,
    pso_id: int = 0,
    min_days: int = 0,
    show_empty: bool = False,
    psch_id: int = 0,
    type_id: int = 0,
    include_other: bool = False,
) -> dict[str, Any]:
    """Данные для экрана и API «Отчёт по ремонту» с фильтрами ПСО, ПСЧ, тип, сутки, пустые."""
    snap = load_submitted_snapshot(db, user, selected_date, pso_id, include_non_fire=include_other)
    all_vehs = snap["vehicles"]
    vehs = [
        v
        for v in all_vehs
        if (not psch_id or v["unit_id"] == psch_id) and (not type_id or v["type_id"] == type_id)
    ]

    type_meta: dict[int, dict[str, Any]] = {}
    for v in vehs:
        tid = v["type_id"]
        if tid not in type_meta:
            type_meta[tid] = {
                "id": tid,
                "code": v["type_code"],
                "order": v["type_order"],
                "fleet_total": 0,
                "repair_total": 0,
            }
        type_meta[tid]["fleet_total"] += 1

    def _is_counted_repair(v: dict[str, Any]) -> bool:
        if v["canon"] != "repair":
            return False
        if min_days > 0:
            return v["repair_days"] is not None and v["repair_days"] > min_days
        return True

    repair_items: list[dict[str, Any]] = []
    for v in vehs:
        if _is_counted_repair(v):
            type_meta[v["type_id"]]["repair_total"] += 1
            repair_items.append(
                {
                    "vehicle_id": v["vehicle_id"],
                    "pso_id": v["pso_id"],
                    "pso_name": v["pso_name"],
                    "unit_id": v["unit_id"],
                    "unit_name": v["unit_name"],
                    "type_id": v["type_id"],
                    "type_code": v["type_code"],
                    "model": v["model"],
                    "plate": v["plate"],
                    "since_iso": v["since_iso"],
                    "since_ru": v["since_ru"],
                    "expected_end_iso": v.get("expected_end_iso", ""),
                    "expected_end_ru": v.get("expected_end_ru", ""),
                    "days": v["repair_days"] or 0,
                    "reason": v["reason"],
                }
            )
    repair_items.sort(key=lambda x: (-x["days"], x["pso_name"], x["unit_name"], x["type_code"]))

    columns = [
        t
        for t in sorted(type_meta.values(), key=lambda x: (x["order"], x["code"]))
        if type_id or show_empty or t["repair_total"] > 0
    ]
    col_ids = [c["id"] for c in columns]

    # Включаем подавшие части без пожарной техники, если включён show_empty
    pso_rows_map: dict[int, dict[str, Any]] = {}
    for u_meta in snap.get("submitted_units_meta", []):
        if psch_id and u_meta["id"] != psch_id:
            continue
        pid = u_meta["pso_id"]
        uid = u_meta["id"]
        if pid not in pso_rows_map:
            pso_rows_map[pid] = {
                "pso_id": pid,
                "name": u_meta["pso"],
                "order": u_meta["pso_order"],
                "fleet_total": 0,
                "repair_total": 0,
                "cells": defaultdict(lambda: {"rep": 0, "fleet": 0}),
                "pschs": {},
            }
        pso_rows_map[pid]["pschs"][uid] = {
            "unit_id": uid,
            "name": u_meta["name"],
            "order": u_meta["unit_order"],
            "fleet_total": 0,
            "repair_total": 0,
            "cells": defaultdict(lambda: {"rep": 0, "fleet": 0}),
        }

    for v in vehs:
        pid = v["pso_id"]
        uid = v["unit_id"]
        tid = v["type_id"]
        is_rep = _is_counted_repair(v)

        if pid not in pso_rows_map:
            pso_rows_map[pid] = {
                "pso_id": pid,
                "name": v["pso_name"],
                "order": v["pso_order"],
                "fleet_total": 0,
                "repair_total": 0,
                "cells": defaultdict(lambda: {"rep": 0, "fleet": 0}),
                "pschs": {},
            }
        pr = pso_rows_map[pid]
        pr["fleet_total"] += 1
        pr["cells"][tid]["fleet"] += 1
        if is_rep:
            pr["repair_total"] += 1
            pr["cells"][tid]["rep"] += 1

        if uid not in pr["pschs"]:
            pr["pschs"][uid] = {
                "unit_id": uid,
                "name": v["unit_name"],
                "order": v["unit_order"],
                "fleet_total": 0,
                "repair_total": 0,
                "cells": defaultdict(lambda: {"rep": 0, "fleet": 0}),
            }
        ur = pr["pschs"][uid]
        ur["fleet_total"] += 1
        ur["cells"][tid]["fleet"] += 1
        if is_rep:
            ur["repair_total"] += 1
            ur["cells"][tid]["rep"] += 1

    matrix_rows = []
    totals_cells = {tid: {"rep": 0, "fleet": 0} for tid in col_ids}
    grand_rep = 0
    grand_fleet = len(vehs)

    for pr in sorted(pso_rows_map.values(), key=lambda x: (x["order"], x["name"])):
        grand_rep += pr["repair_total"]
        for tid in col_ids:
            totals_cells[tid]["rep"] += pr["cells"][tid]["rep"]
            totals_cells[tid]["fleet"] += pr["cells"][tid]["fleet"]
        if not show_empty and pr["repair_total"] == 0:
            continue
        pschs_out = []
        for ur in sorted(pr["pschs"].values(), key=lambda x: (x["order"], x["name"])):
            if not show_empty and ur["repair_total"] == 0:
                continue
            pschs_out.append(
                {
                    "unit_id": ur["unit_id"],
                    "name": ur["name"],
                    "repair_total": ur["repair_total"],
                    "fleet_total": ur["fleet_total"],
                    "cells": {str(tid): dict(ur["cells"][tid]) for tid in col_ids},
                }
            )
        if pschs_out:
            matrix_rows.append(
                {
                    "pso_id": pr["pso_id"],
                    "name": pr["name"],
                    "repair_total": pr["repair_total"],
                    "fleet_total": pr["fleet_total"],
                    "cells": {str(tid): dict(pr["cells"][tid]) for tid in col_ids},
                    "pschs": pschs_out,
                }
            )

    return {
        "meta": {
            "scope": snap["scope"],
            "selected_pso_id": snap["selected_pso_id"],
            "selected_psch_id": psch_id,
            "selected_type_id": type_id,
            "scope_psos": snap["scope_psos"],
            "selected_date": selected_date.isoformat(),
            "selected_date_ru": format_date_ru(selected_date),
            "selected_date_genitive": format_date_genitive_ru(selected_date),
            "current_duty_date": snap["cur_date"].isoformat(),
            "min_days": min_days,
            "show_empty": show_empty,
            "include_other": include_other,
            "submitted_count": snap["staff"]["submitted_count"],
            "expected_count": snap["staff"]["expected_count"],
        },
        "kpi": {
            "total_repairs": grand_rep,
            "total_fleet": grand_fleet,
            "pct": round(grand_rep * 100 / grand_fleet) if grand_fleet else 0,
        },
        "columns": columns,
        "matrix_rows": matrix_rows,
        "totals": {
            "label": "Итого по ПСО"
            if (snap["selected_pso_id"] or psch_id)
            else "Всего по гарнизону",
            "repair_total": grand_rep,
            "fleet_total": grand_fleet,
            "cells": {str(tid): totals_cells[tid] for tid in col_ids},
        },
        "items": repair_items,
    }
