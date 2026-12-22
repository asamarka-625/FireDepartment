"""Сборка отвязанного представления формы ПСЧ и выделение реально изменённых полей."""

import datetime as dt
from dataclasses import replace
from typing import Any

from app.domain.enums import (
    FIRE_CATEGORIES,
    VEHICLE_STATUSES,
    RedeploymentDirection,
    VehicleStatus,
)
from app.domain.vehicles import normalize_multiline_text
from app.models import DailyReport
from app.schemas.report import (
    INT32_MAX,
    REPORT_COMBAT_ROLE_FIELDS,
    REPORT_EXT_INT_FIELDS,
    SIZOD_EQUIP_FIELDS,
    VEHICLE_EQUIP_FIELDS,
    FleetVehicleRow,
    FormValidationError,
    ReportFormView,
    parse_date_optional,
)


def _safe_nonneg_int(raw: Any, fallback: int) -> int:
    if raw is None or str(raw).strip() == "":
        return 0
    try:
        val = int(str(raw).strip())
        return val if 0 <= val <= INT32_MAX else fallback
    except ValueError:
        return fallback


def _safe_optional_date(raw: Any, fallback: dt.date | None) -> dt.date | None:
    try:
        return parse_date_optional(raw)
    except ValueError:
        return fallback


def report_to_form_view(report: DailyReport) -> ReportFormView:
    """Создаёт типизированную отвязанную копию шапки записки."""
    return ReportFormView(
        id=report.id,
        unit_id=report.unit_id,
        pso_unit_id=report.pso_unit_id,
        duty_date=report.duty_date,
        is_submitted=report.is_submitted,
        submitted_at=report.submitted_at,
        updated_at=report.updated_at,
        submitted_by=report.submitted_by,
        needs_resubmit=report.needs_resubmit,
        report_number=report.report_number,
        report_time_label=report.report_time_label,
        guard_number=report.guard_number,
        approver_title=report.approver_title,
        approver_fio=report.approver_fio,
        responsible_officer=report.responsible_officer,
        guard_chief_fio=report.guard_chief_fio,
        dispatcher_fio=report.dispatcher_fio,
        staff_authorized=report.staff_authorized,
        staff_listed=report.staff_listed,
        staff_present_regular=report.staff_present_regular,
        attached_nk=report.attached_nk,
        attached_disp=report.attached_disp,
        attached_ko=report.attached_ko,
        attached_drivers=report.attached_drivers,
        attached_firefighters=report.attached_firefighters,
        nk_status=report.nk_status,
        dispatchers_count=report.dispatchers_count,
        ko_count=report.ko_count,
        drivers_count=report.drivers_count,
        firefighters_count=report.firefighters_count,
        use_combat_roles=bool(getattr(report, "use_combat_roles", False)),
        combat_ko_count=int(getattr(report, "combat_ko_count", 0) or 0),
        combat_drivers_count=int(getattr(report, "combat_drivers_count", 0) or 0),
        combat_firefighters_count=int(getattr(report, "combat_firefighters_count", 0) or 0),
        absent_vacation=report.absent_vacation,
        absent_sick=report.absent_sick,
        absent_trip=report.absent_trip,
        absent_other=report.absent_other,
        foam_stock_liters=report.foam_stock_liters,
        operational_car_until=report.operational_car_until,
        use_extended_fields=report.use_extended_fields,
    )


def apply_form_overrides(
    report: DailyReport,
    working: list[FleetVehicleRow],
    form_data: dict[str, Any],
    skip_vids: set[int] | None = None,
    skip_report: bool = False,
) -> tuple[ReportFormView, list[FleetVehicleRow]]:
    """Строит отвязанные от БД копии формы и строк для повторного показа ввода при ошибке/конфликте."""
    rep_view = report_to_form_view(report)

    if not skip_report:
        if "use_extended_fields_present" in form_data or "use_extended_fields" in form_data:
            rep_view.use_extended_fields = str(
                form_data.get("use_extended_fields", "")
            ).strip().lower() in ("1", "true", "on")
        for key in ("approver_title", "approver_fio"):
            if key in form_data:
                setattr(rep_view, key, str(form_data[key]).strip())
        if "responsible_officer" in form_data:
            rep_view.responsible_officer = normalize_multiline_text(
                form_data["responsible_officer"]
            )
        if "guard_chief_fio" in form_data:
            rep_view.guard_chief_fio = str(form_data.get("guard_chief_fio") or "").strip()
        if "dispatcher_fio" in form_data:
            rep_view.dispatcher_fio = str(form_data.get("dispatcher_fio") or "").strip()
        if "operational_car_until" in form_data:
            rep_view.operational_car_until = str(
                form_data.get("operational_car_until") or ""
            ).strip()[:64]
        for field in ("staff_authorized", "staff_listed", "staff_present_regular"):
            if field in form_data:
                setattr(
                    rep_view,
                    field,
                    _safe_nonneg_int(form_data.get(field), getattr(rep_view, field)),
                )

        if rep_view.use_extended_fields:
            if "report_number" in form_data:
                r_num = _safe_nonneg_int(form_data.get("report_number"), rep_view.report_number)
                rep_view.report_number = r_num if r_num >= 1 else rep_view.report_number
            if "nk_status" in form_data:
                nk_val = str(form_data.get("nk_status") or "").strip().upper()[:8]
                if nk_val:
                    rep_view.nk_status = nk_val
            for field in REPORT_EXT_INT_FIELDS:
                if field in form_data:
                    setattr(
                        rep_view,
                        field,
                        _safe_nonneg_int(form_data.get(field), getattr(rep_view, field)),
                    )
            if "use_combat_roles_present" in form_data or "use_combat_roles" in form_data:
                rep_view.use_combat_roles = str(
                    form_data.get("use_combat_roles", "")
                ).strip().lower() in ("1", "true", "on")
            if rep_view.use_combat_roles:
                for field in REPORT_COMBAT_ROLE_FIELDS:
                    if field in form_data:
                        setattr(
                            rep_view,
                            field,
                            _safe_nonneg_int(form_data.get(field), getattr(rep_view, field)),
                        )

    skip_set = skip_vids or set()
    working_view: list[FleetVehicleRow] = []
    temp_rows: list[FleetVehicleRow] = []
    for r in working:
        if r.vehicle_id in skip_set:
            temp_rows.append(replace(r))
            continue
        p = f"v_{r.vehicle_id}_"
        has_any_veh_field = any(k.startswith(p) for k in form_data)
        if not has_any_veh_field:
            temp_rows.append(replace(r))
            continue

        st = str(form_data.get(p + "status", r.status)).strip()
        if st not in VEHICLE_STATUSES:
            st = r.status

        raw_ord = str(form_data.get(p + "dispatch_order", "")).strip()
        if r.has_dispatch_order and p + "dispatch_order" in form_data:
            ord_val = (
                _safe_nonneg_int(raw_ord, r.effective_dispatch_order or 0) if raw_ord else None
            )
            if ord_val == 0:
                ord_val = None
        else:
            ord_val = r.effective_dispatch_order

        if p + "vp_source_vehicle_id" in form_data:
            raw_vp = str(form_data.get(p + "vp_source_vehicle_id", "")).strip()
            vp_id = int(raw_vp) if (st == VehicleStatus.VP and raw_vp.isdigit()) else None
        else:
            vp_id = r.vp_source_vehicle_id if st == VehicleStatus.VP else None

        kw: dict[str, Any] = {
            "status": st,
            "crew_leader": (str(form_data.get(p + "crew_leader", r.crew_leader)).strip() or "-")
            if (p + "crew_leader") in form_data
            else r.crew_leader,
            "crew_count": _safe_nonneg_int(form_data.get(p + "crew_count"), r.crew_count)
            if (p + "crew_count") in form_data
            else r.crew_count,
            "gdzs_count": (
                (
                    _safe_nonneg_int(form_data.get(p + "gdzs_count"), r.gdzs_count)
                    if (p + "gdzs_count") in form_data
                    else r.gdzs_count
                )
                if r.category in FIRE_CATEGORIES
                else 0
            ),
            "vp_source_vehicle_id": vp_id,
            "comment_reason": (str(form_data.get(p + "comment_reason", "")).strip() or None)
            if (p + "comment_reason") in form_data
            else r.comment_reason,
            "comment_date": _safe_optional_date(form_data.get(p + "comment_date"), r.comment_date)
            if (p + "comment_date") in form_data
            else r.comment_date,
            "repair_expected_end_date": _safe_optional_date(
                form_data.get(p + "repair_expected_end_date"),
                r.repair_expected_end_date,
            )
            if (p + "repair_expected_end_date") in form_data
            else r.repair_expected_end_date,
        }
        if r.redeployment_direction == RedeploymentDirection.INCOMING:
            kw["assigned_dispatch_order"] = ord_val
        else:
            kw["dispatch_order"] = ord_val

        if rep_view.use_extended_fields and r.category in FIRE_CATEGORIES:
            for eq_field in VEHICLE_EQUIP_FIELDS:
                if (
                    r.redeployment_direction == RedeploymentDirection.INCOMING
                    and eq_field not in SIZOD_EQUIP_FIELDS
                ):
                    continue
                if (p + eq_field) in form_data:
                    kw[eq_field] = _safe_nonneg_int(
                        form_data.get(p + eq_field), getattr(r, eq_field)
                    )

        temp_rows.append(replace(r, **kw))

    by_id = {row.vehicle_id: row for row in temp_rows}
    for row in temp_rows:
        if row.status == VehicleStatus.VP and row.vp_source_vehicle_id in by_id:
            row.vp_source_short_label = by_id[row.vp_source_vehicle_id].display_code
        elif row.status != VehicleStatus.VP:
            row.vp_source_short_label = ""
        working_view.append(row)

    return rep_view, working_view


def extract_rollover_carry_form(
    prev_report: DailyReport | None,
    prev_fleet: list[FleetVehicleRow],
    form_data: dict[str, Any],
) -> dict[str, Any]:
    """Оставляет при переносе через 09:00 только поля, реально изменённые пользователем.

    Поля, совпавшие со вчерашней запиской и вчерашним состоянием техники, отбрасываются,
    чтобы не затирать ФИО и численность заступившего нового караула.
    """
    carry: dict[str, Any] = {}
    if prev_report is None:
        return carry

    str_fields = (
        ("guard_chief_fio", lambda v: str(v or "").strip().upper()),
        ("dispatcher_fio", lambda v: str(v or "").strip().upper()),
        ("operational_car_until", lambda v: str(v or "").strip()),
        ("nk_status", lambda v: str(v or "").strip().upper()),
    )
    for key, norm in str_fields:
        if key in form_data:
            if norm(form_data.get(key)) != norm(getattr(prev_report, key, "")):
                carry[key] = form_data[key]

    int_fields = (
        "staff_authorized",
        "staff_listed",
        "staff_present_regular",
        *REPORT_EXT_INT_FIELDS,
        *REPORT_COMBAT_ROLE_FIELDS,
    )
    for key in int_fields:
        if key in form_data:
            old_val = int(getattr(prev_report, key, 0) or 0)
            new_val = _safe_nonneg_int(form_data.get(key), old_val)
            if new_val != old_val:
                carry[key] = form_data[key]

    if "use_extended_fields" in form_data or "use_extended_fields_present" in form_data:
        new_ext = str(form_data.get("use_extended_fields", "")).strip().lower() in (
            "1",
            "true",
            "on",
        )
        if new_ext != bool(prev_report.use_extended_fields):
            carry["use_extended_fields_present"] = "1"
            carry["use_extended_fields"] = "1" if new_ext else "0"

    if "use_combat_roles" in form_data or "use_combat_roles_present" in form_data:
        new_cb = str(form_data.get("use_combat_roles", "")).strip().lower() in (
            "1",
            "true",
            "on",
        )
        if new_cb != bool(getattr(prev_report, "use_combat_roles", False)):
            carry["use_combat_roles_present"] = "1"
            carry["use_combat_roles"] = "1" if new_cb else "0"

    prev_by_id = {r.vehicle_id: r for r in prev_fleet}
    for vid, r in prev_by_id.items():
        p = f"v_{vid}_"
        if p + "status" in form_data:
            new_st = str(form_data.get(p + "status", "")).strip()
            if new_st != r.status:
                carry[p + "status"] = form_data[p + "status"]
        if p + "dispatch_order" in form_data:
            old_ord = str(r.effective_dispatch_order or "")
            new_ord = str(form_data.get(p + "dispatch_order", "")).strip()
            if new_ord != old_ord:
                carry[p + "dispatch_order"] = form_data[p + "dispatch_order"]
        if p + "crew_leader" in form_data:
            old_l = (r.crew_leader or "").strip().upper()
            new_l = (str(form_data.get(p + "crew_leader", "")).strip() or "-").upper()
            if new_l != old_l:
                carry[p + "crew_leader"] = form_data[p + "crew_leader"]
        for num_f in ("crew_count", "gdzs_count", *VEHICLE_EQUIP_FIELDS):
            if p + num_f in form_data:
                old_v = int(getattr(r, num_f, 0) or 0)
                new_v = _safe_nonneg_int(form_data.get(p + num_f), old_v)
                if new_v != old_v:
                    carry[p + num_f] = form_data[p + num_f]
        if p + "comment_reason" in form_data:
            old_r = (r.comment_reason or "").strip()
            new_r = str(form_data.get(p + "comment_reason", "")).strip()
            if new_r != old_r:
                carry[p + "comment_reason"] = form_data[p + "comment_reason"]
        if p + "comment_date" in form_data:
            old_d = r.comment_date.isoformat() if r.comment_date else ""
            new_d = str(form_data.get(p + "comment_date", "")).strip()
            if new_d != old_d:
                carry[p + "comment_date"] = form_data[p + "comment_date"]
        if p + "repair_expected_end_date" in form_data:
            old_ed = r.repair_expected_end_date.isoformat() if r.repair_expected_end_date else ""
            new_ed = str(form_data.get(p + "repair_expected_end_date", "")).strip()
            if new_ed != old_ed:
                carry[p + "repair_expected_end_date"] = form_data[p + "repair_expected_end_date"]
        if p + "vp_source_vehicle_id" in form_data:
            old_vp = str(r.vp_source_vehicle_id or "")
            new_vp = str(form_data.get(p + "vp_source_vehicle_id", "")).strip()
            if new_vp != old_vp:
                carry[p + "vp_source_vehicle_id"] = form_data[p + "vp_source_vehicle_id"]

    return carry


def _parse_int(val: Any, field_name: str, minimum: int = 0, error_vid: int | None = None) -> int:
    if val is None or str(val).strip() == "":
        return 0
    try:
        num = int(str(val).strip())
    except ValueError as exc:
        raise FormValidationError(
            f"Поле «{field_name}» должно быть целым числом", error_vid=error_vid
        ) from exc
    if num < minimum:
        raise FormValidationError(
            f"Поле «{field_name}» не может быть меньше {minimum}", error_vid=error_vid
        )
    if num > INT32_MAX:
        raise FormValidationError(
            f"Поле «{field_name}» превышает допустимое значение", error_vid=error_vid
        )
    return num


def _parse_date_input(raw: str | None, error_vid: int | None = None) -> dt.date | None:
    try:
        return parse_date_optional(raw)
    except ValueError as exc:
        raise FormValidationError(str(exc), error_vid=error_vid) from exc
