"""Сводка и реквизиты отряда (ПСО)."""

import datetime as dt
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload
from starlette.concurrency import run_in_threadpool

from app.core import database as db_mod
from app.core.database import get_db, write_lock
from app.core.security import (
    SESSION_COOKIE,
    can_edit_pso,
    can_view_unit,
    get_current_user,
    require_user,
    verify_csrf,
)
from app.domain.enums import UnitType
from app.domain.exceptions import DomainError
from app.domain.personnel import compute_balances
from app.domain.vehicles import normalize_multiline_text
from app.models import (
    VEHICLE_STATUSES,
    DailyReport,
    PsoDailyMeta,
    Unit,
    User,
)
from app.routers.common import (
    OK_MESSAGES,
    _build_sidebar_context,
    _parse_query_date,
    check_form_body_size,
    logger,
    templates,
)
from app.schemas.report import (
    FormConflictError,
    FormValidationError,
    PsoMetaFormView,
)
from app.services.duty import (
    build_empty_psch_report,
    ensure_duty_day_initialized,
    get_current_duty_date,
    get_now_msk,
)
from app.services.fleet import (
    compute_psch_state_hashes,
    compute_pso_meta_hash,
    get_fleet_from_loaded_report,
    get_unit_fleet,
)
from app.services.report_form import apply_form_overrides
from app.services.reports import submit_pso_fleet_report

router = APIRouter()


def _default_pso_meta(pso: Unit, selected_date: dt.date) -> PsoDailyMeta:
    return PsoDailyMeta(
        pso_unit_id=pso.id,
        duty_date=selected_date,
        responsible_officer=f"{pso.approver_title} {pso.approver_fio}".strip(),
        od_pus="ОД ПУС",
        pso_short_name=pso.short_name,
        pso_approver_title=pso.approver_title,
        pso_approver_fio=pso.approver_fio,
        sign_psch_id=pso.head_psch_id,
    )


def _render_pso_page(
    request: Request,
    db: Session,
    user: User,
    pso: Unit,
    selected_date: dt.date,
    ok_msg: str | None = None,
    error_msg: str | None = None,
    status_code: int = 200,
    override_meta: dict[str, Any] | None = None,
    override_fleet_form: dict[str, Any] | None = None,
    fleet_error_msgs: list[str] | None = None,
    fleet_error_vids: set[int] | None = None,
    skip_init: bool = False,
):
    cur_date = get_current_duty_date()
    if not skip_init:
        ensure_duty_day_initialized(db, cur_date)
    is_archive = selected_date < cur_date

    if is_archive:
        effective_pso = func.coalesce(DailyReport.pso_unit_id, Unit.parent_id)
        children = db.scalars(
            select(Unit)
            .join(DailyReport, DailyReport.unit_id == Unit.id)
            .where(
                Unit.unit_type == UnitType.PSCH,
                DailyReport.duty_date == selected_date,
                effective_pso == pso.id,
            )
            .order_by(Unit.sort_order, Unit.id)
        ).all()
    else:
        children = db.scalars(
            select(Unit)
            .where(
                Unit.parent_id == pso.id,
                Unit.is_active.is_(True),
                Unit.participates_in_report.is_(True),
            )
            .order_by(Unit.sort_order, Unit.id)
        ).all()

    child_ids = [ch.id for ch in children]
    reports_map = (
        {
            r.unit_id: r
            for r in db.scalars(
                select(DailyReport)
                .options(joinedload(DailyReport.vehicles))
                .where(
                    DailyReport.unit_id.in_(child_ids),
                    DailyReport.duty_date == selected_date,
                )
            )
            .unique()
            .all()
        }
        if child_ids
        else {}
    )

    rows = []
    for ch in children:
        rep = reports_map.get(ch.id)
        working, _ = get_fleet_from_loaded_report(rep)
        bal = (
            compute_balances(rep, working)
            if (rep and rep.is_submitted)
            else {"combat_crew_total": 0, "combat_gdzs_total": 0}
        )
        rows.append({"unit": ch, "report": rep, "balances": bal})

    meta = db.scalars(
        select(PsoDailyMeta).where(
            PsoDailyMeta.pso_unit_id == pso.id,
            PsoDailyMeta.duty_date == selected_date,
        )
    ).first() or _default_pso_meta(pso, selected_date)
    meta_orig_hash = compute_pso_meta_hash(meta)

    meta_view: Any = meta
    if override_meta is not None:
        raw_sign = str(override_meta.get("sign_psch_id", "")).strip()
        meta_view = PsoMetaFormView(
            pso_unit_id=pso.id,
            duty_date=selected_date,
            responsible_officer=str(override_meta.get("responsible_officer", "")),
            od_pus=str(override_meta.get("od_pus", "")),
            pso_approver_title=str(
                override_meta.get("pso_approver_title", meta.pso_approver_title)
            ),
            pso_approver_fio=str(override_meta.get("pso_approver_fio", meta.pso_approver_fio)),
            sign_psch_id=int(raw_sign) if raw_sign.isdigit() else meta.sign_psch_id,
        )

    pso_report = db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == pso.id,
            DailyReport.duty_date == selected_date,
        )
    ).first()
    pso_working, _ = get_unit_fleet(db, pso.id, selected_date, cur_date, prefer_snapshot=is_archive)
    pso_fleet_hashes = None
    if not is_archive and can_edit_pso(user, pso) and pso_working:
        rep_for_hash = pso_report or build_empty_psch_report(pso, selected_date)
        rep_for_hash.pso_unit_id = pso.id
        pso_fleet_hashes = compute_psch_state_hashes(db, rep_for_hash, pso_working, [])

    pso_working_view = pso_working
    if override_fleet_form is not None and not is_archive and pso_working:
        rep_base = pso_report or build_empty_psch_report(pso, selected_date)
        _, pso_working_view = apply_form_overrides(
            rep_base, pso_working, override_fleet_form, skip_report=True
        )

    ctx = _build_sidebar_context(
        db,
        user,
        selected_date,
        active_unit_id=pso.id,
        active_section="pso",
        skip_init=True,
    )
    ctx.update(
        {
            "csrf_token": request.state.csrf_token,
            "pso": pso,
            "children": children,
            "rows": rows,
            "meta": meta_view,
            "meta_orig_hash": meta_orig_hash,
            "can_edit": not is_archive and can_edit_pso(user, pso),
            "pso_report": pso_report,
            "pso_working": pso_working_view,
            "pso_fleet_hashes": pso_fleet_hashes,
            "statuses": VEHICLE_STATUSES,
            "today_iso": get_now_msk().date().isoformat(),
            "fleet_error_msgs": fleet_error_msgs or [],
            "fleet_error_vids": fleet_error_vids or set(),
            "ok_msg": ok_msg,
            "error_msg": error_msg,
        }
    )
    return templates.TemplateResponse(request, "pso.html", ctx, status_code=status_code)


@router.get("/pso/{pso_id}", response_class=HTMLResponse)
def pso_view(
    request: Request,
    pso_id: int,
    date: str | None = None,
    ok: str | None = None,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    pso = db.get(Unit, pso_id)
    if not pso or pso.unit_type != UnitType.PSO:
        raise HTTPException(status_code=404, detail="ПСО не найдено")
    if not can_view_unit(user, pso):
        raise HTTPException(status_code=403, detail="Нет доступа к экрану этого ПСО")

    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    selected_date = _parse_query_date(date, cur_date, clamp_max=cur_date)
    return _render_pso_page(
        request,
        db,
        user,
        pso,
        selected_date,
        ok_msg=OK_MESSAGES.get(ok or ""),
        skip_init=True,
    )


@router.post("/pso/{pso_id}/meta")
def pso_meta_submit(
    request: Request,
    pso_id: int,
    csrf_token: str = Form(...),
    duty_date: str = Form(""),
    meta_orig_hash: str = Form(""),
    responsible_officer: str = Form(""),
    od_pus: str = Form(""),
    pso_approver_title: str | None = Form(None),
    pso_approver_fio: str | None = Form(None),
    sign_psch_id: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    verify_csrf(request, csrf_token)
    pso = db.get(Unit, pso_id)
    if not pso or pso.unit_type != UnitType.PSO:
        raise HTTPException(status_code=404, detail="ПСО не найдено")
    if not pso.is_active:
        raise HTTPException(status_code=403, detail="Подразделение отключено")
    if not can_edit_pso(user, pso):
        raise HTTPException(status_code=403, detail="Нет прав на редактирование ПСО")

    cur_date = get_current_duty_date()
    ensure_duty_day_initialized(db, cur_date)
    sel_date = _parse_query_date(duty_date, cur_date, clamp_max=cur_date)
    app_title_clean = (
        pso_approver_title.strip() if pso_approver_title is not None else pso.approver_title
    )
    app_fio_clean = pso_approver_fio.strip() if pso_approver_fio is not None else pso.approver_fio
    form_override = {
        "responsible_officer": responsible_officer,
        "od_pus": od_pus,
        "pso_approver_title": app_title_clean,
        "pso_approver_fio": app_fio_clean,
        "sign_psch_id": sign_psch_id,
    }
    if sel_date != cur_date:
        return _render_pso_page(
            request,
            db,
            user,
            pso,
            sel_date,
            error_msg="Архивные сутки открыты только для просмотра",
            status_code=400,
            override_meta=form_override,
            skip_init=True,
        )

    sign_id = int(sign_psch_id) if sign_psch_id.strip().isdigit() else pso.head_psch_id
    if sign_id is not None:
        sign_u = db.get(Unit, sign_id)
        if not sign_u or sign_u.unit_type != UnitType.PSCH or sign_u.parent_id != pso.id:
            return _render_pso_page(
                request,
                db,
                user,
                pso,
                sel_date,
                error_msg="Головная ПСЧ для подписи должна относиться к этому ПСО.",
                status_code=400,
                override_meta=form_override,
                skip_init=True,
            )

    resp_clean = normalize_multiline_text(responsible_officer).upper()
    od_clean = od_pus.strip()
    for val, max_len, lbl in (
        (resp_clean, 1000, "Ответственный по отряду"),
        (od_clean, 120, "ОД ПУС"),
        (app_title_clean, 200, "Должность утверждающего"),
        (app_fio_clean, 120, "ФИО утверждающего"),
    ):
        if len(val) > max_len:
            return _render_pso_page(
                request,
                db,
                user,
                pso,
                sel_date,
                error_msg=f"Поле «{lbl}» не может превышать {max_len} символов.",
                status_code=400,
                override_meta=form_override,
                skip_init=True,
            )

    with write_lock(db, [pso.id]):
        if sel_date != get_current_duty_date():
            return _render_pso_page(
                request,
                db,
                user,
                pso,
                get_current_duty_date(),
                error_msg="Сменились дежурные сутки (09:00). Проверьте данные и сохраните снова.",
                status_code=409,
                override_meta=form_override,
                skip_init=True,
            )
        meta = db.scalars(
            select(PsoDailyMeta).where(
                PsoDailyMeta.pso_unit_id == pso.id,
                PsoDailyMeta.duty_date == sel_date,
            )
        ).first()
        cur_hash = compute_pso_meta_hash(meta or _default_pso_meta(pso, sel_date))
        sent_hash = meta_orig_hash.strip()
        if sent_hash != cur_hash:
            return _render_pso_page(
                request,
                db,
                user,
                pso,
                sel_date,
                error_msg=(
                    "Реквизиты ПСО изменились в базе, пока форма была открыта. "
                    "Показаны актуальные данные — проверьте их и сохраните снова."
                ),
                status_code=409,
                skip_init=True,
            )
        if not meta:
            meta = PsoDailyMeta(pso_unit_id=pso.id, duty_date=sel_date)
            db.add(meta)

        meta.responsible_officer = resp_clean
        meta.od_pus = od_clean
        meta.pso_short_name = pso.short_name
        meta.pso_approver_title = app_title_clean
        meta.pso_approver_fio = app_fio_clean
        meta.sign_psch_id = sign_id
        db.commit()
    return RedirectResponse(f"/pso/{pso_id}?date={sel_date.isoformat()}&ok=pso", status_code=303)


@router.post("/pso/{pso_id}/fleet", response_class=HTMLResponse)
async def pso_fleet_submit(request: Request, pso_id: int):
    if not request.cookies.get(SESSION_COOKIE):
        raise HTTPException(status_code=401, detail="Требуется авторизация")
    check_form_body_size(request)
    fields = dict(await request.form())
    return await run_in_threadpool(_pso_fleet_submit, request, fields, pso_id)


def _pso_fleet_submit(request: Request, form_dict: dict[str, Any], pso_id: int):
    with db_mod.SessionLocal() as db:
        user = require_user(request, db)
        pso = db.get(Unit, pso_id)
        if not pso or pso.unit_type != UnitType.PSO:
            raise HTTPException(status_code=404, detail="ПСО не найдено")
        if not pso.is_active:
            raise HTTPException(status_code=403, detail="Подразделение отключено")
        if not can_edit_pso(user, pso):
            raise HTTPException(status_code=403, detail="Нет прав на редактирование техники ПСО")

        verify_csrf(request, form_dict.get("csrf_token"))

        cur_date = get_current_duty_date()
        sel_date = _parse_query_date(
            str(form_dict.get("duty_date", "")), cur_date, clamp_max=cur_date
        )
        try:
            submit_pso_fleet_report(db, pso_id, sel_date, form_dict, user)
        except FormConflictError as exc:
            return _render_pso_page(
                request,
                db,
                user,
                pso,
                get_current_duty_date(),
                error_msg=exc.detail,
                status_code=exc.status_code,
                fleet_error_msgs=exc.conflict_details,
                fleet_error_vids=exc.arrived_vids | exc.changed_vids,
            )
        except FormValidationError as exc:
            return _render_pso_page(
                request,
                db,
                user,
                pso,
                sel_date,
                error_msg=exc.detail,
                status_code=exc.status_code,
                override_fleet_form=form_dict,
                fleet_error_msgs=exc.errors,
                fleet_error_vids=exc.error_vids,
            )
        except (DomainError, HTTPException) as exc:
            return _render_pso_page(
                request,
                db,
                user,
                pso,
                sel_date,
                error_msg=exc.detail,
                status_code=exc.status_code,
                override_fleet_form=form_dict,
            )
        except Exception:
            logger.exception("Ошибка сохранения техники ПСО %s", pso_id)
            return _render_pso_page(
                request,
                db,
                user,
                pso,
                sel_date,
                error_msg="Внутренняя ошибка сервера при сохранении техники ПСО.",
                status_code=500,
                override_fleet_form=form_dict,
            )

        return RedirectResponse(
            f"/pso/{pso_id}?date={sel_date.isoformat()}&ok=pso_fleet", status_code=303
        )
