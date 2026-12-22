"""Чистый расчёт личного состава, парсинг НК и проверка балансов караула."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from app.domain.enums import VehicleStatus
from app.domain.vehicles import (
    crew_error,
    is_combat_fire_vehicle,
    sum_all_included_crew,
    sum_combat_crew_and_gdzs,
)

MAX_NK_COUNT = 5


@dataclass
class BalanceSummary:
    """Итоги проверки балансов личного состава, экипажей и оснащения ПСЧ."""

    absent_total: int = 0
    listed_calc: int = 0
    listed_diff: int = 0
    nk_num: int = 0
    roles_sum: int = 0
    roles_diff: int = 0
    combat_crew_total: int = 0
    combat_gdzs_total: int = 0
    warnings: list[str] = field(default_factory=list)

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_nk(value: str) -> tuple[int, str]:
    """Разбирает поле НК: целое число 0..MAX_NK_COUNT либо текстовый код (КОМ, УЧ и т.п.)."""
    raw = (value or "").strip()
    if raw.isascii() and raw.isdigit():
        num = int(raw)
        if 0 <= num <= MAX_NK_COUNT:
            return num, ""
    return 0, raw


def attached_total_for_report(report: Any) -> int:
    """Суммирует прикомандированных по актуальным должностям (без устаревшего мастера ГДЗС)."""
    return (
        int(getattr(report, "attached_nk", 0) or 0)
        + int(getattr(report, "attached_disp", 0) or 0)
        + int(getattr(report, "attached_ko", 0) or 0)
        + int(getattr(report, "attached_drivers", 0) or 0)
        + int(getattr(report, "attached_firefighters", 0) or 0)
    )


def effective_staff_present(report: Any) -> int:
    """Фактическая численность налицо (с учётом прикомандированных в расширенной форме)."""
    return int(report.staff_present_regular) + (
        attached_total_for_report(report) if getattr(report, "use_extended_fields", False) else 0
    )


def compute_balances(report: Any, working_fleet: list[Any]) -> BalanceSummary:
    """Проверяет балансы штата, списка, должностей, экипажей и СИЗОД по записке ПСЧ."""
    use_ext = bool(getattr(report, "use_extended_fields", True))

    # Боевой расчёт (для Word/ОМиП — только MAIN и SPECIAL в статусе Включено)
    combat_crew_total, combat_gdzs_total = sum_combat_crew_and_gdzs(working_fleet)
    # Проверка превышения численности учитывает людей и на вспомогательной технике (АШ/ОМ)
    all_included_crew = sum_all_included_crew(working_fleet)

    warnings: list[str] = []
    for row in working_fleet:
        problem = crew_error(
            row.status,
            row.category,
            row.crew_count,
            row.gdzs_count,
            row.crew_leader,
            has_vp_source=(row.vp_source_vehicle_id is not None),
        )
        if problem:
            warnings.append(f"{row.display_code}: {problem}")
        if row.status == VehicleStatus.REPAIR:
            reason_clean = (row.comment_reason or "").strip()
            if not row.comment_date or reason_clean in ("", "-", "—", "–"):
                warnings.append(f"{row.display_code}: для статуса «Ремонт» укажите дату и причину.")
        if use_ext and is_combat_fire_vehicle(row):
            sizod_calc = row.sizod_air_count + row.sizod_oxygen_count
            sizod_res = row.sizod_air_reserve_count + row.sizod_oxygen_reserve_count
            if row.gdzs_count > sizod_calc:
                warnings.append(
                    f"{row.display_code}: аппаратов СИЗОД в расчёте ({sizod_calc}) "
                    f"меньше численности ГДЗС ({row.gdzs_count})."
                )
            if row.gdzs_count >= 1 and sizod_res == 0:
                warnings.append(f"{row.display_code}: не указан резервный СИЗОД на машине.")

    if report.staff_authorized > 0 and report.staff_listed > report.staff_authorized:
        warnings.append(
            f"По списку ({report.staff_listed}) больше, чем по штату ({report.staff_authorized})."
        )

    if not use_ext:
        if report.staff_listed > 0 and report.staff_present_regular > report.staff_listed:
            warnings.append(
                f"Налицо ({report.staff_present_regular}) больше, чем по списку ({report.staff_listed})."
            )
        if all_included_crew > report.staff_present_regular:
            warnings.append(
                f"На машинах ({all_included_crew} чел.) больше, чем налицо ({report.staff_present_regular} чел.)."
            )
        return BalanceSummary(
            listed_calc=report.staff_present_regular,
            combat_crew_total=combat_crew_total,
            combat_gdzs_total=combat_gdzs_total,
            warnings=warnings,
        )

    absent_total = (
        report.absent_vacation + report.absent_sick + report.absent_trip + report.absent_other
    )
    listed_calc = report.staff_present_regular + absent_total
    listed_diff = report.staff_listed - listed_calc

    nk_num, _ = parse_nk(report.nk_status)
    roles_sum = (
        nk_num
        + report.dispatchers_count
        + report.ko_count
        + report.drivers_count
        + report.firefighters_count
    )
    roles_diff = report.staff_present_regular - roles_sum

    if listed_diff != 0:
        warnings.append(
            f"По списку {report.staff_listed}, налицо {report.staff_present_regular} "
            f"+ отсутствуют {absent_total} (расх. {abs(listed_diff)})."
        )
    if roles_diff != 0:
        warnings.append(
            f"Налицо {report.staff_present_regular}, по должностям {roles_sum} "
            f"(расх. {abs(roles_diff)})."
        )

    if getattr(report, "use_combat_roles", False):
        for c_val, tot_val, lbl in (
            (
                getattr(report, "combat_ko_count", 0),
                report.ko_count + report.attached_ko,
                "КО",
            ),
            (
                getattr(report, "combat_drivers_count", 0),
                report.drivers_count + report.attached_drivers,
                "Водители",
            ),
            (
                getattr(report, "combat_firefighters_count", 0),
                report.firefighters_count + report.attached_firefighters,
                "Пожарные",
            ),
        ):
            if c_val > tot_val:
                warnings.append(
                    f"«{lbl} в боевом расчёте» ({c_val}) больше, чем всего по должности ({tot_val})."
                )
        combat_roles_sum = (
            int(getattr(report, "combat_ko_count", 0) or 0)
            + int(getattr(report, "combat_drivers_count", 0) or 0)
            + int(getattr(report, "combat_firefighters_count", 0) or 0)
        )
        if combat_roles_sum > combat_crew_total:
            warnings.append(
                f"По должностям в боевом расчёте ({combat_roles_sum} чел.) больше, "
                f"чем всего в боевом расчёте ({combat_crew_total} чел.)."
            )

    att_total = attached_total_for_report(report)
    max_combat = max(
        0,
        report.staff_present_regular + att_total - report.dispatchers_count - report.attached_disp,
    )
    if all_included_crew > max_combat:
        warnings.append(
            f"На машинах ({all_included_crew} чел.) больше, чем налицо без диспетчеров ({max_combat} чел.)."
        )

    return BalanceSummary(
        absent_total=absent_total,
        listed_calc=listed_calc,
        listed_diff=listed_diff,
        nk_num=nk_num,
        roles_sum=roles_sum,
        roles_diff=roles_diff,
        combat_crew_total=combat_crew_total,
        combat_gdzs_total=combat_gdzs_total,
        warnings=warnings,
    )
