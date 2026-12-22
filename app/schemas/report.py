"""Типизированные схемы данных (dataclass) для форм строевой записки, парка и ПСО."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from app.domain.enums import FIRE_CATEGORIES, VehicleStatus
from app.domain.exceptions import ConflictError, ValidationError
from app.domain.fps import parse_date_optional
from app.domain.personnel import attached_total_for_report
from app.domain.vehicles import is_ac_family

INT32_MAX = 2_147_483_647
MAX_FORM_BODY_BYTES = 2_000_000

SNAPSHOT_VEHICLE_FIELDS: tuple[str, ...] = (
    "home_unit_id",
    "effective_unit_id",
    "redeployment_direction",
    "redeployment_peer_code",
    "redeployment_start_date",
    "vehicle_type_id",
    "full_type_label",
    "short_label",
    "category",
    "family_code",
    "kind",
    "is_aerial",
    "show_in_excel_summary",
    "has_dispatch_order",
    "type_sort_order",
    "dispatch_order",
    "assigned_dispatch_order",
    "model",
    "plate_number",
    "status",
    "crew_leader",
    "crew_count",
    "gdzs_count",
    "vp_source_short_label",
    "comment_reason",
    "comment_date",
    "repair_expected_end_date",
    "sizod_air_count",
    "sizod_air_reserve_count",
    "sizod_oxygen_count",
    "sizod_oxygen_reserve_count",
    "gasi_count",
    "motopump_count",
    "suit_l1_count",
    "suit_task_count",
    "suit_tok_count",
    "suit_hydro_count",
    "foam_liters",
)

REPORT_EXT_INT_LABELS: tuple[tuple[str, str], ...] = (
    ("attached_nk", "Приком. НК"),
    ("attached_disp", "Приком. Диспетчер"),
    ("attached_ko", "Приком. КО"),
    ("attached_drivers", "Приком. Водители"),
    ("attached_firefighters", "Приком. Пожарные"),
    ("dispatchers_count", "Диспетчер"),
    ("ko_count", "КО"),
    ("drivers_count", "Водители"),
    ("firefighters_count", "Пожарные"),
    ("absent_vacation", "Отпуск"),
    ("absent_sick", "По болезни"),
    ("absent_trip", "Командировка"),
    ("absent_other", "Прочее"),
    ("foam_stock_liters", "Пенообразователь на складе"),
)

REPORT_EXT_INT_FIELDS: tuple[str, ...] = tuple(k for k, _ in REPORT_EXT_INT_LABELS)

REPORT_COMBAT_ROLE_LABELS: tuple[tuple[str, str], ...] = (
    ("combat_ko_count", "КО (в боевом расчёте)"),
    ("combat_drivers_count", "Водители (в боевом расчёте)"),
    ("combat_firefighters_count", "Пожарные (в боевом расчёте)"),
)
REPORT_COMBAT_ROLE_FIELDS: tuple[str, ...] = tuple(k for k, _ in REPORT_COMBAT_ROLE_LABELS)

SIZOD_EQUIP_FIELDS: frozenset[str] = frozenset(
    {
        "sizod_air_count",
        "sizod_air_reserve_count",
        "sizod_oxygen_count",
        "sizod_oxygen_reserve_count",
    }
)

VEHICLE_EQUIP_LABELS: tuple[tuple[str, str], ...] = (
    ("sizod_air_count", "СИЗОД возд. (расч.)"),
    ("sizod_air_reserve_count", "СИЗОД возд. (рез.)"),
    ("sizod_oxygen_count", "СИЗОД кисл. (расч.)"),
    ("sizod_oxygen_reserve_count", "СИЗОД кисл. (рез.)"),
    ("gasi_count", "ГАСИ"),
    ("motopump_count", "Мотопомпа"),
    ("suit_l1_count", "Л-1"),
    ("suit_task_count", "ТАСК"),
    ("suit_tok_count", "ТОК"),
    ("suit_hydro_count", "Гидрокостюмы"),
    ("foam_liters", "Пенообразователь (л)"),
)

VEHICLE_EQUIP_FIELDS: tuple[str, ...] = tuple(k for k, _ in VEHICLE_EQUIP_LABELS)


class FormValidationError(ValidationError):
    """Ошибка валидации формы строевой записки ПСЧ с привязкой к проблемным машинам."""

    def __init__(
        self,
        detail: str,
        error_vid: int | None = None,
        status_code: int = 400,
        errors: list[str] | None = None,
        error_vids: set[int] | None = None,
    ):
        super().__init__(detail, status_code=status_code)
        self.error_vid = error_vid
        self.errors = list(errors) if errors is not None else [detail]
        self.error_vids = (
            set(error_vids)
            if error_vids is not None
            else ({error_vid} if error_vid is not None else set())
        )


class FormConflictError(ConflictError):
    """Конфликт конкурентного редактирования формы строевой записки ПСЧ (HTTP 409)."""

    def __init__(
        self,
        detail: str,
        conflict_details: list[str],
        arrived_vids: set[int],
        changed_vids: set[int],
        report_changed: bool,
        status_code: int = 409,
    ):
        super().__init__(detail, status_code=status_code)
        self.conflict_details = conflict_details
        self.arrived_vids = arrived_vids
        self.changed_vids = changed_vids
        self.report_changed = report_changed


@dataclass
class ReportFormView:
    """Отвязанная от ORM-сессии копия шапки строевой записки для рендера формы."""

    id: int | None
    unit_id: int
    pso_unit_id: int | None
    duty_date: dt.date
    is_submitted: bool
    submitted_at: dt.datetime | None
    updated_at: dt.datetime | None
    submitted_by: int | None
    needs_resubmit: bool
    report_number: int
    report_time_label: str
    guard_number: int
    approver_title: str
    approver_fio: str
    responsible_officer: str | None
    guard_chief_fio: str
    dispatcher_fio: str
    staff_authorized: int
    staff_listed: int
    staff_present_regular: int
    attached_nk: int
    attached_disp: int
    attached_ko: int
    attached_drivers: int
    attached_firefighters: int
    nk_status: str
    dispatchers_count: int
    ko_count: int
    drivers_count: int
    firefighters_count: int
    use_combat_roles: bool
    combat_ko_count: int
    combat_drivers_count: int
    combat_firefighters_count: int
    absent_vacation: int
    absent_sick: int
    absent_trip: int
    absent_other: int
    foam_stock_liters: int
    operational_car_until: str
    use_extended_fields: bool

    @property
    def attached_total(self) -> int:
        return attached_total_for_report(self)


@dataclass
class PsoMetaFormView:
    """Отвязанная от ORM-сессии копия реквизитов ПСО для рендера формы при ошибке/конфликте."""

    pso_unit_id: int
    duty_date: dt.date
    responsible_officer: str
    od_pus: str
    pso_approver_title: str
    pso_approver_fio: str
    sign_psch_id: int | None


@dataclass
class FleetVehicleRow:
    """Строка парка техники ПСЧ для экрана, валидации, снимков и выгрузок."""

    vehicle_id: int
    home_unit_id: int
    effective_unit_id: int
    redeployment_id: int | None
    redeployment_direction: str  # NONE | INCOMING | OUTGOING
    redeployment_peer_code: str
    redeployment_start_date: dt.date | None
    redeployment_end_date: dt.date | None
    vehicle_type_id: int
    full_type_label: str
    short_label: str
    category: str
    show_in_excel_summary: bool
    has_dispatch_order: bool
    type_sort_order: int
    dispatch_order: int | None
    assigned_dispatch_order: int | None
    model: str
    plate_number: str
    status: str
    crew_leader: str
    crew_count: int
    gdzs_count: int
    vp_source_vehicle_id: int | None
    vp_source_short_label: str
    comment_reason: str | None
    comment_date: dt.date | None
    sizod_air_count: int
    sizod_oxygen_count: int
    gasi_count: int
    motopump_count: int
    suit_l1_count: int
    suit_task_count: int
    suit_tok_count: int
    suit_hydro_count: int
    foam_liters: int
    sizod_air_reserve_count: int = 0
    sizod_oxygen_reserve_count: int = 0
    repair_expected_end_date: dt.date | None = None
    family_code: str = ""
    kind: str = "SPECIAL"
    is_aerial: bool = False

    @property
    def effective_dispatch_order(self) -> int | None:
        if self.redeployment_direction == "INCOMING":
            return self.assigned_dispatch_order
        return self.dispatch_order

    @property
    def display_code(self) -> str:
        order = self.effective_dispatch_order
        if self.has_dispatch_order and order is not None:
            return f"{self.short_label}-{order}"
        return self.short_label

    @property
    def has_leftover_crew(self) -> bool:
        return self.status != VehicleStatus.INCLUDED and (
            self.crew_count > 0 or self.gdzs_count > 0
        )


__all__ = [
    "FIRE_CATEGORIES",
    "INT32_MAX",
    "MAX_FORM_BODY_BYTES",
    "REPORT_COMBAT_ROLE_FIELDS",
    "REPORT_COMBAT_ROLE_LABELS",
    "REPORT_EXT_INT_FIELDS",
    "REPORT_EXT_INT_LABELS",
    "SIZOD_EQUIP_FIELDS",
    "SNAPSHOT_VEHICLE_FIELDS",
    "VEHICLE_EQUIP_FIELDS",
    "VEHICLE_EQUIP_LABELS",
    "FleetVehicleRow",
    "FormConflictError",
    "FormValidationError",
    "PsoMetaFormView",
    "ReportFormView",
    "is_ac_family",
    "parse_date_optional",
]
