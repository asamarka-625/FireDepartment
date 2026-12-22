"""Чистые правила статусов техники, семейств, экипажей и ходов выезда."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from app.domain.enums import (
    ACTIVE_COMBAT_STATUSES,
    FIRE_CATEGORIES,
    RESERVE_STATUSES,
    VehicleStatus,
)

_HIGH_LADDER_RE = re.compile(r"АЛ[- ]?(\d+)")


def normalize_multiline_text(raw: str | None) -> str:
    """Нормализует многострочное текстовое поле, убирая пустые строки и лишние пробелы."""
    lines = [
        line.strip()
        for line in str(raw or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ]
    return "\n".join(line for line in lines if line)


def normalize_status(status: str | None) -> str:
    """Сводит 9 статусов строевой записки к 4 каноническим группам."""
    if not status:
        return "other"
    if status in ACTIVE_COMBAT_STATUSES:
        return "combat"
    if status in RESERVE_STATUSES:
        return "reserve"
    if status == VehicleStatus.REPAIR:
        return "repair"
    return "other"


def is_combat_fire_vehicle(row: Any) -> bool:
    """Машина основной или специальной группы, включённая в боевой расчёт с экипажем."""
    return row.status == VehicleStatus.INCLUDED and row.category in FIRE_CATEGORIES


def is_active_fire_vehicle(row: Any) -> bool:
    """Машина основной или специальной группы в боевом расчёте (Включено или ВП)."""
    return row.status in ACTIVE_COMBAT_STATUSES and row.category in FIRE_CATEGORIES


def sum_combat_crew_and_gdzs(rows: Iterable[Any]) -> tuple[int, int]:
    """Суммирует экипаж и ГДЗС строго по включённой пожарной технике (без АШ/ОМ)."""
    crew = 0
    gdzs = 0
    for r in rows:
        if is_combat_fire_vehicle(r):
            crew += r.crew_count
            gdzs += r.gdzs_count
    return crew, gdzs


def sum_all_included_crew(rows: Iterable[Any]) -> int:
    """Суммирует личный состав по всей включённой технике (включая вспомогательную АШ/ОМ)."""
    return sum(r.crew_count for r in rows if r.status == VehicleStatus.INCLUDED)


def is_ac_family(family_code: str | None, short_label: str | None = None) -> bool:
    """Проверяет принадлежность типа техники к семейству автоцистерн (АЦ)."""
    fam = (family_code or "").strip().upper()
    if fam:
        return fam == "АЦ"
    short = (short_label or "").strip().upper()
    return short.split("-", 1)[0] == "АЦ"


def is_high_ladder(short_label: str | None) -> bool:
    """Проверяет, относится ли автолестница к высотным АЛ > 30 м."""
    match = _HIGH_LADDER_RE.match((short_label or "").strip().upper())
    return bool(match and int(match.group(1)) > 30)


def aerial_family(family_code: str | None, short_code: str | None) -> str:
    """Возвращает укрупнённое семейство высотной техники (АЛ, АКП и т.д.)."""
    fam = (family_code or "").strip()
    if fam:
        return fam
    code = str(short_code or "")
    prefix = code.split("-", 1)[0]
    return prefix if prefix in ("АЛ", "АКП") else code


def _has_leader_value(leader: str) -> bool:
    return leader.strip() not in ("", "-", "—", "–")


def crew_blocking_error(
    status: str,
    category: str,
    crew: int,
    gdzs: int,
    leader: str,
    has_vp_source: bool = True,
) -> str | None:
    """Жёсткие ошибки строки техники, не допускающие отправку строевой."""
    has_leader = _has_leader_value(leader)
    if min(crew, gdzs) < 0 or gdzs > crew:
        return "ГДЗС должно быть от нуля до численности экипажа."
    if status == VehicleStatus.VP:
        if has_leader or crew or gdzs:
            return "В статусе «ВП» уберите старшего и отдельный экипаж."
        if not has_vp_source:
            return "Для статуса «ВП» выберите машину расчёта (донора)."
        return None
    if status == VehicleStatus.INCLUDED:
        if crew == 0 and has_leader:
            return "При нулевом экипаже старший на машине не указывается."
        if category in FIRE_CATEGORIES and crew == 0:
            return "Для включённой пожарной машины укажите экипаж."
    return None


def crew_error(
    status: str,
    category: str,
    crew: int,
    gdzs: int,
    leader: str,
    has_vp_source: bool = True,
) -> str | None:
    """Полная проверка строки техники (жёсткие ошибки + мягкие предупреждения)."""
    blocking = crew_blocking_error(
        status, category, crew, gdzs, leader, has_vp_source=has_vp_source
    )
    if blocking:
        return blocking
    has_leader = _has_leader_value(leader)
    if status not in ACTIVE_COMBAT_STATUSES:
        if has_leader or crew or gdzs:
            return f"В статусе «{status}» уберите старшего и отдельный экипаж."
    return None
