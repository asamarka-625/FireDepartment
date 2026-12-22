"""Журнал и отчёты о привлечении сил в ФПС."""

import datetime as dt
import io
import re
from typing import Any
from urllib.parse import parse_qs, urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.database import SessionLocal, get_db
from app.core.security import (
    SESSION_COOKIE,
    can_edit_psch,
    can_view_unit,
    get_current_user,
    require_user,
    verify_csrf,
)
from app.exports.fps_excel import build_fps_excel
from app.models import (
    Unit,
    User,
)
from app.routers.common import (
    OK_MESSAGES,
    _build_sidebar_context,
    _content_disposition,
    _parse_nonneg_int_query,
    _parse_query_date,
    check_form_body_size,
    templates,
)
from app.services.analytics import build_fps_analytics_payload
from app.services.duty import (
    ensure_duty_day_initialized,
    get_current_duty_date,
)
from app.services.fps import (
    FpsValidationError,
    build_fps_report,
    create_fps_engagement,
    delete_fps_engagement,
    update_fps_engagement,
)

router = APIRouter()


def _sanitize_fps_qs(raw_qs: str, fallback_date: dt.date) -> dict[str, Any]:
    parsed = parse_qs(raw_qs or "", keep_blank_values=False)

    def _first(key: str, default: str = "") -> str:
        vals = parsed.get(key)
        return vals[0] if vals else default

    d_from = _parse_query_date(_first("date_from"), fallback_date, clamp_max=fallback_date)
    d_to = _parse_query_date(_first("date_to"), fallback_date, clamp_max=fallback_date)
    pso_v = _parse_nonneg_int_query(_first("pso", "0"))
    psch_v = _parse_nonneg_int_query(_first("psch", "0"))
    type_v = _parse_nonneg_int_query(_first("type_id", "0"))
    ext_v = _first("external_id", "").strip()
    if ext_v != "other" and not ext_v.isdigit():
        ext_v = ""
    only_open_v = _first("only_open", "0").lower() in ("1", "true", "on")
    return {
        "date_from": d_from,
        "date_to": d_to,
        "pso": pso_v,
        "psch": psch_v,
        "external_id": ext_v,
        "type_id": type_v,
        "only_open": only_open_v,
    }


def _sanitize_fps_return_to(raw: str | None) -> tuple[str, int | None]:
    m = re.match(r"^/psch/(\d+)/fps$", (raw or "").strip())
    if m:
        uid = int(m.group(1))
        return f"/psch/{uid}/fps", uid
    return "/fps", None


def _render_fps_page(
    request: Request,
    db: Session,
    user: User,
    params: dict[str, Any],
    ok_msg: str | None = None,
    error_msg: str | None = None,
    status_code: int = 200,
    skip_init: bool = False,
):
    cur_date = get_current_duty_date()
    if not skip_init:
        ensure_duty_day_initialized(db, cur_date)
    fps_data = build_fps_analytics_payload(
        db,
        user,
        date_from=params["date_from"],
        date_to=params["date_to"],
        pso_id=params["pso"],
        psch_id=params["psch"],
    )
    qs = urlencode(
        {
            "date_from": params["date_from"].isoformat(),
            "date_to": params["date_to"].isoformat(),
            "pso": params["pso"],
            "psch": params["psch"],
        }
    )
    ctx = _build_sidebar_context(db, user, cur_date, active_section="fps", skip_init=True)
    ctx.update(
        csrf_token=request.state.csrf_token,
        fps_data=fps_data,
        excel_url=f"/fps/excel?{qs}",
        ok_msg=ok_msg,
        error_msg=error_msg,
    )
    return templates.TemplateResponse(request, "fps.html", ctx, status_code=status_code)


def _render_psch_fps_page(
    request: Request,
    db: Session,
    user: User,
    psch: Unit,
    params: dict[str, Any],
    ok_msg: str | None = None,
    error_msg: str | None = None,
    status_code: int = 200,
    create_form: dict[str, Any] | None = None,
    edit_form: dict[str, Any] | None = None,
    error_rec_id: int | None = None,
    skip_init: bool = False,
):
    cur_date = get_current_duty_date()
    if not skip_init:
        ensure_duty_day_initialized(db, cur_date)
    report = build_fps_report(
        db,
        user,
        date_from=params["date_from"],
        date_to=params["date_to"],
        psch_id=psch.id,
        journal=True,
        only_open=params["only_open"],
    )
    unit_vehicles = [v for v in report["editable_vehicles"] if v["unit_id"] == psch.id]
    can_edit_unit = can_edit_psch(user, psch) and len(unit_vehicles) > 0
    qs = urlencode(
        {
            "date_from": params["date_from"].isoformat(),
            "date_to": params["date_to"].isoformat(),
            "only_open": int(params["only_open"]),
        }
    )
    ctx = _build_sidebar_context(
        db,
        user,
        cur_date,
        active_unit_id=psch.id,
        active_section="psch_fps",
        skip_init=True,
    )
    ctx.update(
        csrf_token=request.state.csrf_token,
        unit=psch,
        report=report,
        unit_vehicles=unit_vehicles,
        can_edit_unit=can_edit_unit,
        return_to=f"/psch/{psch.id}/fps",
        return_qs=qs,
        ok_msg=ok_msg,
        error_msg=error_msg,
        create_form=create_form,
        edit_form=edit_form,
        error_rec_id=error_rec_id,
    )
    return templates.TemplateResponse(request, "psch_fps.html", ctx, status_code=status_code)


@router.get("/psch/{unit_id}/fps", response_class=HTMLResponse)
def psch_fps_view(
    request: Request,
    unit_id: int,
    date_from: str | None = None,
    date_to: str | None = None,
    only_open: bool = False,
    ok: str | None = None,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    psch = db.get(Unit, unit_id)
    if not psch or psch.unit_type != "PSCH":
        raise HTTPException(status_code=404, detail="ПСЧ не найдена")
    if not can_view_unit(user, psch):
        raise HTTPException(status_code=403, detail="Нет доступа к этой части")
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    d_to = _parse_query_date(date_to, cur_date, clamp_max=cur_date)
    default_from = d_to - dt.timedelta(days=29)  # Месяц (30 дней) по умолчанию
    d_from = _parse_query_date(date_from, default_from, clamp_max=cur_date)
    params = {
        "date_from": d_from,
        "date_to": d_to,
        "only_open": only_open,
    }
    return _render_psch_fps_page(
        request, db, user, psch, params, ok_msg=OK_MESSAGES.get(ok or ""), skip_init=True
    )


@router.get("/fps", response_class=HTMLResponse)
@router.get("/fps/excel")
def fps_view(
    request: Request,
    date_from: str | None = None,
    date_to: str | None = None,
    pso: int = Query(0, ge=0),
    psch: int = Query(0, ge=0),
    external_id: str = "",
    type_id: int = Query(0, ge=0),
    only_open: bool = False,
    ok: str | None = None,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    d_to = _parse_query_date(date_to, cur_date, clamp_max=cur_date)
    default_from = d_to - dt.timedelta(days=29)  # Месяц (30 дней) по умолчанию
    d_from = _parse_query_date(date_from, default_from, clamp_max=cur_date)
    ext_clean = (
        external_id.strip()
        if (external_id.strip() == "other" or external_id.strip().isdigit())
        else ""
    )
    params = {
        "date_from": d_from,
        "date_to": d_to,
        "pso": pso,
        "psch": psch,
        "external_id": ext_clean,
        "type_id": type_id,
        "only_open": only_open,
    }
    if request.url.path == "/fps/excel":
        report = build_fps_report(
            db,
            user,
            d_from,
            d_to,
            pso_id=pso,
            psch_id=psch,
            external_ref=ext_clean,
            type_id=type_id,
            only_open=only_open,
        )
        data, filename = build_fps_excel(report)
        return StreamingResponse(
            io.BytesIO(data),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": _content_disposition(filename)},
        )
    return _render_fps_page(
        request, db, user, params, ok_msg=OK_MESSAGES.get(ok or ""), skip_init=True
    )


@router.get("/api/fps")
def fps_analytics_api(
    request: Request,
    date_from: str | None = None,
    date_to: str | None = None,
    pso: int = Query(0, ge=0),
    psch: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    d_to = _parse_query_date(date_to, cur_date, clamp_max=cur_date)
    default_from = d_to - dt.timedelta(days=29)
    d_from = _parse_query_date(date_from, default_from, clamp_max=cur_date)
    return JSONResponse(
        build_fps_analytics_payload(db, user, d_from, d_to, pso_id=pso, psch_id=psch)
    )


def _fps_redirect_qs(params: dict[str, Any], ok_code: str, return_unit_id: int | None) -> str:
    if return_unit_id is not None:
        return urlencode(
            {
                "date_from": params["date_from"].isoformat(),
                "date_to": params["date_to"].isoformat(),
                "only_open": int(params["only_open"]),
                "ok": ok_code,
            }
        )
    return urlencode(
        {
            **{
                k: (
                    v.isoformat()
                    if isinstance(v, dt.date)
                    else int(v)
                    if isinstance(v, bool)
                    else v
                )
                for k, v in params.items()
            },
            "ok": ok_code,
        }
    )


@router.post("/fps/create", response_class=HTMLResponse)
async def fps_create(request: Request):
    if not request.cookies.get(SESSION_COOKIE):
        raise HTTPException(status_code=401, detail="Требуется авторизация")
    check_form_body_size(request)
    fields = dict(await request.form())
    return await run_in_threadpool(_fps_create, request, fields)


def _fps_create(request, form_dict):
    with SessionLocal() as db:
        user = require_user(request, db)
        verify_csrf(request, form_dict.get("csrf_token"))
        cur_date = get_current_duty_date()
        params = _sanitize_fps_qs(str(form_dict.get("return_qs", "")), cur_date)
        return_path, return_unit_id = _sanitize_fps_return_to(str(form_dict.get("return_to", "")))
        try:
            create_fps_engagement(db, user, form_dict)
        except FpsValidationError as exc:
            if return_unit_id is not None:
                psch = db.get(Unit, return_unit_id)
                if psch and psch.unit_type == "PSCH" and can_view_unit(user, psch):
                    return _render_psch_fps_page(
                        request,
                        db,
                        user,
                        psch,
                        params,
                        error_msg=exc.detail,
                        status_code=exc.status_code,
                        create_form=form_dict,
                    )
            return _render_fps_page(
                request,
                db,
                user,
                params,
                error_msg=exc.detail,
                status_code=exc.status_code,
            )

        qs = _fps_redirect_qs(params, "fps_created", return_unit_id)
        return RedirectResponse(f"{return_path}?{qs}", status_code=303)


@router.post("/fps/{eng_id}/update", response_class=HTMLResponse)
async def fps_update(request: Request, eng_id: int):
    if not request.cookies.get(SESSION_COOKIE):
        raise HTTPException(status_code=401, detail="Требуется авторизация")
    check_form_body_size(request)
    fields = dict(await request.form())
    return await run_in_threadpool(_fps_update, request, fields, eng_id)


def _fps_update(request, form_dict, eng_id):
    with SessionLocal() as db:
        user = require_user(request, db)
        verify_csrf(request, form_dict.get("csrf_token"))
        cur_date = get_current_duty_date()
        params = _sanitize_fps_qs(str(form_dict.get("return_qs", "")), cur_date)
        return_path, return_unit_id = _sanitize_fps_return_to(str(form_dict.get("return_to", "")))
        try:
            update_fps_engagement(db, user, eng_id, form_dict)
        except FpsValidationError as exc:
            if return_unit_id is not None:
                psch = db.get(Unit, return_unit_id)
                if psch and psch.unit_type == "PSCH" and can_view_unit(user, psch):
                    return _render_psch_fps_page(
                        request,
                        db,
                        user,
                        psch,
                        params,
                        error_msg=exc.detail,
                        status_code=exc.status_code,
                        edit_form=form_dict,
                        error_rec_id=eng_id,
                    )
            return _render_fps_page(
                request,
                db,
                user,
                params,
                error_msg=exc.detail,
                status_code=exc.status_code,
            )

        qs = _fps_redirect_qs(params, "fps_updated", return_unit_id)
        return RedirectResponse(f"{return_path}?{qs}", status_code=303)


@router.post("/fps/{eng_id}/delete", response_class=HTMLResponse)
def fps_delete(
    request: Request,
    eng_id: int,
    csrf_token: str = Form(...),
    return_qs: str = Form(""),
    return_to: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    verify_csrf(request, csrf_token)
    cur_date = get_current_duty_date()
    params = _sanitize_fps_qs(return_qs, cur_date)
    return_path, return_unit_id = _sanitize_fps_return_to(return_to)
    delete_fps_engagement(db, user, eng_id)
    qs = _fps_redirect_qs(params, "fps_deleted", return_unit_id)
    return RedirectResponse(f"{return_path}?{qs}", status_code=303)
