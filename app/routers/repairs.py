"""Отчёты раздела «Техника»: Ремонты, Высотная техника, История по технике."""

import datetime as dt
import io
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    get_current_user,
    require_user,
)
from app.domain.repairs import RepairFilters
from app.exports.repair_excel import build_repair_excel
from app.routers.common import (
    _build_sidebar_context,
    _content_disposition,
    _parse_nonneg_int_query,
    _parse_query_date,
    templates,
)
from app.services.analytics import (
    build_aerial_payload,
    build_repairs_excel_report,
    build_repairs_v2_payload,
    build_tech_history_payload,
)
from app.services.duty import (
    ensure_duty_day_initialized,
    get_current_duty_date,
)

router = APIRouter()


@router.get("/repairs", response_class=HTMLResponse)
@router.get("/repairs/excel")
def repair_view(
    request: Request,
    date: str | None = None,
    pso: int = Query(0, ge=0),
    psch: int = Query(0, ge=0),
    type_id: int = Query(0, ge=0),
    over_days: str | None = Query(None),
    show_all: bool = False,
    include_other: bool = False,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    current_date = get_current_duty_date()
    ensure_duty_day_initialized(db, current_date)
    over_days_val = _parse_nonneg_int_query(over_days)
    sel_date = _parse_query_date(date, current_date, clamp_max=current_date)
    filters = RepairFilters(
        sel_date,
        pso,
        psch,
        type_id,
        over_days_val,
        show_all,
    )
    if request.url.path == "/repairs/excel":
        report = build_repairs_excel_report(db, filters, user, include_other=include_other)
        data, filename = build_repair_excel(report)
        return StreamingResponse(
            io.BytesIO(data),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": _content_disposition(filename)},
        )
    repairs_v2 = build_repairs_v2_payload(
        db,
        user,
        sel_date,
        pso_id=pso,
        min_days=over_days_val,
        show_empty=show_all,
        psch_id=psch,
        type_id=type_id,
        include_other=include_other,
    )
    ctx = _build_sidebar_context(db, user, sel_date, active_section="repairs", skip_init=True)
    excel_params = filters.params()
    if include_other:
        excel_params["include_other"] = 1
    report_query = urlencode(excel_params)
    ctx.update(
        csrf_token=request.state.csrf_token,
        repairs_v2=repairs_v2,
        excel_url=f"/repairs/excel?{report_query}",
    )
    return templates.TemplateResponse(request, "repair.html", ctx)


@router.get("/api/repairs")
def repairs_api(
    request: Request,
    date: str | None = None,
    pso: int = Query(0, ge=0),
    psch: int = Query(0, ge=0),
    type_id: int = Query(0, ge=0),
    min_days: int = Query(0, ge=0),
    show_empty: bool = False,
    include_other: bool = False,
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    sel_date = _parse_query_date(date, cur_date, clamp_max=cur_date)
    return JSONResponse(
        build_repairs_v2_payload(
            db,
            user,
            sel_date,
            pso_id=pso,
            min_days=min_days,
            show_empty=show_empty,
            psch_id=psch,
            type_id=type_id,
            include_other=include_other,
        )
    )


@router.get("/aerial", response_class=HTMLResponse)
def aerial_view(
    request: Request,
    date: str | None = None,
    pso: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    sel_date = _parse_query_date(date, cur_date, clamp_max=cur_date)
    aerial_data = build_aerial_payload(db, user, sel_date, pso_id=pso)
    ctx = _build_sidebar_context(db, user, sel_date, active_section="aerial", skip_init=True)
    ctx.update(
        csrf_token=request.state.csrf_token,
        aerial_data=aerial_data,
    )
    return templates.TemplateResponse(request, "aerial.html", ctx)


@router.get("/api/aerial")
def aerial_api(
    request: Request,
    date: str | None = None,
    pso: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    sel_date = _parse_query_date(date, cur_date, clamp_max=cur_date)
    return JSONResponse(build_aerial_payload(db, user, sel_date, pso_id=pso))


@router.get("/tech-history", response_class=HTMLResponse)
def tech_history_view(
    request: Request,
    date_from: str | None = None,
    date_to: str | None = None,
    pso: int = Query(0, ge=0),
    psch: int = Query(0, ge=0),
    include_other: bool = False,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    d_to = _parse_query_date(date_to, cur_date, clamp_max=cur_date)
    default_from = d_to - dt.timedelta(days=89)  # Квартал (90 дней) по умолчанию
    d_from = _parse_query_date(date_from, default_from, clamp_max=cur_date)
    history_data = build_tech_history_payload(
        db,
        user,
        d_from,
        d_to,
        pso_id=pso,
        psch_id=psch,
        include_other=include_other,
    )
    ctx = _build_sidebar_context(db, user, d_to, active_section="tech_history", skip_init=True)
    ctx.update(
        csrf_token=request.state.csrf_token,
        history_data=history_data,
    )
    return templates.TemplateResponse(request, "tech_history.html", ctx)


@router.get("/api/tech-history")
def tech_history_api(
    request: Request,
    date_from: str | None = None,
    date_to: str | None = None,
    pso: int = Query(0, ge=0),
    psch: int = Query(0, ge=0),
    include_other: bool = False,
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    d_to = _parse_query_date(date_to, cur_date, clamp_max=cur_date)
    default_from = d_to - dt.timedelta(days=89)
    d_from = _parse_query_date(date_from, default_from, clamp_max=cur_date)
    return JSONResponse(
        build_tech_history_payload(
            db,
            user,
            d_from,
            d_to,
            pso_id=pso,
            psch_id=psch,
            include_other=include_other,
        )
    )


@router.get("/api/tech-history/{vehicle_id}")
def tech_history_vehicle_api(
    request: Request,
    vehicle_id: int,
    date_from: str | None = None,
    date_to: str | None = None,
    pso: int = Query(0, ge=0),
    psch: int = Query(0, ge=0),
    include_other: bool = True,
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    d_to = _parse_query_date(date_to, cur_date, clamp_max=cur_date)
    default_from = d_to - dt.timedelta(days=89)
    d_from = _parse_query_date(date_from, default_from, clamp_max=cur_date)
    data = build_tech_history_payload(
        db,
        user,
        d_from,
        d_to,
        pso_id=pso,
        psch_id=psch,
        vehicle_id=vehicle_id,
        include_other=include_other,
    )
    if not data["items"]:
        raise HTTPException(status_code=404, detail="Данные по машине за период не найдены")
    return JSONResponse({"meta": data["meta"], "vehicle": data["items"][0]})
