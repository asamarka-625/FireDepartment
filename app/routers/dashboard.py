"""Оперативная сводка и данные для её обновления."""

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    get_current_user,
    require_user,
)
from app.routers.common import _build_sidebar_context, _parse_query_date, templates
from app.services.analytics.dashboard import build_dashboard_v2_payload
from app.services.duty import (
    ensure_duty_day_initialized,
    get_current_duty_date,
)

router = APIRouter()


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard_view(
    request: Request,
    date: str | None = None,
    days: int = Query(7),
    pso: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    sel_date = _parse_query_date(date, cur_date, clamp_max=cur_date)
    dashboard_v2 = build_dashboard_v2_payload(db, user, sel_date, pso_id=pso, fps_days=days)
    ctx = _build_sidebar_context(db, user, sel_date, active_section="dashboard", skip_init=True)
    ctx.update(
        csrf_token=request.state.csrf_token,
        dashboard_v2=dashboard_v2,
    )
    return templates.TemplateResponse(request, "dashboard.html", ctx)


@router.get("/api/dashboard/v2")
def dashboard_v2_api(
    request: Request,
    date: str | None = None,
    days: int = Query(7),
    pso: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    sel_date = _parse_query_date(date, cur_date, clamp_max=cur_date)
    return JSONResponse(build_dashboard_v2_payload(db, user, sel_date, pso_id=pso, fps_days=days))
