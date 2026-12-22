"""Аутентификация, сессии, CSRF и проверка прав доступа."""

import datetime as dt
import hashlib
import secrets

import bcrypt
from argon2 import PasswordHasher
from fastapi import HTTPException, Request, Response
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core import config
from app.domain.enums import UnitType, UserRole
from app.models import LoginAttempt, Unit, User, UserSession

SESSION_COOKIE = "stroyevaya_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 7  # 7 дней

_hasher = PasswordHasher()

ROLE_LABELS = {
    "ADMIN": "Администратор",
    "PSO_DISPATCHER": "Диспетчер ПСО",
    "PSCH_DISPATCHER": "Диспетчер ПСЧ",
    "VIEWER": "Только просмотр",
}

HISTORY_AUTHOR_LABELS = {
    "PSCH_DISPATCHER": "Диспетчер",
    "PSO_DISPATCHER": "Отряд",
    "ADMIN": "ОМиП",
    "VIEWER": "Наблюдатель",
}


def author_label(user: User | None) -> str:
    """Возвращает обезличенную подпись автора изменений по уровню учётной записи."""
    if user is None:
        return "—"
    return HISTORY_AUTHOR_LABELS.get(user.role, "—")


def hash_password(plain: str) -> str:
    return _hasher.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    if not hashed:
        return False
    try:
        if hashed.startswith("$argon2"):
            return _hasher.verify(hashed, plain)
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


def _password_marker(password_hash: str) -> str:
    """Короткий отпечаток хэша пароля для мгновенного отзыва старых сессий при его смене."""
    return hashlib.sha256((password_hash or "").encode("utf-8")).hexdigest()[:16]


def verify_origin(request: Request) -> None:
    from urllib.parse import urlsplit

    origin = request.headers.get("origin") or request.headers.get("referer", "")
    if origin and urlsplit(origin).netloc != request.url.netloc:
        raise HTTPException(403, "Недопустимый источник запроса")


def get_client_ip(request: Request) -> str:
    if request.client:
        return request.client.host
    return "unknown"


def check_rate_limit(db: Session, ip: str, username: str) -> None:
    """Проверяет лимит неудачных попыток входа и фиксирует очистку устаревших записей."""
    cutoff = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=10)
    db.execute(delete(LoginAttempt).where(LoginAttempt.created_at < cutoff))
    db.commit()
    base = select(func.count()).select_from(LoginAttempt).where(LoginAttempt.ip == ip)
    user_cnt = int(db.scalar(base.where(LoginAttempt.username_norm == username)) or 0)
    ip_cnt = int(db.scalar(base) or 0)
    if user_cnt >= 10 or ip_cnt >= 100:
        raise HTTPException(429, "Слишком много попыток входа. Повторите через 10 минут.")


def is_https_request(request: Request) -> bool:
    return request.url.scheme == "https"


def _session_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def set_session_cookie(db: Session, response: Response, request: Request, user: User) -> None:
    raw = secrets.token_urlsafe(32)
    expires = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=SESSION_MAX_AGE)
    db.add(
        UserSession(
            token_hash=_session_key(raw),
            user_id=user.id,
            password_marker=_password_marker(user.password_hash),
            csrf_token=secrets.token_urlsafe(32),
            expires_at=expires,
        )
    )
    db.commit()
    response.set_cookie(
        SESSION_COOKIE,
        raw,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        secure=config.SECURE_COOKIES and is_https_request(request),
        samesite="lax",
    )


def clear_session_cookie(db: Session, response: Response, request: Request) -> None:
    raw = request.cookies.get(SESSION_COOKIE)
    session = db.get(UserSession, _session_key(raw)) if raw else None
    if session:
        session.revoked_at = dt.datetime.now(dt.UTC)
        db.commit()
    response.delete_cookie(
        SESSION_COOKIE,
        httponly=True,
        samesite="lax",
        secure=config.SECURE_COOKIES and is_https_request(request),
    )


def get_current_user(request: Request, db: Session) -> User | None:
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        return None
    session = db.scalar(
        select(UserSession).where(
            UserSession.token_hash == _session_key(raw),
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > dt.datetime.now(dt.UTC),
        )
    )
    if not session:
        return None
    user = db.get(User, session.user_id)
    if (
        not user
        or not user.is_active
        or not secrets.compare_digest(session.password_marker, _password_marker(user.password_hash))
    ):
        return None
    request.state.session_hash = session.token_hash
    request.state.csrf_token = session.csrf_token
    return user


def require_user(request: Request, db: Session) -> User:
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Требуется авторизация")
    return user


def verify_csrf(request: Request, form_token: str | None) -> None:
    expected = getattr(request.state, "csrf_token", None)
    provided = form_token or request.headers.get("X-CSRF-Token")
    if not expected or not provided or not secrets.compare_digest(expected, provided):
        raise HTTPException(
            status_code=403, detail="Недействительный CSRF-токен. Обновите страницу."
        )


def get_user_scope(user: User) -> tuple[str, int | None]:
    """Возвращает уровень доступа пользователя и идентификатор привязанного подразделения."""
    if user.role == UserRole.ADMIN:
        return "garrison", None
    if user.role == UserRole.VIEWER:
        if user.unit_id is None:
            return "garrison", None
        return "pso", user.unit_id
    if user.role == UserRole.PSO_DISPATCHER:
        return ("pso", user.unit_id) if user.unit_id else ("none", None)
    if user.role == UserRole.PSCH_DISPATCHER:
        return ("psch", user.unit_id) if user.unit_id else ("none", None)
    return "none", None


def can_view_garrison(user: User) -> bool:
    return get_user_scope(user)[0] == "garrison"


def can_view_unit(user: User, unit: Unit) -> bool:
    scope, scope_uid = get_user_scope(user)
    if scope == "garrison":
        return True
    if scope == "pso":
        if unit.unit_type == UnitType.PSO:
            return unit.id == scope_uid
        return unit.unit_type == UnitType.PSCH and unit.parent_id == scope_uid
    if scope == "psch":
        return unit.unit_type == UnitType.PSCH and unit.id == scope_uid
    return False


def can_edit_psch(user: User, psch: Unit) -> bool:
    if psch.unit_type != UnitType.PSCH or user.role == UserRole.VIEWER:
        return False
    return can_view_unit(user, psch)


def can_edit_pso(user: User, pso: Unit) -> bool:
    if pso.unit_type != UnitType.PSO:
        return False
    if user.role == UserRole.ADMIN:
        return True
    return user.role == UserRole.PSO_DISPATCHER and pso.id == user.unit_id


def can_redeploy_between(user: User, from_unit: Unit, to_unit: Unit) -> bool:
    if from_unit.unit_type != UnitType.PSCH or to_unit.unit_type != UnitType.PSCH:
        return False
    if user.role == UserRole.ADMIN:
        return True
    if user.role == UserRole.PSO_DISPATCHER:
        return from_unit.parent_id == user.unit_id and to_unit.parent_id == user.unit_id
    if user.role == UserRole.PSCH_DISPATCHER:
        return (
            from_unit.id == user.unit_id
            and from_unit.parent_id is not None
            and to_unit.parent_id == from_unit.parent_id
        )
    return False


def can_cancel_redeployment(user: User, from_unit: Unit, to_unit: Unit) -> bool:
    if from_unit.unit_type != UnitType.PSCH or to_unit.unit_type != UnitType.PSCH:
        return False
    if user.role == UserRole.ADMIN:
        return True
    if from_unit.parent_id is None or from_unit.parent_id != to_unit.parent_id:
        return False
    if user.role == UserRole.PSO_DISPATCHER:
        return from_unit.parent_id == user.unit_id
    if user.role == UserRole.PSCH_DISPATCHER:
        return user.unit_id in (from_unit.id, to_unit.id)
    return False
