"""Аналитика для Оперативного дашборда (готовность, ремонты, высотная, ФПС 7/30 дней)."""

from __future__ import annotations

import datetime as dt
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.duty import format_date_genitive_ru, format_date_ru, get_now_msk
from app.models import FpsEngagement, User
from app.services.analytics.snapshot import load_submitted_snapshot
from app.services.fps import fps_minutes, submitted_fps


def build_dashboard_v2_payload(
    db: Session,
    user: User,
    selected_date: dt.date,
    pso_id: int = 0,
    fps_days: int = 7,
) -> dict[str, Any]:
    """Данные для Оперативного дашборда (4 ряда показателей + динамика ФПС 7/30 дней)."""
    snap = load_submitted_snapshot(db, user, selected_date, pso_id)
    vehs = snap["vehicles"]
    fps_days_norm = 30 if fps_days >= 30 else 7

    counts = Counter(v["canon"] for v in vehs)
    total = len(vehs)
    combat = counts["combat"]
    reserve = counts["reserve"]
    repair = counts["repair"]
    other = counts["other"]
    serviceable = combat + reserve

    a_vehs = [v for v in vehs if v["is_aerial"]]
    a_counts = Counter(v["canon"] for v in a_vehs)
    aerial = {
        "total": len(a_vehs),
        "combat": a_counts["combat"],
        "reserve": a_counts["reserve"],
        "repair": a_counts["repair"],
        "other": a_counts["other"],
    }

    by_pso: dict[int, dict[str, Any]] = {}
    for v in vehs:
        pid = v["pso_id"]
        if pid not in by_pso:
            by_pso[pid] = {
                "pso_id": pid,
                "name": v["pso_name"],
                "order": v["pso_order"],
                "combat": 0,
                "reserve": 0,
                "repair": 0,
                "other": 0,
                "total": 0,
                "pschs": {},
            }
        g = by_pso[pid]
        g[v["canon"]] += 1
        g["total"] += 1

        uid = v["unit_id"]
        if uid not in g["pschs"]:
            g["pschs"][uid] = {
                "unit_id": uid,
                "name": v["unit_name"],
                "order": v["unit_order"],
                "combat": 0,
                "reserve": 0,
                "repair": 0,
                "other": 0,
                "total": 0,
            }
        pg = g["pschs"][uid]
        pg[v["canon"]] += 1
        pg["total"] += 1

    pso_readiness = []
    for g in by_pso.values():
        g["serviceable_pct"] = (
            round((g["combat"] + g["reserve"]) * 100 / g["total"]) if g["total"] else 0
        )
        psch_list = []
        for pg in g["pschs"].values():
            pg["serviceable_pct"] = (
                round((pg["combat"] + pg["reserve"]) * 100 / pg["total"]) if pg["total"] else 0
            )
            psch_list.append(pg)
        psch_list.sort(key=lambda x: (x["serviceable_pct"], -x["repair"], x["order"], x["name"]))
        g["pschs"] = psch_list
        pso_readiness.append(g)

    pso_readiness.sort(key=lambda x: (x["serviceable_pct"], -x["repair"], x["name"]))

    rep_vehs = [v for v in vehs if v["canon"] == "repair"]
    pie_ac = pie_aerial = pie_other = 0
    long_repairs = []
    for v in rep_vehs:
        if v["is_aerial"]:
            pie_aerial += 1
        elif v["is_ac"]:
            pie_ac += 1
        else:
            pie_other += 1

        d = v["repair_days"] or 0
        if d > 30:
            long_repairs.append(
                {
                    "vehicle_id": v["vehicle_id"],
                    "label": v["type_code"],
                    "model": v["model"],
                    "plate": v["plate"],
                    "unit_name": v["unit_name"],
                    "pso_name": v["pso_name"],
                    "days": d,
                    "since_ru": v["since_ru"],
                    "reason": v["reason"],
                }
            )
    long_repairs.sort(key=lambda x: (-x["days"], x["pso_name"], x["unit_name"]))

    date_from = selected_date - dt.timedelta(days=fps_days_norm - 1)
    fps_q = select(FpsEngagement).where(
        submitted_fps(),
        FpsEngagement.is_deleted.is_(False),
        FpsEngagement.duty_date >= date_from,
        FpsEngagement.duty_date <= selected_date,
    )
    if snap["scope"] == "psch" and snap["scope_uid"]:
        fps_q = fps_q.where(FpsEngagement.unit_id == snap["scope_uid"])
    elif snap["selected_pso_id"]:
        fps_q = fps_q.where(FpsEngagement.pso_unit_id == snap["selected_pso_id"])

    fps_rows = db.scalars(fps_q).all()
    now_msk = get_now_msk()

    daily_cases: Counter[dt.date] = Counter()
    today_cases = 0
    today_mh = 0.0
    today_ph = 0.0
    period_cases = 0
    period_mh = 0.0
    period_ph = 0.0

    for eng in fps_rows:
        hrs = fps_minutes(eng, now_msk) / 60
        ph = hrs * (eng.crew_count or 0)
        daily_cases[eng.duty_date] += 1
        period_cases += 1
        period_mh += hrs
        period_ph += ph
        if eng.duty_date == selected_date:
            today_cases += 1
            today_mh += hrs
            today_ph += ph

    fps_series = []
    for i in range(fps_days_norm):
        d = date_from + dt.timedelta(days=i)
        fps_series.append(
            {
                "date_iso": d.isoformat(),
                "label": d.strftime("%d.%m"),
                "cases": daily_cases.get(d, 0),
                "is_today": d == selected_date,
            }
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
            "fps_days": fps_days_norm,
            "submitted_count": snap["staff"]["submitted_count"],
            "expected_count": snap["staff"]["expected_count"],
            "missing_psch_names": snap["missing_psch_names"],
        },
        "staff": snap["staff"],
        "fleet": {
            "total": total,
            "combat": combat,
            "reserve": reserve,
            "repair": repair,
            "other": other,
            "serviceable": serviceable,
            "serviceable_pct": round(serviceable * 100 / total) if total else 0,
            "repair_pct": round(repair * 100 / total) if total else 0,
        },
        "aerial": aerial,
        "pso_readiness": pso_readiness,
        "repairs": {
            "total": repair,
            "pie": [
                {"key": "ac", "label": "АЦ", "count": pie_ac, "color": "#9AB6CC"},
                {
                    "key": "aerial",
                    "label": "Высотная",
                    "count": pie_aerial,
                    "color": "#D49696",
                },
                {"key": "other", "label": "Прочая", "count": pie_other, "color": "#D9C08F"},
            ],
            "long_over_30": long_repairs,
        },
        "uncovered_aerial": snap["uncovered_units"],
        "fps": {
            "days": fps_days_norm,
            "date_from_short": date_from.strftime("%d.%m"),
            "date_to_short": selected_date.strftime("%d.%m"),
            "today": {
                "cases": today_cases,
                "machine_hours": round(today_mh, 2),
                "person_hours": round(today_ph, 2),
            },
            "period": {
                "cases": period_cases,
                "machine_hours": round(period_mh, 2),
                "person_hours": round(period_ph, 2),
            },
            "series": fps_series,
        },
    }
