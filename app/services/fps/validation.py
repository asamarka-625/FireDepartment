"""Валидация записей привлечения в ФПС, проверка прав, передислокации и пересечений."""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import can_edit_psch
from app.domain.duty import get_duty_date_for_dt
from app.domain.enums import RedeploymentStatus, UnitType, UserRole
from app.domain.exceptions import ForbiddenError, ValidationError
from app.domain.fps import parse_date_field, parse_fps_times, parse_mileage
from app.models import ExternalUnit, FpsEngagement, Redeployment, Unit, User, Vehicle
from app.schemas.report import INT32_MAX
from app.services.duty import get_current_duty_date


class FpsValidationError(ValidationError):
    """Ошибка валидации записи привлечения в ФПС."""

    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(detail, status_code=status_code)


def _can_modify_fps_for_date(
    user: User,
    duty_date: dt.date,
    cur_date: dt.date,
    *,
    allow_close_open: bool = False,
) -> bool:
    """PSCH_DISPATCHER редактирует текущие сутки и может закрыть незакрытый прошлый выезд."""
    if user.role == UserRole.VIEWER:
        return False
    if duty_date < cur_date and user.role == UserRole.PSCH_DISPATCHER:
        return allow_close_open
    return True


def _is_vehicle_at_unit_on_date(
    db: Session,
    vehicle: Vehicle,
    unit_id: int,
    duty_date: dt.date,
    cur_date: dt.date,
) -> bool:
    """Проверяет, фактически ли машина находится в указанной ПСЧ на выбранные сутки."""
    if duty_date == cur_date:
        active_red = db.scalars(
            select(Redeployment).where(
                Redeployment.vehicle_id == vehicle.id,
                Redeployment.status == RedeploymentStatus.ACTIVE,
                Redeployment.start_duty_date <= duty_date,
            )
        ).first()
        if active_red is not None:
            return active_red.to_unit_id == unit_id
        return vehicle.home_unit_id == unit_id

    # Досрочный возврат (CANCELLED) завершает фактическую передачу. За предыдущие
    # дежурные сутки машина по-прежнему могла числиться у получателя.
    hist_red = db.scalars(
        select(Redeployment)
        .where(
            Redeployment.vehicle_id == vehicle.id,
            Redeployment.start_duty_date <= duty_date,
        )
        .order_by(Redeployment.id.desc())
    ).all()
    for r in hist_red:
        if r.end_duty_date is None or r.end_duty_date >= duty_date:
            if r.status == RedeploymentStatus.ACTIVE or (
                r.closed_at is None or get_duty_date_for_dt(r.closed_at) > duty_date
            ):
                return r.to_unit_id == unit_id
    return vehicle.home_unit_id == unit_id


def check_vehicle_overlap(
    db: Session,
    vehicle_id: int,
    duty_date: dt.date,
    started_at: dt.datetime,
    ended_at: dt.datetime | None,
    exclude_id: int | None = None,
) -> None:
    """Запрещает пересечения интервалов и создание выезда при незакрытом выезде за прошлые сутки."""
    prev_open_q = select(FpsEngagement).where(
        FpsEngagement.vehicle_id == vehicle_id,
        FpsEngagement.duty_date < duty_date,
        FpsEngagement.ended_at.is_(None),
        FpsEngagement.is_deleted.is_(False),
    )
    if exclude_id is not None:
        prev_open_q = prev_open_q.where(FpsEngagement.id != exclude_id)
    prev_open = db.scalars(prev_open_q.order_by(FpsEngagement.duty_date.desc()).limit(1)).first()
    if prev_open is not None:
        raise FpsValidationError(
            f"У машины есть незакрытое привлечение за прошлые сутки ({prev_open.duty_date:%d.%m.%Y}, "
            f"с {prev_open.started_at:%H:%M}). Сначала закройте предыдущий выезд."
        )

    q = select(FpsEngagement).where(
        FpsEngagement.vehicle_id == vehicle_id,
        FpsEngagement.duty_date == duty_date,
        FpsEngagement.is_deleted.is_(False),
    )
    if exclude_id is not None:
        q = q.where(FpsEngagement.id != exclude_id)
    others = db.scalars(q.order_by(FpsEngagement.started_at)).all()

    for other in others:
        if other.ended_at is None:
            raise FpsValidationError(
                f"У машины за {duty_date:%d.%m.%Y} уже есть незакрытое привлечение (с {other.started_at:%H:%M})."
            )
        if ended_at is None:
            if other.ended_at > started_at:
                raise FpsValidationError(
                    f"Время начала ({started_at:%H:%M}) пересекается с записью ({other.started_at:%H:%M}–{other.ended_at:%H:%M})."
                )
        elif started_at < other.ended_at and other.started_at < ended_at:
            raise FpsValidationError(
                f"Время ({started_at:%H:%M}–{ended_at:%H:%M}) пересекается с записью ({other.started_at:%H:%M}–{other.ended_at:%H:%M})."
            )


def _parse_int_field(raw: Any, label: str, minimum: int = 0) -> int:
    s = str(raw if raw is not None else "").strip()
    if not s:
        raise FpsValidationError(f"Заполните поле «{label}».")
    try:
        val = int(s)
    except ValueError as exc:
        raise FpsValidationError(f"Поле «{label}» должно быть целым числом.") from exc
    if val < minimum:
        raise FpsValidationError(f"Поле «{label}» не может быть меньше {minimum}.")
    if val > INT32_MAX:
        raise FpsValidationError(f"Поле «{label}» превышает допустимое значение.")
    return val


def _validate_and_resolve_payload(
    db: Session,
    user: User,
    payload: dict[str, Any],
    existing: FpsEngagement | None = None,
) -> dict[str, Any]:
    """Проверяет поля формы ФПС и возвращает разобранные сущности и значения."""
    cur_date = get_current_duty_date()
    try:
        duty_date = parse_date_field(str(payload.get("duty_date", "")), "Дата суток")
    except ValidationError as exc:
        raise FpsValidationError(exc.detail) from exc
    if duty_date > cur_date:
        raise FpsValidationError("Нельзя указывать будущие сутки.")

    psch_closing_past_open = (
        existing is not None
        and existing.ended_at is None
        and existing.duty_date < cur_date
        and user.role == UserRole.PSCH_DISPATCHER
    )
    if not _can_modify_fps_for_date(
        user, duty_date, cur_date, allow_close_open=psch_closing_past_open
    ):
        raise ForbiddenError(
            "Диспетчер ПСЧ может вести журнал ФПС только за текущие дежурные сутки."
        )

    vehicle_id = _parse_int_field(payload.get("vehicle_id"), "Машина", minimum=1)
    veh = db.get(Vehicle, vehicle_id, with_for_update=True)
    if not veh:
        raise FpsValidationError("Выбранная машина не найдена.")
    if not veh.is_active and (existing is None or existing.vehicle_id != veh.id):
        raise FpsValidationError("Выбранная машина выведена из эксплуатации.")

    raw_unit_id = str(payload.get("unit_id", "")).strip()
    if raw_unit_id:
        unit_id = _parse_int_field(raw_unit_id, "ПСЧ", minimum=1)
    else:
        active_red = db.scalars(
            select(Redeployment).where(
                Redeployment.vehicle_id == veh.id,
                Redeployment.status == RedeploymentStatus.ACTIVE,
                Redeployment.start_duty_date <= duty_date,
            )
        ).first()
        unit_id = active_red.to_unit_id if active_red else veh.home_unit_id

    unit = db.get(Unit, unit_id)
    if not unit or unit.unit_type != UnitType.PSCH or not unit.is_active:
        raise FpsValidationError("Некорректная ПСЧ.")
    if not can_edit_psch(user, unit):
        raise ForbiddenError("Нет прав на ведение журнала этой части")

    same_existing = (
        existing is not None
        and existing.vehicle_id == veh.id
        and existing.unit_id == unit.id
        and existing.duty_date == duty_date
    )
    if not same_existing and not _is_vehicle_at_unit_on_date(db, veh, unit.id, duty_date, cur_date):
        raise FpsValidationError(
            "Машина не находится в указанной ПСЧ на выбранные сутки (передана или относится к другой части)."
        )

    raw_crew = str(payload.get("crew_count", "")).strip()
    if raw_crew:
        crew_count = _parse_int_field(raw_crew, "Экипаж", minimum=0)
    elif existing is not None and existing.vehicle_id == veh.id:
        crew_count = existing.crew_count
    else:
        crew_count = veh.crew_count

    ext_target = str(payload.get("external_target", "")).strip()[:150]
    ext_raw = str(payload.get("external_unit_id", "")).strip()
    ext_other = str(payload.get("external_unit_other", "")).strip()[:150]
    external_unit_id: int | None = None

    if ext_target:
        all_ext = db.scalars(select(ExternalUnit)).all()
        t_low = ext_target.lower()
        matched_ext = next(
            (e for e in all_ext if e.name.lower() == t_low or e.code.lower() == t_low),
            None,
        )
        if matched_ext is not None:
            if not matched_ext.is_active and (
                existing is None or existing.external_unit_id != matched_ext.id
            ):
                raise FpsValidationError("Выбранная часть ФПС отключена.")
            external_unit_id = matched_ext.id
            ext_other = ""
        else:
            ext_other = ext_target
    elif ext_raw == "other" or not ext_raw:
        if not ext_other:
            raise FpsValidationError("Укажите часть ФПС.")
    else:
        if not ext_raw.isdigit():
            raise FpsValidationError("Некорректная часть ФПС.")
        ext_unit = db.get(ExternalUnit, int(ext_raw))
        if not ext_unit:
            raise FpsValidationError("Часть ФПС не найдена.")
        if not ext_unit.is_active and (
            existing is None or existing.external_unit_id != ext_unit.id
        ):
            raise FpsValidationError("Выбранная часть ФПС отключена.")
        external_unit_id = ext_unit.id
        ext_other = ""

    try:
        started_at, ended_at = parse_fps_times(
            duty_date,
            str(payload.get("start_time", "")),
            str(payload.get("end_time", "")),
            str(payload.get("end_date", "")),
        )
        mileage_km = parse_mileage(payload.get("mileage_km"), required=(ended_at is not None))
    except ValidationError as exc:
        raise FpsValidationError(exc.detail) from exc
    note = str(payload.get("note", "")).strip()[:1000]

    if psch_closing_past_open and existing is not None:
        if ended_at is None:
            raise FpsValidationError(
                "Для закрытия прошлого выезда укажите время окончания и пробег."
            )
        if (
            duty_date != existing.duty_date
            or unit.id != existing.unit_id
            or veh.id != existing.vehicle_id
            or started_at != existing.started_at
            or external_unit_id != existing.external_unit_id
            or ext_other != existing.external_unit_other
            or crew_count != existing.crew_count
        ):
            raise ForbiddenError(
                "В архивной записи ФПС диспетчер ПСЧ может указать только время окончания, пробег и примечание."
            )

    return {
        "duty_date": duty_date,
        "unit": unit,
        "vehicle": veh,
        "external_unit_id": external_unit_id,
        "external_unit_other": ext_other,
        "crew_count": crew_count,
        "mileage_km": mileage_km,
        "started_at": started_at,
        "ended_at": ended_at,
        "note": note,
    }
