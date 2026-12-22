"""Сервис перехода дежурных суток (09:00 МСК), инициализации черновиков и очистки устаревших записей."""

import datetime as dt

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import write_lock
from app.domain.duty import (
    GUARD_EPOCH_DATE,
    MONTHS_GENITIVE,
    MSK,
    day_of_year,
    format_date_genitive_ru,
    format_date_ru,
    get_current_duty_date,
    get_duty_date_for_dt,
    get_now_msk,
    guard_number_for_date,
    repair_days,
)
from app.domain.enums import (
    ACTIVE_COMBAT_STATUSES,
    RedeploymentStatus,
    UnitType,
    VehicleStatus,
)
from app.domain.exceptions import ValidationError
from app.models import (
    DailyReport,
    PsoDailyMeta,
    Redeployment,
    ReportDraft,
    Unit,
    Vehicle,
)
from app.models.org import LoginAttempt, UserSession
from app.models.report import DutyRollover

__all__ = [
    "GUARD_EPOCH_DATE",
    "MONTHS_GENITIVE",
    "MSK",
    "build_empty_psch_report",
    "day_of_year",
    "ensure_duty_day_initialized",
    "format_date_genitive_ru",
    "format_date_ru",
    "get_current_duty_date",
    "get_duty_date_for_dt",
    "get_now_msk",
    "guard_number_for_date",
    "psch_responsible_officer",
    "repair_days",
]


def _is_expired_redeployment(red: Redeployment, duty_date: dt.date) -> bool:
    expired_no_end = red.end_duty_date is None and red.start_duty_date < duty_date
    expired_with_end = red.end_duty_date is not None and red.end_duty_date < duty_date
    return expired_no_end or expired_with_end


def build_empty_psch_report(psch: Unit, duty_date: dt.date) -> DailyReport:
    """Создаёт пустой черновик суточной строевой записки ПСЧ с реквизитами из справочника."""
    return DailyReport(
        unit_id=psch.id,
        pso_unit_id=psch.parent_id,
        duty_date=duty_date,
        is_submitted=False,
        needs_resubmit=False,
        report_number=day_of_year(duty_date),
        report_time_label="09:00",
        guard_number=guard_number_for_date(duty_date),
        guard_chief_fio="",
        dispatcher_fio="",
        staff_authorized=0,
        staff_listed=0,
        staff_present_regular=0,
        attached_nk=0,
        attached_disp=0,
        attached_ko=0,
        attached_drivers=0,
        attached_firefighters=0,
        nk_status="1",
        dispatchers_count=0,
        ko_count=0,
        drivers_count=0,
        firefighters_count=0,
        use_combat_roles=False,
        combat_ko_count=0,
        combat_drivers_count=0,
        combat_firefighters_count=0,
        absent_vacation=0,
        absent_sick=0,
        absent_trip=0,
        absent_other=0,
        foam_stock_liters=0,
        operational_car_until="",
        use_extended_fields=False,
        unit_code=psch.code,
        unit_full_name=psch.name,
        unit_short_name=psch.short_name,
        unit_pps_name=psch.pps_name,
        approver_title=psch.approver_title,
        approver_fio=psch.approver_fio,
        chief_title=psch.chief_title,
        chief_fio=psch.chief_fio,
    )


def psch_responsible_officer(db: Session, report: DailyReport) -> str:
    """До первой подачи ПСЧ возвращает сведения об ответственном из ПСО за те же сутки."""
    if report.responsible_officer is not None:
        return report.responsible_officer
    if not report.pso_unit_id:
        return ""
    officer = db.scalar(
        select(PsoDailyMeta.responsible_officer).where(
            PsoDailyMeta.pso_unit_id == report.pso_unit_id,
            PsoDailyMeta.duty_date == report.duty_date,
        )
    )
    if officer is not None:
        return officer
    pso = db.get(Unit, report.pso_unit_id)
    return f"{pso.approver_title} {pso.approver_fio}".strip() if pso else ""


def _load_latest_reports_batch(
    db: Session,
    unit_ids: list[int],
    duty_date: dt.date,
    *,
    guard_number: int | None = None,
    only_submitted: bool = True,
) -> dict[int, DailyReport]:
    """Пакетно выбирает последнюю записку до duty_date для каждой части через DISTINCT ON."""
    if not unit_ids:
        return {}
    q = (
        select(DailyReport)
        .distinct(DailyReport.unit_id)
        .where(
            DailyReport.unit_id.in_(unit_ids),
            DailyReport.duty_date < duty_date,
        )
    )
    if only_submitted:
        q = q.where(DailyReport.is_submitted.is_(True))
    if guard_number is not None:
        q = q.where(DailyReport.guard_number == guard_number)
    q = q.order_by(DailyReport.unit_id, DailyReport.duty_date.desc())
    return {r.unit_id: r for r in db.scalars(q).all()}


def _build_psch_draft_from_sources(
    psch: Unit,
    duty_date: dt.date,
    next_guard: int,
    prev: DailyReport | None,
    same_guard: DailyReport | None,
) -> DailyReport:
    if prev is None:
        return build_empty_psch_report(psch, duty_date)
    # Состав привязан к караулу, а запас пены и режим формы — к части.
    # Если караул заступает впервые, фамилии предыдущей смены переносить нельзя.
    src = same_guard
    return DailyReport(
        unit_id=psch.id,
        pso_unit_id=psch.parent_id,
        duty_date=duty_date,
        is_submitted=False,
        needs_resubmit=False,
        report_number=day_of_year(duty_date),
        report_time_label="09:00",
        guard_number=next_guard,
        guard_chief_fio=src.guard_chief_fio if src else "",
        dispatcher_fio=src.dispatcher_fio if src else "",
        staff_authorized=src.staff_authorized if src else prev.staff_authorized,
        staff_listed=src.staff_listed if src else 0,
        staff_present_regular=src.staff_present_regular if src else 0,
        attached_nk=src.attached_nk if src else 0,
        attached_disp=src.attached_disp if src else 0,
        attached_ko=src.attached_ko if src else 0,
        attached_drivers=src.attached_drivers if src else 0,
        attached_firefighters=src.attached_firefighters if src else 0,
        nk_status=src.nk_status if src else "1",
        dispatchers_count=src.dispatchers_count if src else 0,
        ko_count=src.ko_count if src else 0,
        drivers_count=src.drivers_count if src else 0,
        firefighters_count=src.firefighters_count if src else 0,
        use_combat_roles=bool(src.use_combat_roles) if src else False,
        combat_ko_count=src.combat_ko_count if src else 0,
        combat_drivers_count=src.combat_drivers_count if src else 0,
        combat_firefighters_count=src.combat_firefighters_count if src else 0,
        absent_vacation=src.absent_vacation if src else 0,
        absent_sick=src.absent_sick if src else 0,
        absent_trip=src.absent_trip if src else 0,
        absent_other=src.absent_other if src else 0,
        foam_stock_liters=prev.foam_stock_liters,
        operational_car_until=prev.operational_car_until,
        use_extended_fields=prev.use_extended_fields,
        unit_code=psch.code,
        unit_full_name=psch.name,
        unit_short_name=psch.short_name,
        unit_pps_name=psch.pps_name,
        approver_title=psch.approver_title,
        approver_fio=psch.approver_fio,
        chief_title=psch.chief_title,
        chief_fio=psch.chief_fio,
    )


def _build_psch_draft(db: Session, psch: Unit, duty_date: dt.date) -> DailyReport:
    """Строит черновик записки ПСЧ из последней поданной записки (с fallback на неподанную)."""
    next_guard = guard_number_for_date(duty_date)
    prev_sub = _load_latest_reports_batch(db, [psch.id], duty_date, only_submitted=True)
    if psch.id in prev_sub:
        same_sub = _load_latest_reports_batch(
            db, [psch.id], duty_date, guard_number=next_guard, only_submitted=True
        )
        return _build_psch_draft_from_sources(
            psch, duty_date, next_guard, prev_sub[psch.id], same_sub.get(psch.id)
        )
    # Fallback на неподанную только если у части вообще нет ни одной поданной записки
    prev_any = _load_latest_reports_batch(db, [psch.id], duty_date, only_submitted=False)
    if psch.id in prev_any:
        same_any = _load_latest_reports_batch(
            db, [psch.id], duty_date, guard_number=next_guard, only_submitted=False
        )
        return _build_psch_draft_from_sources(
            psch, duty_date, next_guard, prev_any[psch.id], same_any.get(psch.id)
        )
    return build_empty_psch_report(psch, duty_date)


def _build_pso_meta_draft_from_prev(
    pso: Unit, duty_date: dt.date, prev_m: PsoDailyMeta | None
) -> PsoDailyMeta:
    if prev_m is not None:
        return PsoDailyMeta(
            pso_unit_id=pso.id,
            duty_date=duty_date,
            responsible_officer=prev_m.responsible_officer,
            od_pus=prev_m.od_pus,
            pso_short_name=pso.short_name,
            pso_approver_title=pso.approver_title,
            pso_approver_fio=pso.approver_fio,
            sign_psch_id=prev_m.sign_psch_id or pso.head_psch_id,
        )
    resp = f"{pso.approver_title} {pso.approver_fio}".strip()
    return PsoDailyMeta(
        pso_unit_id=pso.id,
        duty_date=duty_date,
        responsible_officer=resp,
        od_pus="ОД ПУС",
        pso_short_name=pso.short_name,
        pso_approver_title=pso.approver_title,
        pso_approver_fio=pso.approver_fio,
        sign_psch_id=pso.head_psch_id,
    )


def _build_pso_meta_draft(db: Session, pso: Unit, duty_date: dt.date) -> PsoDailyMeta:
    """Строит черновик суточных реквизитов ПСО из последней предыдущей записи."""
    prev_m = db.scalars(
        select(PsoDailyMeta)
        .where(PsoDailyMeta.pso_unit_id == pso.id, PsoDailyMeta.duty_date < duty_date)
        .order_by(PsoDailyMeta.duty_date.desc())
        .limit(1)
    ).first()
    return _build_pso_meta_draft_from_prev(pso, duty_date, prev_m)


def ensure_duty_day_initialized(
    db: Session,
    target_duty_date: dt.date | None = None,
    now: dt.datetime | None = None,
) -> dt.date:
    """Закрывает истекшие передислокации и пакетно создаёт черновики суток при переходе 09:00."""
    now_msk = get_now_msk(now)
    current_date = get_duty_date_for_dt(now_msk)
    duty_date = target_duty_date or current_date

    if duty_date > current_date:
        raise ValidationError("Нельзя инициализировать будущие дежурные сутки.")

    # Быстрый путь: 1 запрос по PK вместо 6 табличных выборок на каждый HTTP GET
    if db.get(DutyRollover, duty_date) is not None:
        return duty_date

    now_naive = now_msk.replace(tzinfo=None)
    now_utc = dt.datetime.now(dt.UTC)

    for attempt in range(2):
        with write_lock(db):
            # Между первой проверкой и захватом блокировки сутки мог открыть планировщик.
            if db.get(DutyRollover, duty_date) is not None:
                return duty_date

            late = now_msk.date() != duty_date or now_msk.hour != 9 or now_msk.minute >= 5
            cur_redeploys = db.scalars(
                select(Redeployment).where(Redeployment.status == RedeploymentStatus.ACTIVE)
            ).all()
            for red in cur_redeploys:
                if _is_expired_redeployment(red, duty_date):
                    red.status = RedeploymentStatus.CLOSED
                    red.closed_at = now_naive
                    for dep in db.scalars(
                        select(Vehicle).where(Vehicle.vp_source_vehicle_id == red.vehicle_id)
                    ).all():
                        dep.vp_source_vehicle_id = None
                    veh = db.get(Vehicle, red.vehicle_id)
                    if veh is not None:
                        if veh.status in ACTIVE_COMBAT_STATUSES:
                            veh.status = VehicleStatus.RESERVE
                        veh.crew_count = 0
                        veh.gdzs_count = 0
                        veh.crew_leader = "-"
                        veh.vp_source_vehicle_id = None

            cur_pschs = db.scalars(
                select(Unit)
                .where(
                    Unit.unit_type == UnitType.PSCH,
                    Unit.is_active.is_(True),
                    Unit.participates_in_report.is_(True),
                )
                .order_by(Unit.sort_order, Unit.id)
            ).all()
            cur_rep_ids = set(
                db.scalars(
                    select(DailyReport.unit_id).where(DailyReport.duty_date == duty_date)
                ).all()
            )
            missing_pschs = [u for u in cur_pschs if u.id not in cur_rep_ids]
            if missing_pschs:
                missing_ids = [u.id for u in missing_pschs]
                next_guard = guard_number_for_date(duty_date)
                prev_sub = _load_latest_reports_batch(
                    db, missing_ids, duty_date, only_submitted=True
                )
                same_sub = _load_latest_reports_batch(
                    db,
                    list(prev_sub.keys()),
                    duty_date,
                    guard_number=next_guard,
                    only_submitted=True,
                )
                # Fallback на неподанные только для частей, у которых ещё не было подач
                no_sub_ids = [uid for uid in missing_ids if uid not in prev_sub]
                prev_any = _load_latest_reports_batch(
                    db, no_sub_ids, duty_date, only_submitted=False
                )
                same_any = _load_latest_reports_batch(
                    db,
                    list(prev_any.keys()),
                    duty_date,
                    guard_number=next_guard,
                    only_submitted=False,
                )
                for psch in missing_pschs:
                    if psch.id in prev_sub:
                        draft = _build_psch_draft_from_sources(
                            psch,
                            duty_date,
                            next_guard,
                            prev_sub[psch.id],
                            same_sub.get(psch.id),
                        )
                    else:
                        draft = _build_psch_draft_from_sources(
                            psch,
                            duty_date,
                            next_guard,
                            prev_any.get(psch.id),
                            same_any.get(psch.id),
                        )
                    if attempt == 0:
                        db.add(draft)
                    else:
                        try:
                            with db.begin_nested():
                                db.add(draft)
                                db.flush()
                        except IntegrityError:
                            pass

            cur_psos = db.scalars(
                select(Unit)
                .where(Unit.unit_type == UnitType.PSO, Unit.is_active.is_(True))
                .order_by(Unit.sort_order, Unit.id)
            ).all()
            cur_meta_ids = set(
                db.scalars(
                    select(PsoDailyMeta.pso_unit_id).where(PsoDailyMeta.duty_date == duty_date)
                ).all()
            )
            missing_psos = [u for u in cur_psos if u.id not in cur_meta_ids]
            if missing_psos:
                missing_pso_ids = [u.id for u in missing_psos]
                prev_metas = {
                    m.pso_unit_id: m
                    for m in db.scalars(
                        select(PsoDailyMeta)
                        .distinct(PsoDailyMeta.pso_unit_id)
                        .where(
                            PsoDailyMeta.pso_unit_id.in_(missing_pso_ids),
                            PsoDailyMeta.duty_date < duty_date,
                        )
                        .order_by(PsoDailyMeta.pso_unit_id, PsoDailyMeta.duty_date.desc())
                    ).all()
                }
                for pso in missing_psos:
                    meta = _build_pso_meta_draft_from_prev(pso, duty_date, prev_metas.get(pso.id))
                    if attempt == 0:
                        db.add(meta)
                    else:
                        try:
                            with db.begin_nested():
                                db.add(meta)
                                db.flush()
                        except IntegrityError:
                            pass

            db.add(DutyRollover(duty_date=duty_date, completed_at=now_utc, is_incomplete=late))
            db.execute(delete(ReportDraft).where(ReportDraft.duty_date < duty_date))
            db.execute(
                delete(LoginAttempt).where(LoginAttempt.created_at < now_utc - dt.timedelta(days=1))
            )
            db.execute(
                delete(UserSession).where(UserSession.expires_at < now_utc - dt.timedelta(days=30))
            )
            try:
                db.commit()
                break
            except IntegrityError:
                db.rollback()
                if attempt == 1:
                    raise

    return duty_date
