"""Транзакционная подача строевой записки ПСЧ."""

import datetime as dt
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from app.core.database import write_lock
from app.domain.enums import RedeploymentStatus, UnitType
from app.domain.exceptions import ForbiddenError, NotFoundError
from app.models import (
    DailyReport,
    Redeployment,
    ReportDraft,
    Unit,
    User,
    Vehicle,
)
from app.schemas.report import FormValidationError
from app.services.duty import (
    _build_psch_draft,
    build_empty_psch_report,
    ensure_duty_day_initialized,
    get_current_duty_date,
    get_now_msk,
    guard_number_for_date,
)
from app.services.fleet import compute_psch_state_hashes, get_unit_fleet
from app.services.reports.conflicts import check_psch_form_conflicts
from app.services.reports.history import record_report_revision, write_report_snapshot
from app.services.reports.validation import (
    validate_header_fields,
    validate_vehicle_rows,
)


def _apply_prepared_vehicles(
    db: Session,
    prepared_rows: list[dict[str, Any]],
    active_incoming: dict[int, Redeployment] | None = None,
) -> None:
    """Двухфазно обновляет ходы выезда и оперативные поля машин (единая логика для ПСЧ и ПСО)."""
    cleared_orders = False
    for item in prepared_rows:
        if not item["is_incoming"] and item["has_dispatch_order"]:
            v = item["vehicle"]
            if v.dispatch_order is not None and v.dispatch_order != item["order_val"]:
                v.dispatch_order = None
                cleared_orders = True
    if cleared_orders:
        # При обмене ходами 1 ↔ 2 сначала освобождаем оба номера в базе.
        # Промежуточный commit открыл бы другим запросам парк без назначенных ходов.
        db.flush()

    for item in prepared_rows:
        v = item["vehicle"]
        if item["is_incoming"] and active_incoming is not None:
            red = active_incoming.get(item["vid"])
            if red is not None:
                # Домашний ход остаётся за машиной до возврата. Временный действует лишь у получателя.
                red.assigned_dispatch_order = item["order_val"]
        elif item["has_dispatch_order"]:
            v.dispatch_order = item["order_val"]
        else:
            v.dispatch_order = None

        v.status = item["status"]
        v.crew_leader = item["crew_leader"]
        v.crew_count = item["crew_count"]
        v.gdzs_count = item["gdzs_count"]
        v.vp_source_vehicle_id = item["vp_source_vehicle_id"]
        v.comment_reason = item["comment_reason"]
        v.comment_date = item["comment_date"]
        v.repair_expected_end_date = item["repair_expected_end_date"]
        for eq_field, eq_val in item["equip_values"].items():
            setattr(v, eq_field, eq_val)


def submit_psch_report(
    db: Session,
    unit_id: int,
    duty_date: dt.date,
    form_data: dict[str, Any],
    user: User,
    *,
    session_hash: str | None = None,
) -> DailyReport:
    """Транзакционно сохраняет машины, оснащение, форму караула и перезаписывает снапшот суток."""
    cur_date = get_current_duty_date()
    if duty_date != cur_date:
        raise FormValidationError("Архивные сутки открыты только для просмотра.")

    ensure_duty_day_initialized(db, duty_date)

    with write_lock(db, [unit_id]):
        if duty_date != get_current_duty_date():
            raise FormValidationError("Сменились дежурные сутки. Проверьте дату записки.")
        psch = db.get(Unit, unit_id)
        if not psch:
            raise NotFoundError("Запись суток для ПСЧ не найдена")
        if not psch.is_active:
            raise ForbiddenError("Подразделение отключено")

        report = db.scalars(
            select(DailyReport).where(
                DailyReport.unit_id == unit_id, DailyReport.duty_date == duty_date
            )
        ).first()
        if report is None:
            report = _build_psch_draft(db, psch, duty_date)
            db.add(report)
            db.flush()

        working_fleet, outgoing_fleet = get_unit_fleet(
            db, unit_id, duty_date, cur_date, prefer_snapshot=False
        )
        cur_hashes = compute_psch_state_hashes(db, report, working_fleet, outgoing_fleet)
        check_psch_form_conflicts(db, working_fleet, outgoing_fleet, cur_hashes, form_data)

        working_ids = [r.vehicle_id for r in working_fleet]
        vehicles_map = (
            {
                v.id: v
                for v in db.scalars(
                    select(Vehicle)
                    .options(joinedload(Vehicle.vehicle_type))
                    .where(Vehicle.id.in_(working_ids))
                ).all()
            }
            if working_ids
            else {}
        )

        active_incoming = {
            r.vehicle_id: r
            for r in db.scalars(
                select(Redeployment).where(
                    Redeployment.to_unit_id == unit_id,
                    Redeployment.status == RedeploymentStatus.ACTIVE,
                )
            ).all()
        }

        if "use_extended_fields_present" in form_data or "use_extended_fields" in form_data:
            new_ext = str(form_data.get("use_extended_fields", "")).strip().lower() in (
                "1",
                "true",
                "on",
            )
        else:
            new_ext = bool(report.use_extended_fields)

        now_msk = get_now_msk()
        today_msk = now_msk.date()
        now_naive = now_msk.replace(tzinfo=None)
        errors: list[str] = []
        error_vids: set[int] = set()

        prepared_rows = validate_vehicle_rows(
            working_fleet,
            outgoing_fleet,
            vehicles_map,
            form_data,
            new_ext,
            today_msk,
            errors,
            error_vids,
        )
        header_data = validate_header_fields(report, form_data, new_ext, errors, error_vids)
        if errors:
            raise FormValidationError(
                errors[0],
                error_vid=next(iter(error_vids), None),
                errors=errors,
                error_vids=error_vids,
            )

        try:
            _apply_prepared_vehicles(db, prepared_rows, active_incoming=active_incoming)

            report.pso_unit_id = psch.parent_id
            report.unit_code = psch.code
            report.unit_full_name = psch.name
            report.unit_short_name = psch.short_name
            report.unit_pps_name = psch.pps_name
            report.approver_title = header_data["approver_title"]
            report.approver_fio = header_data["approver_fio"]
            report.responsible_officer = (
                header_data["responsible_officer"]
                if "responsible_officer" in form_data
                else cur_hashes["responsible_officer"]
            )
            report.chief_title = psch.chief_title
            report.chief_fio = psch.chief_fio
            report.use_extended_fields = new_ext
            report.guard_chief_fio = header_data["guard_chief_fio"]
            report.dispatcher_fio = header_data["dispatcher_fio"]
            report.operational_car_until = header_data["operational_car_until"]
            report.staff_authorized = header_data["staff_authorized"]
            report.staff_listed = header_data["staff_listed"]
            report.staff_present_regular = header_data["staff_present_regular"]

            report.guard_number = guard_number_for_date(duty_date)
            report.report_time_label = "09:00"
            if new_ext:
                report.report_number = header_data["report_number"]
                report.nk_status = header_data["nk_status"]
                for rep_field, rep_val in header_data["ext_ints"].items():
                    setattr(report, rep_field, rep_val)
                report.use_combat_roles = header_data["use_combat_roles"]
                for c_field, c_val in header_data["combat_ints"].items():
                    setattr(report, c_field, c_val)

            if not report.is_submitted:
                report.submitted_at = now_naive
            report.updated_at = now_naive
            report.is_submitted = True
            report.needs_resubmit = False
            report.submitted_by = user.id

            db.flush()
            snap_working, snap_outgoing = write_report_snapshot(db, report, duty_date)
            record_report_revision(db, report, snap_working, snap_outgoing, user, now_naive)
            db.execute(
                delete(ReportDraft).where(
                    ReportDraft.unit_id == unit_id,
                    ReportDraft.user_id == user.id,
                    ReportDraft.session_hash == (session_hash or ""),
                    ReportDraft.duty_date == duty_date,
                )
            )
            db.commit()
            db.refresh(report)
            return report
        except Exception:
            db.rollback()
            raise


def submit_pso_fleet_report(
    db: Session,
    pso_id: int,
    duty_date: dt.date,
    form_data: dict[str, Any],
    user: User,
) -> DailyReport:
    """Транзакционно сохраняет учёт техники, закреплённой напрямую за ПСО (без ЛС и оснащения)."""
    cur_date = get_current_duty_date()
    if duty_date != cur_date:
        raise FormValidationError("Архивные сутки открыты только для просмотра.")

    ensure_duty_day_initialized(db, duty_date)

    with write_lock(db, [pso_id]):
        if duty_date != get_current_duty_date():
            raise FormValidationError("Сменились дежурные сутки. Проверьте дату записки.")
        pso = db.get(Unit, pso_id)
        if not pso or pso.unit_type != UnitType.PSO:
            raise NotFoundError("ПСО не найдено")
        if not pso.is_active:
            raise ForbiddenError("Подразделение отключено")

        report = db.scalars(
            select(DailyReport).where(
                DailyReport.unit_id == pso_id, DailyReport.duty_date == duty_date
            )
        ).first()
        if report is None:
            report = build_empty_psch_report(pso, duty_date)
            report.pso_unit_id = pso.id
            db.add(report)
            db.flush()

        working_fleet, outgoing_fleet = get_unit_fleet(
            db, pso_id, duty_date, cur_date, prefer_snapshot=False
        )
        if not working_fleet:
            raise FormValidationError("У ПСО нет закреплённой техники.")

        cur_hashes = compute_psch_state_hashes(db, report, working_fleet, outgoing_fleet)
        check_psch_form_conflicts(db, working_fleet, outgoing_fleet, cur_hashes, form_data)

        working_ids = [r.vehicle_id for r in working_fleet]
        vehicles_map = {
            v.id: v
            for v in db.scalars(
                select(Vehicle)
                .options(joinedload(Vehicle.vehicle_type))
                .where(Vehicle.id.in_(working_ids))
            ).all()
        }

        now_msk = get_now_msk()
        today_msk = now_msk.date()
        now_naive = now_msk.replace(tzinfo=None)
        errors: list[str] = []
        error_vids: set[int] = set()

        prepared_rows = validate_vehicle_rows(
            working_fleet,
            outgoing_fleet,
            vehicles_map,
            form_data,
            False,
            today_msk,
            errors,
            error_vids,
        )
        if errors:
            raise FormValidationError(
                errors[0],
                error_vid=next(iter(error_vids), None),
                errors=errors,
                error_vids=error_vids,
            )

        try:
            _apply_prepared_vehicles(db, prepared_rows)

            report.pso_unit_id = pso.id
            report.unit_code = pso.code
            report.unit_full_name = pso.name
            report.unit_short_name = pso.short_name
            report.unit_pps_name = ""
            report.use_extended_fields = False
            report.guard_number = guard_number_for_date(duty_date)
            report.report_time_label = "09:00"
            if not report.is_submitted:
                report.submitted_at = now_naive
            report.updated_at = now_naive
            report.is_submitted = True
            report.needs_resubmit = False
            report.submitted_by = user.id

            db.flush()
            snap_working, snap_outgoing = write_report_snapshot(db, report, duty_date)
            record_report_revision(db, report, snap_working, snap_outgoing, user, now_naive)
            db.commit()
            db.refresh(report)
            return report
        except Exception:
            db.rollback()
            raise
