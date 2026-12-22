"""Чистый расчёт оснащения (СИЗОД, мотопомпы, ГАСИ, защитные костюмы, ПО) и Таблицы № 3."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any

from app.domain.enums import (
    FIRE_CATEGORIES,
    RESERVE_PLUS_TO1_STATUSES,
)
from app.domain.vehicles import (
    is_ac_family,
    is_active_fire_vehicle,
    is_combat_fire_vehicle,
)


@dataclass(frozen=True)
class EquipmentTotals:
    """Агрегированные показатели оснащения по пожарной технике подразделения."""

    sizod_air_calc: int = 0
    sizod_air_res: int = 0
    sizod_ox_calc: int = 0
    sizod_ox_res: int = 0
    motopump_calc: int = 0
    motopump_res: int = 0
    gasi_calc: int = 0
    gasi_res: int = 0
    l1_calc: int = 0
    task_calc: int = 0
    tok_calc: int = 0
    hydro_calc: int = 0
    foam_calc: int = 0
    foam_res: int = 0
    foam_stock: int = 0

    def __getitem__(self, key: str) -> int:
        return int(getattr(self, key))

    def to_dict(self) -> dict[str, int]:
        return asdict(self)


@dataclass(frozen=True)
class Table3Summary:
    """Готовые значения Таблицы № 3 Word для одной ПСЧ."""

    sizod_calc_str: str = "-"
    sizod_res_str: str = "-"
    motopump_calc: int = 0
    motopump_res: int = 0
    motopump_calc_str: str = "-"
    motopump_res_str: str = "-"
    gasi_calc_str: str = "-"
    gasi_res_str: str = "-"
    l1_calc: int = 0
    task_calc: int = 0
    tok_calc: int = 0
    hydro_calc: int = 0
    l1_str: str = "-"
    task_str: str = "-"
    tok_str: str = "-"
    hydro_str: str = "-"
    foam_calc_str: str = "-"
    foam_res_str: str = "-"

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_equipment_totals(
    report: Any,
    working_fleet: Iterable[Any],
) -> EquipmentTotals:
    """Единый расчёт оснащения, костюмов и пенообразователя для Word, НЦУКС и сводок.

    И «Расчёт», и «Резерв» СИЗОД суммируются строго по пожарным машинам (MAIN, SPECIAL)
    в статусе «Включено» (без ВП, где нет собственного экипажа и ГДЗС). Мотопомпы,
    ГАСИ, костюмы и ПО в расчёте учитываются по «Включено» и «ВП», а в резерве —
    по машинам в статусах Резерв* и ТО-1.
    """
    fleet = list(working_fleet)
    sizod_rows = [r for r in fleet if is_combat_fire_vehicle(r)]
    calc_rows = [r for r in fleet if is_active_fire_vehicle(r)]
    res_rows = [
        r for r in fleet if r.status in RESERVE_PLUS_TO1_STATUSES and r.category in FIRE_CATEGORIES
    ]
    return EquipmentTotals(
        sizod_air_calc=sum(r.sizod_air_count for r in sizod_rows),
        sizod_air_res=sum(r.sizod_air_reserve_count for r in sizod_rows),
        sizod_ox_calc=sum(r.sizod_oxygen_count for r in sizod_rows),
        sizod_ox_res=sum(r.sizod_oxygen_reserve_count for r in sizod_rows),
        motopump_calc=sum(r.motopump_count for r in calc_rows),
        motopump_res=sum(r.motopump_count for r in res_rows),
        gasi_calc=sum(r.gasi_count for r in calc_rows),
        gasi_res=sum(r.gasi_count for r in res_rows),
        l1_calc=sum(r.suit_l1_count for r in calc_rows),
        task_calc=sum(r.suit_task_count for r in calc_rows),
        tok_calc=sum(r.suit_tok_count for r in calc_rows),
        hydro_calc=sum(r.suit_hydro_count for r in calc_rows),
        foam_calc=sum(r.foam_liters for r in calc_rows),
        foam_res=sum(r.foam_liters for r in res_rows),
        foam_stock=int(getattr(report, "foam_stock_liters", 0) or 0),
    )


def _foam_sort_key(r: Any) -> tuple[int, int, int, int]:
    is_ac = 0 if is_ac_family(r.family_code, r.short_label) else 1
    order = r.effective_dispatch_order if r.effective_dispatch_order is not None else 999
    return (is_ac, order, r.type_sort_order, r.vehicle_id)


def compute_table3(report: Any, working_fleet: list[Any]) -> Table3Summary:
    """Автосборка показателей Таблицы № 3 Word по одной ПСЧ."""
    if not getattr(report, "use_extended_fields", True):
        return Table3Summary()

    eq = compute_equipment_totals(report, working_fleet)
    calc_rows = [r for r in working_fleet if is_active_fire_vehicle(r)]
    res_rows = [
        r
        for r in working_fleet
        if r.status in RESERVE_PLUS_TO1_STATUSES and r.category in FIRE_CATEGORIES
    ]

    has_oxygen = (eq.sizod_ox_calc + eq.sizod_ox_res) > 0

    def _fmt_sizod(air: int, ox: int) -> str:
        if has_oxygen:
            return f"{air}/{ox}"
        return str(air) if air > 0 else "-"

    calc_foam_vals = [
        str(r.foam_liters) for r in sorted(calc_rows, key=_foam_sort_key) if r.foam_liters > 0
    ]
    res_foam_vals = [
        str(r.foam_liters) for r in sorted(res_rows, key=_foam_sort_key) if r.foam_liters > 0
    ]
    if report.foam_stock_liters > 0:
        res_foam_vals.append(str(report.foam_stock_liters))

    return Table3Summary(
        sizod_calc_str=_fmt_sizod(eq.sizod_air_calc, eq.sizod_ox_calc),
        sizod_res_str=_fmt_sizod(eq.sizod_air_res, eq.sizod_ox_res),
        motopump_calc=eq.motopump_calc,
        motopump_res=eq.motopump_res,
        motopump_calc_str=str(eq.motopump_calc) if eq.motopump_calc > 0 else "-",
        motopump_res_str=str(eq.motopump_res) if eq.motopump_res > 0 else "-",
        gasi_calc_str=str(eq.gasi_calc) if eq.gasi_calc > 0 else "-",
        gasi_res_str=str(eq.gasi_res) if eq.gasi_res > 0 else "-",
        l1_calc=eq.l1_calc,
        task_calc=eq.task_calc,
        tok_calc=eq.tok_calc,
        hydro_calc=eq.hydro_calc,
        l1_str=str(eq.l1_calc) if eq.l1_calc > 0 else "-",
        task_str=str(eq.task_calc) if eq.task_calc > 0 else "-",
        tok_str=str(eq.tok_calc) if eq.tok_calc > 0 else "-",
        hydro_str=str(eq.hydro_calc) if eq.hydro_calc > 0 else "-",
        foam_calc_str="/".join(calc_foam_vals) if calc_foam_vals else "-",
        foam_res_str="/".join(res_foam_vals) if res_foam_vals else "-",
    )
