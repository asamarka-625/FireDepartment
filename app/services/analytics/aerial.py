"""Аналитика раздела «Высотная техника»."""

from __future__ import annotations

import datetime as dt
from collections import Counter
from typing import Any

from sqlalchemy.orm import Session

from app.domain.duty import format_date_genitive_ru, format_date_ru
from app.models import User
from app.services.analytics.snapshot import load_submitted_snapshot


def build_aerial_payload(
    db: Session,
    user: User,
    selected_date: dt.date,
    pso_id: int = 0,
) -> dict[str, Any]:
    """Данные для экрана и API «Высотная техника»."""
    snap = load_submitted_snapshot(db, user, selected_date, pso_id)
    a_vehs = [v for v in snap["vehicles"] if v["is_aerial"]]
    uncovered_ids = snap["uncovered_unit_ids"]

    counts = Counter(v["canon"] for v in a_vehs)
    items = []
    for v in a_vehs:
        is_uncov = v["unit_id"] in uncovered_ids
        items.append(
            {
                "vehicle_id": v["vehicle_id"],
                "pso_id": v["pso_id"],
                "pso_name": v["pso_name"],
                "unit_id": v["unit_id"],
                "unit_name": v["unit_name"],
                "type_code": v["type_code"],
                "model": v["model"],
                "plate": v["plate"],
                "status": v["status"],
                "canon": v["canon"],
                "since_iso": v["since_iso"],
                "since_ru": v["since_ru"],
                "days": v["repair_days"],
                "reason": v["reason"],
                "is_uncovered": is_uncov,
            }
        )
    items.sort(
        key=lambda x: (
            0 if x["canon"] == "repair" else 1,
            -(x["days"] or 0),
            x["pso_name"],
            x["unit_name"],
            x["type_code"],
        )
    )

    return {
        "meta": {
            "scope": snap["scope"],
            "selected_pso_id": snap["selected_pso_id"],
            "scope_psos": snap["scope_psos"],
            "selected_date": selected_date.isoformat(),
            "selected_date_ru": format_date_ru(selected_date),
            "selected_date_genitive": format_date_genitive_ru(selected_date),
            "current_duty_date": snap["cur_date"].isoformat(),
            "submitted_count": snap["staff"]["submitted_count"],
            "expected_count": snap["staff"]["expected_count"],
        },
        "summary": {
            "total": len(a_vehs),
            "combat": counts["combat"],
            "reserve": counts["reserve"],
            "other": counts["other"],
            "repair": counts["repair"],
            "no_cover_repair": sum(
                1 for x in items if x["canon"] == "repair" and x["is_uncovered"]
            ),
        },
        "uncovered_units": snap["uncovered_units"],
        "items": items,
    }
