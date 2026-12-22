"""Чистые расчёты контура «Привлечение в ФПС»: интервалы, часы, пробег и группировка."""

from __future__ import annotations

import datetime as dt
import math
import re
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any

from app.domain.exceptions import ValidationError

HHMM_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def parse_date_optional(raw: Any) -> dt.date | None:
    """Разбирает дату в форматах ГГГГ-ММ-ДД или ДД.ММ.ГГГГ; для пустой строки возвращает None."""
    s = str(raw or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Некорректная дата: «{s}»")


def _parse_hhmm(raw: str, field_label: str) -> dt.time:
    m = HHMM_RE.match((raw or "").strip())
    if not m:
        raise ValidationError(f"Поле «{field_label}» должно быть в формате ЧЧ:ММ.")
    hour, minute = int(m.group(1)), int(m.group(2))
    if hour > 23 or minute > 59:
        raise ValidationError(f"Некорректное время в поле «{field_label}».")
    return dt.time(hour, minute)


def parse_date_field(raw: str, label: str) -> dt.date:
    """Строгий разбор обязательного поля даты."""
    try:
        parsed = parse_date_optional(raw)
    except ValueError as exc:
        raise ValidationError(f"Некорректная дата в поле «{label}».") from exc
    if parsed is None:
        raise ValidationError(f"Некорректная дата в поле «{label}».")
    return parsed


def parse_fps_times(
    duty_date: dt.date,
    start_hhmm: str,
    end_hhmm: str | None,
    end_date_raw: str | None = None,
) -> tuple[dt.datetime, dt.datetime | None]:
    """Преобразует ЧЧ:ММ в полные дату и время в пределах дежурных суток (09:00–09:00)."""
    t_start = _parse_hhmm(start_hhmm, "Время начала")
    if t_start < dt.time(9, 0):
        started_at = dt.datetime.combine(duty_date + dt.timedelta(days=1), t_start)
    else:
        started_at = dt.datetime.combine(duty_date, t_start)

    end_clean = (end_hhmm or "").strip()
    if not end_clean:
        return started_at, None

    t_end = _parse_hhmm(end_clean, "Время окончания")
    day_end = dt.datetime.combine(duty_date + dt.timedelta(days=1), dt.time(9, 0))
    end_date_str = (end_date_raw or "").strip()
    if end_date_str:
        end_d = parse_date_field(end_date_str, "Дата возврата")
        ended_at = dt.datetime.combine(end_d, t_end)
    elif t_end == dt.time(9, 0):
        ended_at = day_end
    elif t_end < dt.time(9, 0):
        ended_at = dt.datetime.combine(duty_date + dt.timedelta(days=1), t_end)
    else:
        ended_at = dt.datetime.combine(duty_date, t_end)

    if ended_at <= started_at:
        raise ValidationError(
            "Время окончания должно быть позже начала в пределах суток (09:00–09:00). "
            "После смены караула закройте запись в 09:00 и заведите новую с 09:00."
        )
    if ended_at > day_end:
        raise ValidationError("Время окончания не может выходить за 09:00 следующих суток.")
    return started_at, ended_at


def parse_mileage(raw: Any, *, required: bool) -> Decimal | None:
    """Разбирает пробег (км), отвергая NaN, бесконечности и значения вне [0, 100 000]."""
    s = str(raw if raw is not None else "").strip().replace(",", ".")
    if not s:
        if required:
            raise ValidationError("При закрытии выезда укажите пробег (км).")
        return None
    try:
        val = float(s)
    except ValueError as exc:
        raise ValidationError("Поле «Пробег (км)» должно быть числом.") from exc
    if not math.isfinite(val):
        raise ValidationError("Поле «Пробег (км)» должно быть конечным числом.")
    if val < 0 or val > 100_000:
        raise ValidationError("Поле «Пробег (км)» должно быть от 0 до 100 000.")
    return Decimal(f"{round(val, 1):.1f}")


def fps_minutes(
    duty_date: dt.date,
    started_at: dt.datetime,
    ended_at: dt.datetime | None,
    now_msk: dt.datetime,
) -> int:
    """Считает полные минуты выезда не позднее границы дежурных суток (09:00) и текущего момента."""
    limit = dt.datetime.combine(duty_date + dt.timedelta(days=1), dt.time(9))
    now_naive = now_msk.replace(tzinfo=None)
    end = min(limit, now_naive, ended_at) if ended_at else min(limit, now_naive)
    return max(0, int((end - started_at).total_seconds() // 60))


def format_duration_ru(minutes: int) -> str:
    """Форматирует длительность в минутах на русском («2 ч 15 м»)."""
    hours, mins = divmod(minutes, 60)
    if hours and mins:
        return f"{hours} ч {mins} м"
    if hours:
        return f"{hours} ч"
    return f"{mins} м"


def format_type_breakdown(type_counts: Counter[str]) -> str:
    """Форматирует разбивку по типам техники («АЦ: 3, АЛ-30: 1»)."""
    if not type_counts:
        return "—"
    parts = [
        f"{code}: {cnt}" for code, cnt in sorted(type_counts.items(), key=lambda x: (-x[1], x[0]))
    ]
    return ", ".join(parts)


def external_grouping_key(
    external_unit_id: int | None, external_label: str
) -> tuple[int | None, str]:
    """Единый ключ группировки сторонних частей ФПС (регистронезависимый для ручного ввода)."""
    clean = (external_label or "").strip()
    if external_unit_id is not None:
        return (external_unit_id, clean)
    return (None, clean.casefold())


def aggregate_fps_records(
    records: list[dict[str, Any]],
    pso_sort: dict[int, tuple[int, int]],
    psch_sort: dict[int, tuple[int, int]],
) -> dict[str, Any]:
    """Единая агрегация записей ФПС по подразделениям и федеральным частям для UI и Excel."""
    unit_stats: dict[tuple[int, int], dict[str, Any]] = {}
    ext_stats: dict[tuple[int | None, str], dict[str, Any]] = {}

    total_cases = 0
    total_open = 0
    total_overdue_open = 0
    total_veh_mins = 0
    total_pers_mins = 0
    total_mileage_km = 0.0

    for rec in records:
        dur_mins = int(rec["dur_mins"])
        pers_mins = int(rec["pers_mins"])
        km = float(rec["mileage_km"] or 0.0)
        is_open = bool(rec["is_open"])
        eff_pso_id = int(rec["pso_id"] or 0)
        unit_id = int(rec["unit_id"])
        veh_code = str(rec["veh_code"])

        total_cases += 1
        if is_open:
            total_open += 1
            if rec.get("needs_return_time"):
                total_overdue_open += 1
        total_veh_mins += dur_mins
        total_pers_mins += pers_mins
        total_mileage_km += km

        u_bucket = unit_stats.setdefault(
            (eff_pso_id, unit_id),
            {
                "unit_id": unit_id,
                "pso_id": eff_pso_id,
                "pso_name": rec["pso_name"],
                "psch_name": rec["psch_name"],
                "cases": 0,
                "open_cases": 0,
                "veh_mins": 0,
                "pers_mins": 0,
                "mileage_km": 0.0,
                "types": Counter(),
            },
        )
        u_bucket["cases"] += 1
        u_bucket["open_cases"] += int(is_open)
        u_bucket["veh_mins"] += dur_mins
        u_bucket["pers_mins"] += pers_mins
        u_bucket["mileage_km"] += km
        u_bucket["types"][veh_code] += 1

        ext_label = str(rec["external_label"])
        ext_key = external_grouping_key(rec.get("external_unit_id"), ext_label)
        e_bucket = ext_stats.setdefault(
            ext_key,
            {
                "external_label": ext_label,
                "district": rec.get("external_district", ""),
                "cases": 0,
                "open_cases": 0,
                "veh_mins": 0,
                "pers_mins": 0,
                "mileage_km": 0.0,
                "types": Counter(),
            },
        )
        e_bucket["cases"] += 1
        e_bucket["open_cases"] += int(is_open)
        e_bucket["veh_mins"] += dur_mins
        e_bucket["pers_mins"] += pers_mins
        e_bucket["mileage_km"] += km
        e_bucket["types"][veh_code] += 1

    by_pso_groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for b in unit_stats.values():
        by_pso_groups[b["pso_id"]].append(b)

    return {
        "total_cases": total_cases,
        "total_open": total_open,
        "total_overdue_open": total_overdue_open,
        "total_veh_mins": total_veh_mins,
        "total_pers_mins": total_pers_mins,
        "total_mileage_km": total_mileage_km,
        "unit_stats": unit_stats,
        "by_pso_groups": by_pso_groups,
        "ext_stats": ext_stats,
        "pso_sort": pso_sort,
        "psch_sort": psch_sort,
    }
