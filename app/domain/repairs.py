"""Чистые алгоритмы расчёта ремонтов, высотной техники и склейки эпизодов ремонта."""

from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from app.domain.duty import format_date_ru, get_now_msk, repair_days
from app.domain.enums import ACTIVE_COMBAT_STATUSES, RESERVE_STATUSES, VehicleStatus
from app.domain.vehicles import aerial_family

LOSS_OF_COVERAGE = "В подразделении не осталось высотной техники в боевом расчёте"
SUMMARY_TITLE = "Сводный отчёт по ремонту техники"
AERIAL_TITLE = "Высотная техника"
DETAIL_HEADERS = (
    "ПСО",
    "ПСЧ",
    "Тип",
    "Марка",
    "Госномер",
    "Состояние",
    "Дата постановки",
    "План окончания",
    "Суток",
    "Причина",
)
AERIAL_HEADERS = (
    "ПСО",
    "ПСЧ",
    "Тип",
    "Марка",
    "Госномер",
    "Дата постановки",
    "План окончания",
    "Суток",
    "Причина",
    "Готовность ПСЧ",
)


@dataclass
class RepairFilters:
    """Параметры фильтрации отчёта по ремонтам (экран, API, Excel)."""

    date: dt.date
    pso: int = 0
    psch: int = 0
    type_id: int = 0
    over_days: int = 0
    show_all: bool = False

    def params(self) -> dict[str, Any]:
        p: dict[str, Any] = {
            "date": self.date.isoformat(),
            "over_days": self.over_days,
            "show_all": int(self.show_all),
        }
        if self.pso:
            p["pso"] = self.pso
        if self.psch:
            p["psch"] = self.psch
        if self.type_id:
            p["type_id"] = self.type_id
        return p


def _summary_row(
    name: str,
    type_ids: list[int],
    fleet: Counter[int],
    repairs: dict[int, list[dict[str, Any]]],
    level: str,
    unit_order: dict[str, int],
    group_id: str | None = None,
) -> dict[str, Any]:
    all_repairs = sorted(
        (item for t in type_ids for item in repairs[t]),
        key=lambda item: (
            unit_order.get(item["psch"], 9999),
            item["type_order"],
            item["plate"],
        ),
    )
    return {
        "name": name,
        "level": level,
        "group_id": group_id,
        "stock_total": sum(fleet.values()),
        "cells": [
            {"stock": fleet[t], "count": len(repairs[t]), "repairs": repairs[t]} for t in type_ids
        ],
        "total": len(all_repairs),
        "all_repairs": all_repairs,
    }


def build_repair_report(
    data: dict[str, Any],
    filters: RepairFilters,
    archive_note: str,
    scope_pso: int = 0,
    scope_psch: int = 0,
) -> dict[str, Any]:
    """Единое ядро сводного отчёта по ремонтам и высотной технике (Excel и экран)."""
    scope_units = sorted(
        (
            u
            for u in data["units"]
            if (not scope_pso or u["pso_id"] == scope_pso)
            and (not scope_psch or u["id"] == scope_psch)
        ),
        key=lambda u: u["order"],
    )
    psos = {u["pso_id"] or 0: u["pso"] for u in scope_units}
    part_names = {u["id"]: u["name"] for u in scope_units}
    types = sorted(data["types"], key=lambda t: (t["order"], t["id"]))
    type_names = {t["id"]: t["code"] for t in types}
    selected_types = [t for t in types if not filters.type_id or t["id"] == filters.type_id]
    selected_type_ids = {t["id"] for t in selected_types}
    units = {
        u["id"]: u
        for u in scope_units
        if (not filters.pso or u["pso_id"] == filters.pso)
        and (not filters.psch or u["id"] == filters.psch)
    }
    unit_order = {u["name"]: i for i, u in enumerate(scope_units)}

    fleet_by_unit: dict[int, Counter[int]] = defaultdict(Counter)
    repairs_by_unit: dict[int, dict[int, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    all_fleet_total: Counter[int] = Counter()
    all_repairs_total: Counter[int] = Counter()
    repairs: list[dict[str, Any]] = []
    aerial_repairs: list[dict[str, Any]] = []
    aerial_counters: dict[str, Counter[str]] = {
        aerial_family(t.get("family"), t.get("code")): Counter()
        for t in selected_types
        if t["aerial"]
    }
    aerial_units_with_fleet: set[int] = set()
    undated_repairs_excluded = 0

    combat_units = {
        v["effective_unit_id"]
        for v in data["vehicles"]
        if v["type"]["aerial"] and v["status"] in ACTIVE_COMBAT_STATUSES
    }

    for v in sorted(data["vehicles"], key=lambda v: (v["type"]["order"], v["id"])):
        unit = units.get(v["unit_id"])
        if unit is None or v["type_id"] not in selected_type_ids:
            continue
        code = v["type"]["code"]
        repair_since = dt.date.fromisoformat(v["repair_since"]) if v["repair_since"] else None
        expected_end = (
            dt.date.fromisoformat(v["repair_expected_end"])
            if v.get("repair_expected_end")
            else None
        )
        days = repair_days(repair_since, filters.date)
        if v["status"] == VehicleStatus.REPAIR and filters.over_days and days is None:
            undated_repairs_excluded += 1
        is_repair = v["status"] == VehicleStatus.REPAIR and (
            not filters.over_days or (days is not None and days > filters.over_days)
        )
        fleet_by_unit[unit["id"]][v["type_id"]] += 1
        all_fleet_total[v["type_id"]] += 1
        is_aerial = v["type"]["aerial"]
        if is_aerial:
            aerial_units_with_fleet.add(unit["id"])
            st = v["status"]
            fam = aerial_family(v["type"].get("family"), v["type"].get("code"))
            aerial_counters.setdefault(fam, Counter()).update(
                total=1,
                combat=int(st in ACTIVE_COMBAT_STATUSES),
                reserve=int(st in RESERVE_STATUSES),
                repair_all=int(st == VehicleStatus.REPAIR),
                other_off=int(
                    st not in ACTIVE_COMBAT_STATUSES
                    and st != VehicleStatus.REPAIR
                    and st not in RESERVE_STATUSES
                ),
                repair=int(is_repair),
            )
        if is_repair:
            all_repairs_total[v["type_id"]] += 1
            detail = {
                "pso": unit["pso"],
                "psch": unit["name"],
                "type": code,
                "type_order": v["type"]["order"],
                "model": v["model"],
                "type_name": v["type"]["name"],
                "plate": v["plate"],
                "status": v["status"],
                "since": repair_since,
                "expected_end": expected_end,
                "days": days,
                "reason": v["reason"] or "—",
                "coverage_lost": is_aerial and unit["id"] not in combat_units,
            }
            repairs_by_unit[unit["id"]][v["type_id"]].append(detail)
            if is_aerial:
                aerial_repairs.append(detail)
            repairs.append(detail)

    if filters.type_id:
        visible_types = selected_types
    elif filters.show_all:
        visible_types = [t for t in selected_types if all_fleet_total[t["id"]] > 0]
    else:
        visible_types = [t for t in selected_types if all_repairs_total[t["id"]] > 0]
    visible_type_ids = [t["id"] for t in visible_types]

    by_pso: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for unit in units.values():
        by_pso[unit["pso_id"]].append(unit)
    all_fleet: Counter[int] = Counter()
    all_repairs: dict[int, list[dict[str, Any]]] = defaultdict(list)
    summary: list[dict[str, Any]] = []
    pso_group_count = 0
    for group in by_pso.values():
        group_fleet: Counter[int] = Counter()
        group_repairs: dict[int, list[dict[str, Any]]] = defaultdict(list)
        parts: list[dict[str, Any]] = []
        group_id = f"pso-{group[0]['pso_id'] or 0}"
        for unit in group:
            stock = fleet_by_unit[unit["id"]]
            detail_map = repairs_by_unit[unit["id"]]
            group_fleet.update(stock)
            for t, rows in detail_map.items():
                group_repairs[t].extend(rows)
            if filters.show_all or detail_map:
                parts.append(
                    _summary_row(
                        unit["name"],
                        visible_type_ids,
                        stock,
                        detail_map,
                        "part",
                        unit_order,
                        group_id=group_id,
                    )
                )
        if parts:
            pso_group_count += 1
            summary.append(
                _summary_row(
                    group[0]["pso"],
                    visible_type_ids,
                    group_fleet,
                    group_repairs,
                    "pso",
                    unit_order,
                    group_id=group_id,
                )
            )
            summary.extend(parts)
        all_fleet.update(group_fleet)
        for t, rows in group_repairs.items():
            all_repairs[t].extend(rows)

    total_label = (
        "Всего по выборке"
        if filters.pso or filters.psch or scope_pso or scope_psch
        else "Всего по гарнизону"
    )
    summary.append(
        _summary_row(total_label, visible_type_ids, all_fleet, all_repairs, "total", unit_order)
    )

    repairs.sort(key=lambda row: (unit_order[row["psch"]], row["type_order"], row["plate"]))
    aerial_repairs.sort(key=lambda row: (unit_order[row["psch"]], row["type_order"], row["plate"]))

    aerial_total: Counter[str] = Counter()
    for counts in aerial_counters.values():
        aerial_total.update(counts)
    aerial_families = [(fam, cnt) for fam, cnt in aerial_counters.items() if cnt["total"] > 0]
    units_without_combat_names = sorted(
        (units[uid]["name"] for uid in aerial_units_with_fleet if uid not in combat_units),
        key=lambda name: unit_order.get(name, 9999),
    )
    aerial_summary = {
        "total": aerial_total["total"],
        "combat": aerial_total["combat"],
        "reserve": aerial_total["reserve"],
        "other_off": aerial_total["other_off"],
        "repair_all": aerial_total["repair_all"],
        "repair": aerial_total["repair"],
        "units_without_combat": len(units_without_combat_names),
        "units_without_combat_names": units_without_combat_names,
    }

    filter_labels = []
    eff_pso = filters.pso or scope_pso
    eff_psch = filters.psch or scope_psch
    if eff_pso:
        filter_labels.append(f"ПСО — {psos.get(eff_pso, 'все')}")
    if eff_psch:
        filter_labels.append(f"ПСЧ — {part_names.get(eff_psch, 'все')}")
    if filters.type_id:
        filter_labels.append(f"Тип — {type_names.get(filters.type_id, 'все')}")
    filter_labels.extend(
        [
            f"Суток в ремонте — {'более ' + str(filters.over_days) if filters.over_days else 'любое число'}",
            "Показать части и типы техники без ремонта"
            if filters.show_all
            else "Только подразделения с ремонтом",
        ]
    )

    return {
        "filters": filters,
        "formed": get_now_msk(),
        "archive_note": archive_note,
        "undated_repairs_excluded": undated_repairs_excluded,
        "filter_labels": filter_labels,
        "psos": psos,
        "parts": scope_units,
        "types": types,
        "visible_types": visible_types,
        "auto_expand_pso": pso_group_count <= 1,
        "summary": summary,
        "repairs": repairs,
        "aerial_repairs": aerial_repairs,
        "aerial_summary": aerial_summary,
        "aerial_families": aerial_families,
    }


def analyze_vehicle_episodes(
    date_list: list[dt.date],
    day_records: dict[dt.date, dict[str, Any]],
    earlier_records: dict[dt.date, dict[str, Any]],
    next_day_rec: dict[str, Any] | None,
    cur_date: dt.date,
) -> dict[str, Any]:
    """Склейка эпизодов ремонта за период с учётом переходящих ремонтов и окна 00:00–08:59."""
    n = len(date_list)
    counts: Counter[str] = Counter()
    submitted_days = 0

    episodes: list[dict[str, Any]] = []
    cur_ep: dict[str, Any] | None = None
    last_sub_idx: int | None = None

    for i, d in enumerate(date_list):
        rec = day_records.get(d)
        if rec is None:
            continue
        submitted_days += 1
        canon = rec["canon"]
        counts[canon] += 1

        if canon == "repair":
            gap = (i - last_sub_idx - 1) if last_sub_idx is not None else 999
            cdate = rec.get("since_iso") or ""
            can_continue = cur_ep is not None and (
                gap == 0 or (gap <= 3 and cdate and cdate == cur_ep["comment_date"])
            )
            if can_continue and cur_ep is not None:
                cur_ep["end_idx"] = i
                cur_ep["end_date"] = d
                cur_ep["days_in_period"] += 1
                if rec.get("reason"):
                    cur_ep["reason"] = rec["reason"]
            else:
                cur_ep = {
                    "start_idx": i,
                    "end_idx": i,
                    "start_date": d,
                    "end_date": d,
                    "days_in_period": 1,
                    "comment_date": cdate,
                    "reason": rec.get("reason") or "",
                    "is_carry_over": False,
                    "full_start_iso": d.isoformat(),
                    "full_days": 1,
                    "is_ongoing": False,
                    "quick_return_gap": None,
                }
                episodes.append(cur_ep)
        else:
            cur_ep = None

        last_sub_idx = i

    # Календарная длительность каждого эпизода не зависит от выбранного окна и пропусков
    for idx, ep in enumerate(episodes):
        full_start = ep["start_date"]
        extra_days = 0
        is_carry = False

        # Ищем продолжение до начала окна только если до эпизода не было других поданных дней в окне
        has_earlier_in_window = any(d < ep["start_date"] for d in day_records)
        if idx == 0 and not has_earlier_in_window:
            probe = date_list[0] - dt.timedelta(days=1)
            earliest_known = min(earlier_records.keys()) if earlier_records else None
            while earliest_known and probe >= earliest_known and (full_start - probe).days <= 4:
                erec = earlier_records.get(probe)
                if erec is None:
                    probe -= dt.timedelta(days=1)
                    continue
                if erec["canon"] == "repair" and (
                    (full_start - probe).days == 1
                    or (ep["comment_date"] and erec.get("since_iso") == ep["comment_date"])
                ):
                    is_carry = True
                    full_start = probe
                    extra_days += 1
                    probe -= dt.timedelta(days=1)
                else:
                    break

        if ep["comment_date"]:
            try:
                cd = dt.date.fromisoformat(ep["comment_date"])
                # Учитываем границу 00:00–08:59 (comment_date == end_date + 1 допустима)
                if cd <= ep["end_date"] + dt.timedelta(days=1):
                    if cd < date_list[0]:
                        is_carry = True
                    if cd < full_start:
                        full_start = cd
            except ValueError:
                pass

        ep["is_carry_over"] = is_carry
        ep["full_start_iso"] = full_start.isoformat()
        calendar_days = max(1, (ep["end_date"] - full_start).days + 1)
        ep["full_days"] = max(ep["days_in_period"] + extra_days, calendar_days)

    # Идущий сейчас ремонт
    if episodes:
        last_ep = episodes[-1]
        if last_ep["end_idx"] == n - 1 and (
            date_list[-1] >= cur_date
            or (next_day_rec is not None and next_day_rec["canon"] == "repair")
        ):
            last_ep["is_ongoing"] = True

    # Повторный возврат (разрыв <= 3 дня)
    quick_returns = 0
    for idx in range(1, len(episodes)):
        gap = episodes[idx]["start_idx"] - episodes[idx - 1]["end_idx"] - 1
        if gap <= 3:
            quick_returns += 1
            episodes[idx]["quick_return_gap"] = max(0, gap)

    now_rec = None
    for d in reversed(date_list):
        if d in day_records:
            now_rec = day_records[d]
            break

    now_label = "Нет данных"
    now_canon = "miss"
    if now_rec:
        now_canon = now_rec["canon"]
        if now_canon == "repair":
            fd = episodes[-1]["full_days"] if episodes else (now_rec.get("repair_days") or 1)
            now_label = f"В ремонте ({fd} дн.)"
        elif now_canon == "combat":
            now_label = "В строю"
        else:
            now_label = now_rec["status"]

    rep_days = counts["repair"]
    return {
        "submitted_days": submitted_days,
        "counts": {
            "combat": counts["combat"],
            "reserve": counts["reserve"],
            "other": counts["other"],
            "repair": rep_days,
        },
        "repair_count": len(episodes),
        "repair_days": rep_days,
        "repair_pct": round(rep_days * 100 / submitted_days) if submitted_days else 0,
        "longest_days": max((e["days_in_period"] for e in episodes), default=0),
        "quick_returns": quick_returns,
        "now_label": now_label,
        "now_canon": now_canon,
        "episodes": [
            {
                "start_iso": e["start_date"].isoformat(),
                "end_iso": e["end_date"].isoformat(),
                "start_ru": format_date_ru(e["start_date"]),
                "end_ru": format_date_ru(e["end_date"]),
                "days_in_period": e["days_in_period"],
                "full_days": e["full_days"],
                "is_carry_over": e["is_carry_over"],
                "full_start_ru": format_date_ru(dt.date.fromisoformat(e["full_start_iso"])),
                "is_ongoing": e["is_ongoing"],
                "quick_return_gap": e["quick_return_gap"],
                "reason": e["reason"],
            }
            for e in episodes
        ],
    }
