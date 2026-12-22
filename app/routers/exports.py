"""Проверка прав и скачивание Word и Excel."""

import io

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    can_view_garrison,
    can_view_unit,
    require_user,
)
from app.exports.pps import build_pps_report
from app.exports.report_excel import build_excel_report
from app.exports.word import build_docx_report
from app.models import (
    Unit,
    User,
)
from app.routers.common import _content_disposition, _parse_query_date
from app.services.duty import (
    ensure_duty_day_initialized,
    get_current_duty_date,
)

router = APIRouter()


def _check_export_permission(user: User, scope: str, target_id: int | None, db: Session) -> None:
    if scope == "garrison":
        if not can_view_garrison(user):
            raise HTTPException(status_code=403, detail="Нет доступа к гарнизонной выгрузке")
    elif scope == "pso":
        pso = db.get(Unit, target_id)
        if not pso or pso.unit_type != "PSO":
            raise HTTPException(status_code=404, detail="ПСО не найдено")
        if not can_view_unit(user, pso):
            raise HTTPException(status_code=403, detail="Нет доступа к выгрузке этого ПСО")
    elif scope == "psch":
        psch = db.get(Unit, target_id)
        if not psch or psch.unit_type != "PSCH":
            raise HTTPException(status_code=404, detail="ПСЧ не найдена")
        if not can_view_unit(user, psch):
            raise HTTPException(status_code=403, detail="Нет доступа к выгрузке этой ПСЧ")
    else:
        raise HTTPException(status_code=400, detail="Неизвестный уровень выгрузки")


@router.get("/export/excel/{scope}/{target_id}")
def export_excel(
    request: Request,
    scope: str,
    target_id: int,
    date: str | None = None,
    pps: bool = False,
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    tid = None if scope == "garrison" else target_id
    _check_export_permission(user, scope, tid, db)
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    sel_date = _parse_query_date(date, cur_date, clamp_max=cur_date)
    try:
        if pps:
            data, filename = build_pps_report(db, scope, target_id, sel_date)
        else:
            data, filename = build_excel_report(db, scope, tid, sel_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": _content_disposition(filename)},
    )


@router.get("/export/docx/{scope}/{target_id}")
def export_docx(
    request: Request,
    scope: str,
    target_id: int,
    date: str | None = None,
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    tid = None if scope == "garrison" else target_id
    _check_export_permission(user, scope, tid, db)
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    sel_date = _parse_query_date(date, cur_date, clamp_max=cur_date)
    try:
        data, filename = build_docx_report(db, scope, tid, sel_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": _content_disposition(filename)},
    )
