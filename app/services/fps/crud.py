"""Операции создания, изменения и мягкого удаления записей привлечения в ФПС."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import write_lock
from app.core.security import can_edit_psch
from app.domain.enums import FpsAuditAction, RedeploymentStatus, UserRole
from app.domain.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.models import (
    ExternalUnit,
    FpsEngagement,
    FpsEngagementAudit,
    Redeployment,
    Unit,
    User,
    Vehicle,
)
from app.schemas.report import INT32_MAX
from app.services.duty import get_current_duty_date, get_now_msk
from app.services.fps.validation import (
    _can_modify_fps_for_date,
    _validate_and_resolve_payload,
    check_vehicle_overlap,
)


def _snapshot(
    db: Session, parsed: dict[str, Any], existing: FpsEngagement | None = None
) -> dict[str, Any]:
    """Сохраняет исходные названия подразделения, техники и сторонней части в снимке выезда."""
    unit, vehicle = parsed["unit"], parsed["vehicle"]
    saved = dict(existing.snapshot or {}) if existing else {}
    if not saved or (existing and unit.id != existing.unit_id):
        saved.update(
            unit=unit.short_name,
            pso=unit.parent.short_name if unit.parent else "Без ПСО",
        )
    if not existing or "vehicle" not in saved or vehicle.id != existing.vehicle_id:
        saved.update(
            vehicle=vehicle.short_label,
            plate=vehicle.plate_number,
            model=vehicle.model,
            type_id=vehicle.vehicle_type_id,
        )
    ext_id = parsed["external_unit_id"]
    if not existing or "external" not in saved or not ext_id or ext_id != existing.external_unit_id:
        ext = db.get(ExternalUnit, ext_id) if ext_id else None
        saved.update(
            external=ext.name if ext else parsed["external_unit_other"],
            district=ext.district if ext else "",
        )
    return saved


def _audit_values(eng: FpsEngagement) -> dict[str, Any]:
    fields = (
        "duty_date",
        "unit_id",
        "pso_unit_id",
        "vehicle_id",
        "external_unit_id",
        "external_unit_other",
        "crew_count",
        "mileage_km",
        "started_at",
        "ended_at",
        "note",
        "is_deleted",
    )
    out: dict[str, Any] = {}
    for name in fields:
        value = getattr(eng, name)
        if isinstance(value, dt.date):
            out[name] = value.isoformat()
        elif isinstance(value, Decimal):
            out[name] = float(value)
        else:
            out[name] = value
    return out


def _audit(
    db: Session,
    eng: FpsEngagement,
    user: User,
    action: str,
    before: dict[str, Any],
) -> None:
    after = _audit_values(eng)
    changes = {
        key: [before.get(key), value] for key, value in after.items() if before.get(key) != value
    }
    db.add(
        FpsEngagementAudit(
            engagement_id=eng.id,
            user_id=user.id,
            action=action,
            changed_at=get_now_msk().replace(tzinfo=None),
            changes=changes,
        )
    )


def _resolve_fps_lock_units(
    db: Session, payload: dict[str, Any] | None = None, eng_id: int | None = None
) -> list[int]:
    lock_ids: set[int] = set()
    if eng_id is not None:
        existing_uid = db.scalar(select(FpsEngagement.unit_id).where(FpsEngagement.id == eng_id))
        if existing_uid is not None:
            lock_ids.add(existing_uid)
    if payload is not None:
        raw_uid = str(payload.get("unit_id", "")).strip()
        if raw_uid.isdigit() and 0 < int(raw_uid) <= INT32_MAX:
            lock_ids.add(int(raw_uid))
        raw_vid = str(payload.get("vehicle_id", "")).strip()
        if raw_vid.isdigit() and 0 < int(raw_vid) <= INT32_MAX:
            vid = int(raw_vid)
            home_uid = db.scalar(select(Vehicle.home_unit_id).where(Vehicle.id == vid))
            if home_uid is not None:
                lock_ids.add(home_uid)
            red_to = db.scalar(
                select(Redeployment.to_unit_id).where(
                    Redeployment.vehicle_id == vid,
                    Redeployment.status == RedeploymentStatus.ACTIVE,
                )
            )
            if red_to is not None:
                lock_ids.add(red_to)
    return sorted(lock_ids)


def create_fps_engagement(db: Session, user: User, payload: dict[str, Any]) -> FpsEngagement:
    """Создаёт запись привлечения в ФПС с проверкой пересечений и передислокации."""
    if user.role == UserRole.VIEWER:
        raise ForbiddenError("Роль «Только просмотр» не может добавлять записи")

    lock_units = _resolve_fps_lock_units(db, payload=payload) or [0]
    with write_lock(db, lock_units):
        parsed = _validate_and_resolve_payload(db, user, payload)
        if parsed["unit"].id not in lock_units:
            raise ConflictError("Принадлежность машины изменилась. Обновите страницу.")
        check_vehicle_overlap(
            db,
            parsed["vehicle"].id,
            parsed["duty_date"],
            parsed["started_at"],
            parsed["ended_at"],
        )
        now_naive = get_now_msk().replace(tzinfo=None)
        eng = FpsEngagement(
            snapshot=_snapshot(db, parsed),
            duty_date=parsed["duty_date"],
            unit_id=parsed["unit"].id,
            pso_unit_id=parsed["unit"].parent_id,
            vehicle_id=parsed["vehicle"].id,
            external_unit_id=parsed["external_unit_id"],
            external_unit_other=parsed["external_unit_other"],
            crew_count=parsed["crew_count"],
            mileage_km=parsed["mileage_km"],
            started_at=parsed["started_at"],
            ended_at=parsed["ended_at"],
            note=parsed["note"],
            is_deleted=False,
            created_by=user.id,
            created_at=now_naive,
        )
        db.add(eng)
        db.flush()
        _audit(db, eng, user, FpsAuditAction.CREATE, {})
        db.commit()
        db.refresh(eng)
        return eng


def update_fps_engagement(
    db: Session, user: User, eng_id: int, payload: dict[str, Any]
) -> FpsEngagement:
    """Обновляет существующую запись привлечения в ФПС."""
    if user.role == UserRole.VIEWER:
        raise ForbiddenError("Роль «Только просмотр» не может изменять записи")

    lock_units = _resolve_fps_lock_units(db, payload=payload, eng_id=eng_id) or [0]
    with write_lock(db, lock_units):
        eng = db.get(FpsEngagement, eng_id, with_for_update=True)
        if not eng or eng.is_deleted:
            raise NotFoundError("Запись не найдена")
        cur_unit = db.get(Unit, eng.unit_id)
        if not cur_unit or not can_edit_psch(user, cur_unit):
            raise ForbiddenError("Нет прав на изменение записи")
        cur_date = get_current_duty_date()
        if not _can_modify_fps_for_date(
            user, eng.duty_date, cur_date, allow_close_open=(eng.ended_at is None)
        ):
            raise ForbiddenError(
                "Диспетчер ПСЧ не может изменять архивные записи ФПС за прошлые сутки."
            )

        parsed = _validate_and_resolve_payload(db, user, payload, existing=eng)
        if parsed["unit"].id not in lock_units or eng.unit_id not in lock_units:
            raise ConflictError("Принадлежность записи изменилась. Обновите страницу.")
        check_vehicle_overlap(
            db,
            parsed["vehicle"].id,
            parsed["duty_date"],
            parsed["started_at"],
            parsed["ended_at"],
            exclude_id=eng.id,
        )

        now_naive = get_now_msk().replace(tzinfo=None)
        before = _audit_values(eng)
        eng.duty_date = parsed["duty_date"]
        eng.snapshot = _snapshot(db, parsed, eng)
        if eng.unit_id != parsed["unit"].id:
            eng.pso_unit_id = parsed["unit"].parent_id
        eng.unit_id = parsed["unit"].id
        eng.vehicle_id = parsed["vehicle"].id
        eng.external_unit_id = parsed["external_unit_id"]
        eng.external_unit_other = parsed["external_unit_other"]
        eng.crew_count = parsed["crew_count"]
        eng.mileage_km = parsed["mileage_km"]
        eng.started_at = parsed["started_at"]
        eng.ended_at = parsed["ended_at"]
        eng.note = parsed["note"]
        eng.updated_by = user.id
        eng.updated_at = now_naive
        _audit(db, eng, user, FpsAuditAction.UPDATE, before)
        db.commit()
        db.refresh(eng)
        return eng


def delete_fps_engagement(db: Session, user: User, eng_id: int) -> FpsEngagement:
    """Мягко удаляет запись привлечения в ФПС."""
    if user.role == UserRole.VIEWER:
        raise ForbiddenError("Роль «Только просмотр» не может удалять записи")

    lock_units = _resolve_fps_lock_units(db, eng_id=eng_id) or [0]
    with write_lock(db, lock_units):
        eng = db.get(FpsEngagement, eng_id, with_for_update=True)
        if not eng or eng.is_deleted:
            raise NotFoundError("Запись не найдена")
        unit = db.get(Unit, eng.unit_id)
        if not unit or not can_edit_psch(user, unit):
            raise ForbiddenError("Нет прав на удаление записи")
        cur_date = get_current_duty_date()
        if not _can_modify_fps_for_date(user, eng.duty_date, cur_date):
            raise ForbiddenError(
                "Диспетчер ПСЧ не может удалять архивные записи ФПС за прошлые сутки."
            )

        before = _audit_values(eng)
        eng.is_deleted = True
        eng.deleted_by = user.id
        eng.deleted_at = get_now_msk().replace(tzinfo=None)
        _audit(db, eng, user, FpsAuditAction.DELETE, before)
        db.commit()
        db.refresh(eng)
        return eng
