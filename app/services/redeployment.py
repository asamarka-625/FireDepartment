"""Сервис передислокации (временной передачи и возврата) техники между ПСЧ."""

import datetime as dt

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.database import write_lock
from app.core.security import can_cancel_redeployment, can_redeploy_between
from app.domain.enums import (
    ACTIVE_COMBAT_STATUSES,
    REDEPLOY_ALLOWED_STATUSES,
    RedeploymentDirection,
    RedeploymentStatus,
    UnitType,
    VehicleStatus,
)
from app.domain.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.models import (
    DailyReport,
    DailyReportVehicle,
    Redeployment,
    Unit,
    User,
    Vehicle,
)
from app.services.duty import (
    ensure_duty_day_initialized,
    get_current_duty_date,
    get_now_msk,
)
from app.services.fleet import _rows_from_snapshot, _vehicle_to_row
from app.services.reports.history import (
    _upsert_snapshot_vehicle,
    record_report_revision,
)


def _reset_vehicle_crew_on_transfer(v: Vehicle) -> None:
    """Передача и возврат техники выполняются без личного состава (Включено/ВП -> Резерв 0/0)."""
    if v.status in ACTIVE_COMBAT_STATUSES:
        v.status = VehicleStatus.RESERVE
    v.crew_count = 0
    v.gdzs_count = 0
    v.crew_leader = "-"
    v.vp_source_vehicle_id = None


def _record_transfer_revisions(
    db: Session, reports: tuple[DailyReport | None, ...], user: User
) -> None:
    db.flush()
    for report in reports:
        if report and report.is_submitted:
            # Связь могла загрузиться до передачи. Для версии журнала перечитываем строки
            # обновлённого суточного снимка, включая удаление принятой машины при возврате.
            db.expire(report, ["vehicles"])
            working, outgoing = _rows_from_snapshot(report)
            record_report_revision(
                db,
                report,
                working,
                outgoing,
                user,
                get_now_msk().replace(tzinfo=None),
                "REDEPLOYMENT_AUTO",
            )


def check_transfer_links(db: Session, vehicle: Vehicle) -> None:
    """Запрещает передачу или возврат техники при активных связях ВП."""
    dependent = db.scalar(
        select(Vehicle.id)
        .where(Vehicle.is_active.is_(True), Vehicle.vp_source_vehicle_id == vehicle.id)
        .limit(1)
    )
    if vehicle.vp_source_vehicle_id is not None or dependent is not None:
        raise ValidationError("Сначала снимите связи ВП и подайте изменения в записке.")


def create_redeployment(
    db: Session,
    vehicle_id: int,
    to_unit_id: int,
    end_duty_date: dt.date | None,
    user: User,
) -> Redeployment:
    """Оформляет временную передачу техники из штатной ПСЧ в принимающую ПСЧ."""
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)

    home_id = db.scalar(select(Vehicle.home_unit_id).where(Vehicle.id == vehicle_id))
    if home_id is None:
        raise NotFoundError("Машина не найдена")
    with write_lock(db, [home_id, to_unit_id]):
        if cur_date != get_current_duty_date():
            raise ConflictError("Сменились дежурные сутки. Обновите страницу.")
        vehicle = db.scalars(
            select(Vehicle)
            .options(joinedload(Vehicle.vehicle_type))
            .where(Vehicle.id == vehicle_id, Vehicle.is_active.is_(True))
        ).first()
        if not vehicle:
            raise NotFoundError("Машина не найдена")

        if vehicle.home_unit_id != home_id:
            raise ConflictError("Штатная часть изменилась. Обновите страницу.")
        from_unit = db.get(Unit, vehicle.home_unit_id)
        to_unit = db.get(Unit, to_unit_id)
        if not from_unit or not from_unit.is_active:
            raise ValidationError("Штатная ПСЧ отключена")
        if not to_unit or to_unit.unit_type != UnitType.PSCH or not to_unit.is_active:
            raise ValidationError("Некорректная принимающая ПСЧ")
        if not can_redeploy_between(user, from_unit, to_unit):
            raise ForbiddenError("Можно передавать технику только в части своего ПСО")
        if to_unit.id == vehicle.home_unit_id:
            raise ValidationError("Нельзя передать машину в её же часть")

        check_transfer_links(db, vehicle)
        if vehicle.status not in REDEPLOY_ALLOWED_STATUSES:
            raise ValidationError(
                f"Передача запрещена для статуса «{vehicle.status}» (только «Включено» и «Резерв»)."
            )

        existing = db.scalars(
            select(Redeployment).where(
                Redeployment.vehicle_id == vehicle_id,
                Redeployment.status == RedeploymentStatus.ACTIVE,
            )
        ).first()
        if existing:
            raise ValidationError("Машина уже передана в другую часть.")

        if end_duty_date is not None and end_duty_date < cur_date:
            raise ValidationError("Дата возврата не может быть раньше текущих суток")

        try:
            _reset_vehicle_crew_on_transfer(vehicle)
            now_naive = get_now_msk().replace(tzinfo=None)
            red = Redeployment(
                vehicle_id=vehicle.id,
                from_unit_id=vehicle.home_unit_id,
                to_unit_id=to_unit.id,
                start_duty_date=cur_date,
                end_duty_date=end_duty_date,
                status=RedeploymentStatus.ACTIVE,
                created_by=user.id,
                created_at=now_naive,
            )
            db.add(red)
            db.flush()

            src_report = db.scalars(
                select(DailyReport).where(
                    DailyReport.unit_id == from_unit.id,
                    DailyReport.duty_date == cur_date,
                )
            ).first()
            if src_report and src_report.is_submitted:
                src_report.needs_resubmit = True
                _upsert_snapshot_vehicle(
                    db,
                    src_report,
                    _vehicle_to_row(vehicle, RedeploymentDirection.OUTGOING, to_unit.code, red),
                )

            dst_report = db.scalars(
                select(DailyReport).where(
                    DailyReport.unit_id == to_unit.id, DailyReport.duty_date == cur_date
                )
            ).first()
            if dst_report and dst_report.is_submitted:
                dst_report.needs_resubmit = True
                _upsert_snapshot_vehicle(
                    db,
                    dst_report,
                    _vehicle_to_row(vehicle, RedeploymentDirection.INCOMING, from_unit.code, red),
                )

            _record_transfer_revisions(db, (src_report, dst_report), user)
            db.commit()
            db.refresh(red)
            return red
        except IntegrityError as exc:
            db.rollback()
            raise ValidationError("Машина уже передана в другую часть.") from exc
        except Exception:
            db.rollback()
            raise


def cancel_redeployment(db: Session, redeployment_id: int, user: User) -> Redeployment:
    """Досрочно возвращает временно переданную технику в штатную ПСЧ."""
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)

    route = db.execute(
        select(Redeployment.from_unit_id, Redeployment.to_unit_id).where(
            Redeployment.id == redeployment_id
        )
    ).first()
    if not route:
        raise NotFoundError("Передача не найдена")
    with write_lock(db, [int(route[0]), int(route[1])]):
        if cur_date != get_current_duty_date():
            raise ConflictError("Сменились дежурные сутки. Обновите страницу.")
        red = db.get(Redeployment, redeployment_id)
        if not red or red.status != RedeploymentStatus.ACTIVE:
            raise NotFoundError("Активная передача техники не найдена")

        from_unit = db.get(Unit, red.from_unit_id)
        to_unit = db.get(Unit, red.to_unit_id)
        if not from_unit or not to_unit or not can_cancel_redeployment(user, from_unit, to_unit):
            raise ForbiddenError("Нет прав на возврат этой техники")

        try:
            red.status = RedeploymentStatus.CANCELLED
            red.closed_by = user.id
            red.closed_at = get_now_msk().replace(tzinfo=None)

            vehicle = db.scalars(
                select(Vehicle)
                .options(joinedload(Vehicle.vehicle_type))
                .where(Vehicle.id == red.vehicle_id)
            ).first()
            if vehicle is not None:
                check_transfer_links(db, vehicle)
                _reset_vehicle_crew_on_transfer(vehicle)

            dst_report = db.scalars(
                select(DailyReport).where(
                    DailyReport.unit_id == red.to_unit_id,
                    DailyReport.duty_date == cur_date,
                )
            ).first()
            if dst_report and dst_report.is_submitted:
                dst_report.needs_resubmit = True
                db.execute(
                    delete(DailyReportVehicle).where(
                        DailyReportVehicle.daily_report_id == dst_report.id,
                        DailyReportVehicle.vehicle_id == red.vehicle_id,
                    )
                )

            src_report = db.scalars(
                select(DailyReport).where(
                    DailyReport.unit_id == red.from_unit_id,
                    DailyReport.duty_date == cur_date,
                )
            ).first()
            if src_report and src_report.is_submitted and vehicle is not None:
                src_report.needs_resubmit = True
                _upsert_snapshot_vehicle(
                    db,
                    src_report,
                    _vehicle_to_row(vehicle, RedeploymentDirection.NONE, "", None),
                )

            _record_transfer_revisions(db, (src_report, dst_report), user)
            db.commit()
            db.refresh(red)
            return red
        except Exception:
            db.rollback()
            raise
