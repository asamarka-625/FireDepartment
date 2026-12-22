"""Записка части, черновик, история и передача техники."""

import datetime as dt
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.database import SessionLocal, get_db, write_lock
from app.core.security import (
    SESSION_COOKIE,
    can_cancel_redeployment,
    can_edit_psch,
    can_view_unit,
    get_current_user,
    require_user,
    verify_csrf,
)
from app.domain.exceptions import DomainError
from app.domain.personnel import compute_balances
from app.models import (
    REDEPLOY_ALLOWED_STATUSES,
    VEHICLE_STATUSES,
    DailyReport,
    Redeployment,
    ReportDraft,
    Unit,
    User,
    Vehicle,
)
from app.routers.common import (
    OK_MESSAGES,
    _build_sidebar_context,
    _parse_date_strict,
    _parse_query_date,
    check_form_body_size,
    logger,
    templates,
)
from app.schemas.report import FormConflictError, FormValidationError
from app.services.duty import (
    build_empty_psch_report,
    ensure_duty_day_initialized,
    get_current_duty_date,
    get_now_msk,
    psch_responsible_officer,
)
from app.services.fleet import compute_psch_state_hashes, get_unit_fleet
from app.services.redeployment import cancel_redeployment, create_redeployment
from app.services.report_form import (
    apply_form_overrides,
    extract_rollover_carry_form,
)
from app.services.reports import submit_psch_report
from app.services.reports.history import count_psch_revisions, get_psch_revisions

router = APIRouter()


def _render_psch_page(
    request: Request,
    db: Session,
    user: User,
    psch: Unit,
    selected_date: dt.date,
    error_msg: str | None = None,
    ok_msg: str | None = None,
    status_code: int = 200,
    override_form: dict[str, Any] | None = None,
    skip_vids: set[int] | None = None,
    skip_report: bool = False,
    conflict_details: list[str] | None = None,
    conflict_vids: set[int] | None = None,
    error_vid: int | None = None,
    error_msgs: list[str] | None = None,
    error_vids: set[int] | None = None,
):
    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    is_archive = selected_date < cur_date

    report = db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == psch.id, DailyReport.duty_date == selected_date
        )
    ).first()

    no_archive_data = is_archive and (not report or not report.is_submitted)

    if no_archive_data:
        pso_id = psch.parent_id
        pso = db.get(Unit, pso_id) if pso_id else None
        ctx = _build_sidebar_context(
            db,
            user,
            selected_date,
            active_unit_id=psch.id,
            active_section="psch",
            skip_init=True,
        )
        ctx.update(
            {
                "csrf_token": request.state.csrf_token,
                "unit": psch,
                "pso": pso,
                "report": report,
                "no_archive_data": True,
                "revisions_count": count_psch_revisions(db, psch.id),
                "working": [],
                "outgoing": [],
                "balances": {
                    "warnings": [],
                    "listed_diff": 0,
                    "roles_diff": 0,
                    "combat_crew_total": 0,
                    "combat_gdzs_total": 0,
                },
                "state_hashes": None,
                "statuses": VEHICLE_STATUSES,
                "redeploy_allowed_statuses": sorted(REDEPLOY_ALLOWED_STATUSES),
                "same_pso_psch": [],
                "other_pso_psch": [],
                "can_return_ids": set(),
                "conflict_details": None,
                "conflict_vids": set(),
                "error_vid": None,
                "error_vids": set(),
                "error_msg": error_msg,
                "error_msgs": error_msgs or ([error_msg] if error_msg else []),
                "ok_msg": ok_msg,
                "today_iso": get_now_msk().date().isoformat(),
            }
        )
        return templates.TemplateResponse(request, "psch.html", ctx, status_code=status_code)

    if not report:
        report = build_empty_psch_report(psch, selected_date)

    working, outgoing = get_unit_fleet(
        db, psch.id, selected_date, cur_date, prefer_snapshot=is_archive
    )
    state_hashes = (
        compute_psch_state_hashes(db, report, working, outgoing)
        if not is_archive and can_edit_psch(user, psch)
        else None
    )

    report_view: Any
    if override_form is not None and not is_archive:
        report_view, working_view = apply_form_overrides(
            report,
            working,
            override_form,
            skip_vids=skip_vids,
            skip_report=skip_report,
        )
    else:
        report_view, working_view = report, working

    balances = compute_balances(report_view, working_view)

    # Список принимающих ПСЧ: для диспетчеров ПСЧ/ПСО строго своё ПСО, для ADMIN — все ПСО
    all_psch = db.scalars(
        select(Unit)
        .where(Unit.unit_type == "PSCH", Unit.is_active.is_(True), Unit.id != psch.id)
        .order_by(Unit.sort_order, Unit.id)
    ).all()
    same_pso_psch = [u for u in all_psch if u.parent_id == psch.parent_id]
    other_pso_psch = (
        [u for u in all_psch if u.parent_id != psch.parent_id] if user.role == "ADMIN" else []
    )

    can_return_ids: set[int] = set()
    if not is_archive and user.role != "VIEWER":
        unit_cache: dict[int, Unit] = {}
        for row in working + outgoing:
            if row.redeployment_id:
                red = db.get(Redeployment, row.redeployment_id)
                if red and red.status == "ACTIVE":
                    if red.from_unit_id not in unit_cache:
                        u_from = db.get(Unit, red.from_unit_id)
                        if u_from:
                            unit_cache[red.from_unit_id] = u_from
                    if red.to_unit_id not in unit_cache:
                        u_to = db.get(Unit, red.to_unit_id)
                        if u_to:
                            unit_cache[red.to_unit_id] = u_to
                    u_from = unit_cache.get(red.from_unit_id)
                    u_to = unit_cache.get(red.to_unit_id)
                    if u_from and u_to and can_cancel_redeployment(user, u_from, u_to):
                        can_return_ids.add(row.redeployment_id)

    pso_id = report.pso_unit_id if report and report.pso_unit_id else psch.parent_id
    pso = db.get(Unit, pso_id) if pso_id else None

    ctx = _build_sidebar_context(
        db,
        user,
        selected_date,
        active_unit_id=psch.id,
        active_section="psch",
        skip_init=True,
    )
    ctx.update(
        {
            "csrf_token": request.state.csrf_token,
            "unit": psch,
            "pso": pso,
            "report": report_view,
            "responsible_officer": (
                report_view.responsible_officer
                if report_view.responsible_officer is not None
                else state_hashes["responsible_officer"]
                if state_hashes
                else psch_responsible_officer(db, report)
            ),
            "no_archive_data": False,
            "revisions_count": count_psch_revisions(db, psch.id),
            "working": working_view,
            "draft": db.get(
                ReportDraft, (user.id, psch.id, selected_date, request.state.session_hash)
            )
            if not is_archive and override_form is None and can_edit_psch(user, psch)
            else None,
            "outgoing": outgoing,
            "balances": balances,
            "state_hashes": state_hashes,
            "statuses": VEHICLE_STATUSES,
            "redeploy_allowed_statuses": sorted(REDEPLOY_ALLOWED_STATUSES),
            "same_pso_psch": same_pso_psch,
            "other_pso_psch": other_pso_psch,
            "can_return_ids": can_return_ids,
            "conflict_details": conflict_details,
            "conflict_vids": conflict_vids or set(),
            "error_vid": error_vid,
            "error_vids": error_vids or ({error_vid} if error_vid is not None else set()),
            "error_msg": error_msg,
            "error_msgs": error_msgs or ([error_msg] if error_msg else []),
            "ok_msg": ok_msg,
            "today_iso": get_now_msk().date().isoformat(),
        }
    )
    return templates.TemplateResponse(request, "psch.html", ctx, status_code=status_code)


@router.get("/psch/{unit_id}", response_class=HTMLResponse)
def psch_view(
    request: Request,
    unit_id: int,
    date: str | None = None,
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
    selected_date = _parse_query_date(date, cur_date, clamp_max=cur_date)
    ok_msg = OK_MESSAGES.get(ok or "")
    return _render_psch_page(request, db, user, psch, selected_date, ok_msg=ok_msg)


@router.get("/psch/{unit_id}/history", response_class=HTMLResponse)
def psch_history_view(
    request: Request,
    unit_id: int,
    date: str | None = None,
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
    filter_date = (
        _parse_query_date(date, cur_date, clamp_max=cur_date) if (date and date.strip()) else None
    )
    revisions = get_psch_revisions(db, psch.id, filter_date=filter_date)
    revisions_count = count_psch_revisions(db, psch.id)
    ctx = _build_sidebar_context(
        db,
        user,
        filter_date or cur_date,
        active_unit_id=psch.id,
        active_section="psch_history",
    )
    ctx.update(
        {
            "csrf_token": request.state.csrf_token,
            "unit": psch,
            "revisions": revisions,
            "revisions_count": revisions_count,
            "filter_date_iso": filter_date.isoformat() if filter_date else "",
        }
    )
    return templates.TemplateResponse(request, "psch_history.html", ctx)


@router.post("/psch/{unit_id}/submit", response_class=HTMLResponse)
async def psch_submit(request: Request, unit_id: int):
    if not request.cookies.get(SESSION_COOKIE):
        raise HTTPException(status_code=401, detail="Требуется авторизация")
    check_form_body_size(request)
    fields = dict(await request.form())
    return await run_in_threadpool(_psch_submit, request, fields, unit_id)


def _psch_submit(request, form_dict, unit_id):
    with SessionLocal() as db:
        user = require_user(request, db)
        psch = db.get(Unit, unit_id)
        if not psch or psch.unit_type != "PSCH":
            raise HTTPException(status_code=404, detail="ПСЧ не найдена")
        if not can_edit_psch(user, psch):
            raise HTTPException(status_code=403, detail="Нет прав на подачу за эту часть")

        verify_csrf(request, form_dict.get("csrf_token"))

        cur_date = get_current_duty_date()
        duty_date = _parse_query_date(
            str(form_dict.get("duty_date", "")), cur_date, clamp_max=cur_date
        )
        try:
            submit_psch_report(
                db, unit_id, duty_date, form_dict, user, session_hash=request.state.session_hash
            )
        except FormConflictError as exc:
            now_cur = get_current_duty_date()
            skip_vids = exc.arrived_vids | exc.changed_vids
            return _render_psch_page(
                request,
                db,
                user,
                psch,
                now_cur,
                error_msg=exc.detail,
                status_code=exc.status_code,
                override_form=form_dict,
                skip_vids=skip_vids,
                skip_report=exc.report_changed,
                conflict_details=exc.conflict_details,
                conflict_vids=skip_vids,
            )
        except FormValidationError as exc:
            now_cur = get_current_duty_date()
            if duty_date < now_cur:
                prev_rep = db.scalars(
                    select(DailyReport).where(
                        DailyReport.unit_id == unit_id,
                        DailyReport.duty_date == duty_date,
                    )
                ).first()
                prev_fleet, _ = get_unit_fleet(
                    db,
                    unit_id,
                    duty_date,
                    current_duty_date=now_cur,
                    prefer_snapshot=True,
                )
                carry_form = extract_rollover_carry_form(prev_rep, prev_fleet, form_dict)
                return _render_psch_page(
                    request,
                    db,
                    user,
                    psch,
                    now_cur,
                    error_msg=(
                        "Сменились дежурные сутки (09:00). Изменённые вами поля перенесены "
                        "на экран текущих суток без перезаписи заступившего караула — "
                        "проверьте данные и подайте записку."
                    ),
                    status_code=409,
                    override_form=carry_form,
                )
            return _render_psch_page(
                request,
                db,
                user,
                psch,
                duty_date,
                error_msg=exc.detail,
                status_code=exc.status_code,
                override_form=form_dict,
                error_vid=exc.error_vid,
                error_msgs=exc.errors,
                error_vids=exc.error_vids,
            )
        except (DomainError, HTTPException) as exc:
            return _render_psch_page(
                request,
                db,
                user,
                psch,
                duty_date,
                error_msg=exc.detail,
                status_code=exc.status_code,
                override_form=form_dict,
            )
        except Exception:
            logger.exception("Ошибка сохранения ПСЧ %s", unit_id)
            return _render_psch_page(
                request,
                db,
                user,
                psch,
                duty_date,
                error_msg="Внутренняя ошибка сервера при сохранении. Повторите попытку.",
                status_code=500,
                override_form=form_dict,
            )

        return RedirectResponse(
            f"/psch/{unit_id}?date={duty_date.isoformat()}&ok=1", status_code=303
        )


@router.post("/psch/{unit_id}/draft")
def save_draft(
    request: Request,
    unit_id: int,
    duty_date: dt.date,
    fields: dict[str, tuple[str, str]],
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    verify_csrf(request, None)
    unit = db.get(Unit, unit_id)
    if not unit or unit.unit_type != "PSCH" or not unit.is_active or not can_edit_psch(user, unit):
        raise HTTPException(403, "Нет прав на черновик части")
    if duty_date != get_current_duty_date():
        raise HTTPException(409, "Сменились дежурные сутки. Ввод остался на экране.")
    if len(fields) > 4000 or any(
        len(key) > 100 or max(map(len, pair)) > 2000 for key, pair in fields.items()
    ):
        raise HTTPException(400, "Слишком большой черновик")
    with write_lock(db, [unit_id]):
        if duty_date != get_current_duty_date():
            raise HTTPException(409, "Сменились дежурные сутки")
        if not fields:
            db.execute(
                delete(ReportDraft).where(
                    ReportDraft.user_id == user.id,
                    ReportDraft.session_hash == request.state.session_hash,
                    ReportDraft.unit_id == unit_id,
                    ReportDraft.duty_date == duty_date,
                )
            )
        else:
            db.merge(
                ReportDraft(
                    user_id=user.id,
                    unit_id=unit_id,
                    duty_date=duty_date,
                    session_hash=request.state.session_hash,
                    fields=fields,
                )
            )
        db.commit()
    return {"saved": True}


@router.post("/psch/{unit_id}/draft/clear")
def clear_draft(
    request: Request,
    unit_id: int,
    duty_date: dt.date,
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    verify_csrf(request, None)
    unit = db.get(Unit, unit_id)
    if not unit or unit.unit_type != "PSCH" or not unit.is_active or not can_edit_psch(user, unit):
        raise HTTPException(403, "Нет прав на черновик части")
    with write_lock(db, [unit_id]):
        db.execute(
            delete(ReportDraft).where(
                ReportDraft.user_id == user.id,
                ReportDraft.session_hash == request.state.session_hash,
                ReportDraft.unit_id == unit_id,
                ReportDraft.duty_date == duty_date,
            )
        )
        db.commit()
    return {"cleared": True}


@router.post("/psch/{unit_id}/redeploy")
def psch_redeploy(
    request: Request,
    unit_id: int,
    csrf_token: str = Form(...),
    vehicle_id: int = Form(...),
    to_unit_id: int = Form(...),
    end_duty_date: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    verify_csrf(request, csrf_token)
    psch = db.get(Unit, unit_id)
    if not psch or psch.unit_type != "PSCH":
        raise HTTPException(status_code=404, detail="ПСЧ не найдена")
    if not psch.is_active:
        raise HTTPException(status_code=403, detail="Подразделение отключено")
    if not can_edit_psch(user, psch):
        raise HTTPException(status_code=403, detail="Нет прав на передачу техники этой части")

    cur_date = get_current_duty_date()
    try:
        veh = db.get(Vehicle, vehicle_id)
        if not veh or veh.home_unit_id != unit_id or not veh.is_active:
            raise HTTPException(status_code=400, detail="Машина не принадлежит этой части")

        end_d = _parse_date_strict(end_duty_date) if end_duty_date.strip() else None

        create_redeployment(db, vehicle_id, to_unit_id, end_d, user)
    except (DomainError, HTTPException) as exc:
        return _render_psch_page(
            request,
            db,
            user,
            psch,
            cur_date,
            error_msg=exc.detail,
            status_code=exc.status_code,
        )

    return RedirectResponse(f"/psch/{unit_id}?ok=redeploy", status_code=303)


@router.post("/redeployments/{red_id}/return")
def redeploy_return(
    request: Request,
    red_id: int,
    csrf_token: str = Form(...),
    redirect_unit_id: int = Form(...),
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    verify_csrf(request, csrf_token)

    if user.role == "VIEWER":
        raise HTTPException(status_code=403, detail="Нет прав на возврат техники")

    red = db.get(Redeployment, red_id)
    if not red:
        raise HTTPException(status_code=404, detail="Передача техники не найдена")

    redir_psch = db.get(Unit, redirect_unit_id)
    if not redir_psch or redir_psch.unit_type != "PSCH" or not can_view_unit(user, redir_psch):
        redir_psch = db.get(Unit, red.from_unit_id)
        if not redir_psch or not can_view_unit(user, redir_psch):
            redir_psch = db.get(Unit, red.to_unit_id)

    cur_date = get_current_duty_date()
    try:
        cancel_redeployment(db, red_id, user)
    except (DomainError, HTTPException) as exc:
        if redir_psch and can_view_unit(user, redir_psch):
            return _render_psch_page(
                request,
                db,
                user,
                redir_psch,
                cur_date,
                error_msg=exc.detail,
                status_code=exc.status_code,
            )
        raise

    if redir_psch and can_view_unit(user, redir_psch):
        return RedirectResponse(f"/psch/{redir_psch.id}?ok=returned", status_code=303)
    return RedirectResponse("/", status_code=303)
