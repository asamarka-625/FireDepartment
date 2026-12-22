"""Вход, выход и начальная страница по роли."""

import datetime as dt

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    check_rate_limit,
    clear_session_cookie,
    get_client_ip,
    get_current_user,
    hash_password,
    set_session_cookie,
    verify_csrf,
    verify_origin,
    verify_password,
)
from app.models import (
    LoginAttempt,
    ReportDraft,
    Unit,
    User,
)
from app.routers.common import templates

router = APIRouter()


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    return "User-agent: *\nDisallow: /\n"


def _safe_next(raw: str | None) -> str:
    val = (raw or "").strip()
    if (
        val.startswith("/")
        and not val.startswith("//")
        and not val.startswith("/login")
        and not val.startswith("/logout")
    ):
        return val
    return ""


@router.get("/admin/login")
def admin_login_entry():
    return RedirectResponse("/login?next=/admin/", status_code=303)


@router.get("/admin/logout")
def admin_entry():
    return RedirectResponse("/", status_code=303)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "", db: Session = Depends(get_db)):
    next_url = _safe_next(next)
    if get_current_user(request, db):
        return RedirectResponse(next_url or "/", status_code=303)
    return templates.TemplateResponse(
        request, "login.html", {"error": None, "username": "", "next": next_url}
    )


@router.post("/login")
def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    next: str = Form(""),
    db: Session = Depends(get_db),
):
    verify_origin(request)
    ip = get_client_ip(request)
    uname = username.strip()
    next_url = _safe_next(next)
    check_rate_limit(db, ip, uname.casefold())
    user = db.scalars(
        select(User).where(func.lower(User.username) == uname.lower()).with_for_update()
    ).first()
    if not user or not user.is_active or not verify_password(password, user.password_hash):
        db.add(
            LoginAttempt(
                ip=ip,
                username_norm=uname.casefold()[:80],
                created_at=dt.datetime.now(dt.UTC),
            )
        )
        db.commit()
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "error": "Неверный логин или пароль",
                "username": uname,
                "next": next_url,
            },
            status_code=401,
        )

    db.execute(
        delete(LoginAttempt).where(
            LoginAttempt.ip == ip, LoginAttempt.username_norm == uname.casefold()
        )
    )
    if user.password_hash.startswith("$2"):
        user.password_hash = hash_password(password)
    resp = RedirectResponse(next_url or "/", status_code=303)
    set_session_cookie(db, resp, request, user)
    return resp


@router.post("/logout")
def logout(request: Request, csrf_token: str = Form(""), db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user:
        verify_csrf(request, csrf_token)
        session_hash = getattr(request.state, "session_hash", "")
        if session_hash:
            db.execute(
                delete(ReportDraft).where(
                    ReportDraft.user_id == user.id,
                    ReportDraft.session_hash == session_hash,
                )
            )
            db.commit()
    resp = RedirectResponse("/login", status_code=303)
    clear_session_cookie(db, resp, request)
    return resp


@router.get("/")
def home(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    if user.role == "PSCH_DISPATCHER" and user.unit_id:
        return RedirectResponse(f"/psch/{user.unit_id}", status_code=303)
    if user.role in ("PSO_DISPATCHER", "VIEWER") and user.unit_id:
        return RedirectResponse(f"/pso/{user.unit_id}", status_code=303)
    first_psch = db.scalars(
        select(Unit)
        .where(Unit.unit_type == "PSCH", Unit.is_active.is_(True))
        .order_by(Unit.sort_order, Unit.id)
        .limit(1)
    ).first()
    if first_psch:
        return RedirectResponse(f"/psch/{first_psch.id}", status_code=303)
    first_pso = db.scalars(
        select(Unit)
        .where(Unit.unit_type == "PSO", Unit.is_active.is_(True))
        .order_by(Unit.sort_order, Unit.id)
        .limit(1)
    ).first()
    if first_pso:
        return RedirectResponse(f"/pso/{first_pso.id}", status_code=303)
    raise HTTPException(status_code=404, detail="Подразделения не найдены")
