"""Администрирование справочников через общую сессию диспетчерской."""

import datetime as dt
from contextlib import nullcontext
from typing import Any, ClassVar

from fastapi import APIRouter, Form, HTTPException, Request
from sqladmin import Admin, ModelView
from sqladmin.authentication import AuthenticationBackend
from sqlalchemy import func, select, update
from sqlalchemy.exc import DataError, IntegrityError
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse
from wtforms import (
    BooleanField,
    IntegerField,
    PasswordField,
    SelectField,
    StringField,
)
from wtforms import Form as WtForm
from wtforms.validators import InputRequired, Optional

from app.core import config
from app.core.database import SessionLocal, engine, write_lock
from app.core.security import (
    ROLE_LABELS,
    get_current_user,
    hash_password,
    verify_csrf,
    verify_origin,
)
from app.models import (
    AdminAuditLog,
    DailyReport,
    ExternalUnit,
    GarrisonSettings,
    PsoDailyMeta,
    Redeployment,
    Unit,
    User,
    UserSession,
    Vehicle,
    VehicleType,
)
from app.schemas.report import FIRE_CATEGORIES, INT32_MAX, VEHICLE_EQUIP_FIELDS
from app.services.duty import (
    _build_psch_draft,
    _build_pso_meta_draft,
    get_current_duty_date,
)

KIND_LABELS = {
    "SPECIAL": "Пожарная",
    "OTHER": "Прочая",
}
CATEGORY_LABELS = {
    "MAIN": "Основная",
    "SPECIAL": "Специальная",
    "AUXILIARY": "Вспомогательная",
    "OTHER": "Прочая",
}

admin_router = APIRouter()


@admin_router.post("/admin/users/{user_id}/revoke-sessions")
def revoke_user_sessions(
    request: Request,
    user_id: int,
    csrf_token: str = Form(""),
    next_url: str = Form(""),
):
    """Сбрасывает все активные сессии пользователя."""
    verify_origin(request)
    with SessionLocal() as db:
        admin_user = get_current_user(request, db)
        if not admin_user or admin_user.role != "ADMIN":
            raise HTTPException(status_code=403, detail="Требуются права администратора")
        verify_csrf(request, csrf_token)

        target = db.get(User, user_id, with_for_update=True)
        if target is None:
            raise HTTPException(status_code=404, detail="Пользователь не найден")

        now_utc = dt.datetime.now(dt.UTC)
        res = db.execute(
            update(UserSession)
            .where(
                UserSession.user_id == target.id,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=now_utc)
        )
        revoked_count = int(res.rowcount or 0)
        db.add(
            AdminAuditLog(
                user_id=admin_user.id,
                model_name="users",
                record_id=str(target.id),
                changes={"сессии": f"сброшено ({revoked_count})"},
                changed_at=now_utc,
            )
        )
        db.commit()

    clean_next = next_url.strip()
    if clean_next.startswith("/admin/user/"):
        sep = "&" if "?" in clean_next else "?"
        return RedirectResponse(f"{clean_next}{sep}ok=revoked", status_code=303)
    return RedirectResponse(f"/admin/user/edit/{user_id}?ok=revoked", status_code=303)


class Access(AuthenticationBackend):
    async def authenticate(self, request):
        def identify():
            with SessionLocal() as db:
                return get_current_user(request, db)

        user = await run_in_threadpool(identify)
        if not user:
            return RedirectResponse("/login?next=/admin/", status_code=303)
        if user.role != "ADMIN":
            raise HTTPException(403, "Требуются права администратора")
        request.state.admin_id = user.id
        if request.method not in ("GET", "HEAD"):
            verify_origin(request)
            verify_csrf(request, (await request.form()).get("csrf_token"))
        return True

    async def login(self, request):
        return False

    async def logout(self, request):
        return RedirectResponse("/", status_code=303)


class Catalog(ModelView):
    can_delete = False
    can_export = False
    can_view_details = False
    create_template = edit_template = "admin/form.html"
    list_template = "admin/list.html"
    column_labels = {
        "id": "Номер",
        "name": "Название",
        "code": "Обозначение",
        "short_name": "Краткое название",
        "short_label": "Тип",
        "username": "Логин",
        "full_name": "Наименование",
        "role": "Роль",
        "unit": "Подразделение",
        "unit_type": "Уровень",
        "parent": "Отряд",
        "participates_in_report": "Подаёт записку",
        "home_unit": "Штатная часть",
        "dispatch_order": "Ход",
        "status": "Состояние",
        "is_active": "Действует",
        "short_code": "Обозначение",
        "family_code": "Семейство",
        "category": "Группа",
        "kind": "Назначение",
        "is_aerial": "Высотная",
        "has_dispatch_order": "Есть ход",
        "district": "Район",
        "model": "Модель",
        "plate_number": "Госномер",
        "title": "Название",
    }
    column_formatters: ClassVar[dict[Any, Any]] = {
        "role": lambda m, _: ROLE_LABELS.get(getattr(m, "role", ""), getattr(m, "role", "")),
        "kind": lambda m, _: KIND_LABELS.get(getattr(m, "kind", ""), getattr(m, "kind", "")),
        "category": lambda m, _: CATEGORY_LABELS.get(
            getattr(m, "category", ""), getattr(m, "category", "")
        ),
        "unit_type": lambda m, _: "ПСО" if getattr(m, "unit_type", "") == "PSO" else "ПСЧ",
        "unit": lambda m, _: m.unit.short_name if getattr(m, "unit", None) else "—",
        "parent": lambda m, _: m.parent.short_name if getattr(m, "parent", None) else "—",
        "home_unit": lambda m, _: m.home_unit.short_name if getattr(m, "home_unit", None) else "—",
    }

    def _sanitize_data(self, raw_data: dict) -> dict:
        data = dict(raw_data)
        for key, val in list(data.items()):
            if key != "password" and isinstance(val, str):
                data[key] = val.strip()
        if "sort_order" in data and data["sort_order"] is None:
            data["sort_order"] = 100
        if "default_foam_stock_l" in data:
            if data["default_foam_stock_l"] is None:
                data["default_foam_stock_l"] = 0
            elif data["default_foam_stock_l"] < 0:
                raise ValueError("Запас ПО на складе не может быть отрицательным")
        for key, val in data.items():
            if key == "password":
                continue
            if isinstance(val, int) and not isinstance(val, bool) and abs(val) > INT32_MAX:
                raise ValueError(
                    f"Число в поле «{self.column_labels.get(key, key)}» выходит за допустимые пределы"
                )
            table = getattr(self.model, "__table__", None)
            col = table.columns.get(key) if table is not None else None
            max_len = getattr(col.type, "length", None) if col is not None else None
            if isinstance(val, str) and max_len and len(val) > max_len:
                raise ValueError(
                    f"Поле «{self.column_labels.get(key, key)}» не может превышать {max_len} символов"
                )
        return data

    def prepare(self, request, pk, data: dict) -> dict:
        """Подготовка до захвата блокировки (включая тяжёлое хеширование пароля)."""
        return {}

    def lock_units_for(self, db, pk, data: dict) -> tuple[int, ...] | None:
        """Возвращает tuple unit_id для блокировки, () для глобальной или None без lock."""
        return None

    def validate_and_apply(self, request, db, pk, obj, data: dict, prepared: dict) -> None:
        """Валидация бизнес-ограничений и сопутствующие обновления внутри транзакции."""

    def save(self, request, pk, raw_data):
        data = self._sanitize_data(raw_data)
        prepared = self.prepare(request, pk, data)

        with SessionLocal() as db:
            lock_ids = self.lock_units_for(db, pk, data)
            lock_ctx = nullcontext() if lock_ids is None else write_lock(db, lock_ids)
            with lock_ctx:
                obj = db.get(self.model, int(pk), with_for_update=True) if pk else self.model()
                if obj is None:
                    raise ValueError("Запись не найдена")

                before = {key: getattr(obj, key, None) for key in data}
                self.validate_and_apply(request, db, pk, obj, data, prepared)

                for key, value in data.items():
                    setattr(obj, key, value)
                try:
                    db.add(obj)
                    db.flush()
                    if isinstance(obj, Unit) and obj.is_active:
                        cur_date = get_current_duty_date()
                        if obj.unit_type == "PSCH" and obj.participates_in_report:
                            has_rep = db.scalar(
                                select(DailyReport.id)
                                .where(
                                    DailyReport.unit_id == obj.id,
                                    DailyReport.duty_date == cur_date,
                                )
                                .limit(1)
                            )
                            if not has_rep:
                                db.add(_build_psch_draft(db, obj, cur_date))
                        elif obj.unit_type == "PSO":
                            has_meta = db.scalar(
                                select(PsoDailyMeta.id)
                                .where(
                                    PsoDailyMeta.pso_unit_id == obj.id,
                                    PsoDailyMeta.duty_date == cur_date,
                                )
                                .limit(1)
                            )
                            if not has_meta:
                                db.add(_build_pso_meta_draft(db, obj, cur_date))

                    changes: dict[str, Any] = {
                        key: [before.get(key), value]
                        for key, value in data.items()
                        if before.get(key) != value
                    }
                    if prepared.get("password_changed"):
                        changes["пароль"] = "обновлён"
                    db.add(
                        AdminAuditLog(
                            user_id=request.state.admin_id,
                            model_name=str(
                                getattr(self.model, "__tablename__", self.model.__name__)
                            ),
                            record_id=str(obj.id),
                            changes=changes,
                            changed_at=dt.datetime.now(dt.UTC),
                        )
                    )
                    db.commit()
                except (IntegrityError, DataError):
                    db.rollback()
                    raise ValueError(
                        "Не удалось сохранить запись: проверьте уникальность обозначений и значения полей"
                    ) from None
                return obj

    async def insert_model(self, request, data):
        return await run_in_threadpool(self.save, request, None, data)

    async def update_model(self, request, pk, data):
        return await run_in_threadpool(self.save, request, pk, data)


def _optional_id(value):
    return int(value) if value not in (None, "", "None") else None


def _units(kind=None, active_only: bool = False, include_id: int | None = None):
    with SessionLocal() as db:
        query = select(Unit).order_by(Unit.sort_order, Unit.short_name, Unit.id)
        if kind:
            query = query.where(Unit.unit_type == kind)
        rows = db.scalars(query).all()
        result: list[tuple[Any, str]] = [("", "—")]
        for u in rows:
            if not active_only or u.is_active:
                result.append((u.id, u.short_name))
            elif include_id is not None and u.id == include_id:
                result.append((u.id, f"{u.short_name} (отключено)"))
        return result


def _psch_parent_map() -> dict[int, int]:
    with SessionLocal() as db:
        rows = db.execute(
            select(Unit.id, Unit.parent_id).where(
                Unit.unit_type == "PSCH", Unit.parent_id.is_not(None)
            )
        ).all()
        return {int(uid): int(pid) for uid, pid in rows}


def _resolve_pso_psch_target(
    db: Any,
    data: dict[str, Any],
    fallback_key: str,
) -> tuple[int | None, Unit | None, Unit | None]:
    """Разбирает связку (pso_id, psch_id) с fallback на прямое поле unit_id/home_unit_id."""
    pso_id = data.pop("pso_id", None)
    psch_id = data.pop("psch_id", None)
    if pso_id is None and psch_id is None and data.get(fallback_key):
        unit = db.get(Unit, data[fallback_key])
        if unit and unit.unit_type == "PSCH":
            return unit.id, db.get(Unit, unit.parent_id) if unit.parent_id else None, unit
        return (unit.id if unit else None), unit, None

    pso = db.get(Unit, pso_id) if pso_id else None
    psch = db.get(Unit, psch_id) if psch_id else None
    if pso and pso.unit_type != "PSO":
        raise ValueError("Выберите корректное ПСО")
    if psch and psch.unit_type != "PSCH":
        raise ValueError("Выберите корректную ПСЧ")
    if psch and pso and psch.parent_id != pso.id:
        raise ValueError("Выбранная ПСЧ не относится к указанному ПСО")
    target_id = psch.id if psch else (pso.id if pso else None)
    return target_id, pso, psch


def _types(active_only: bool = False, include_id: int | None = None):
    with SessionLocal() as db:
        rows = db.scalars(select(VehicleType).order_by(VehicleType.sort_order)).all()
        if not active_only:
            return [(t.id, t.name) for t in rows]
        result = []
        for t in rows:
            if t.is_active:
                result.append((t.id, t.name))
            elif include_id is not None and t.id == include_id:
                result.append((t.id, f"{t.name} (отключён)"))
        return result


class UserForm(WtForm):
    username = StringField(
        "Логин",
        [InputRequired()],
        description="Используется для входа в систему.",
    )
    full_name = StringField(
        "ФИО / отображаемое имя",
        [InputRequired()],
        description="Показывается в журнале подач и истории изменений.",
    )
    role = SelectField("Роль", choices=list(ROLE_LABELS.items()))
    pso_id = SelectField(
        "ПСО",
        choices=lambda: _units("PSO", active_only=True),
        coerce=_optional_id,
        description="Для наблюдателя можно оставить пустым — доступ ко всему гарнизону.",
    )
    psch_id = SelectField(
        "ПСЧ",
        choices=lambda: _units("PSCH", active_only=True),
        coerce=_optional_id,
    )
    password = PasswordField(
        "Пароль",
        description="Не менее 8 символов. При редактировании оставьте пустым, чтобы не менять пароль.",
    )
    is_active = BooleanField("Доступ открыт", default=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        obj = kwargs.get("obj")
        self.psch_parent_map = _psch_parent_map()
        cur_pso_id: int | None = None
        cur_psch_id: int | None = None
        if obj is not None and obj.unit_id:
            with SessionLocal() as db:
                u = db.get(Unit, obj.unit_id)
                if u is not None:
                    if u.unit_type == "PSCH":
                        cur_psch_id = u.id
                        cur_pso_id = u.parent_id
                    elif u.unit_type == "PSO":
                        cur_pso_id = u.id
        self.pso_id.choices = _units("PSO", active_only=True, include_id=cur_pso_id)
        self.psch_id.choices = _units("PSCH", active_only=True, include_id=cur_psch_id)
        if not args and obj is not None:
            self.pso_id.data = cur_pso_id
            self.psch_id.data = cur_psch_id


class Users(Catalog, model=User):
    name_plural = "Пользователи"
    form = UserForm
    column_list = [
        User.username,
        User.full_name,
        User.role,
        User.unit,
        User.is_active,
    ]
    column_searchable_list = [User.username, User.full_name]

    def prepare(self, request, pk, data: dict) -> dict:
        password = data.pop("password", "") or ""
        if not pk and not password:
            raise ValueError("Для новой учётной записи нужен пароль")
        if password and len(password) < 8:
            raise ValueError("Пароль должен содержать не менее 8 символов")
        return {
            "password_changed": bool(password),
            "password_hash": hash_password(password) if password else "",
        }

    def validate_and_apply(self, request, db, pk, obj, data: dict, prepared: dict) -> None:
        if not data.get("username") or not data.get("full_name"):
            raise ValueError("Заполните логин и ФИО / отображаемое имя")
        if db.scalar(
            select(User.id)
            .where(
                User.id != (obj.id or 0),
                func.lower(User.username) == data["username"].lower(),
            )
            .limit(1)
        ):
            raise ValueError("Пользователь с таким логином уже существует")
        role = data["role"]
        target_id, pso, psch = _resolve_pso_psch_target(db, data, "unit_id")
        if role == "ADMIN":
            data["unit_id"] = None
        elif role == "PSO_DISPATCHER":
            if not pso:
                raise ValueError("Для диспетчера ПСО выберите ПСО")
            data["unit_id"] = pso.id
        elif role == "VIEWER":
            data["unit_id"] = pso.id if pso else None
        elif role == "PSCH_DISPATCHER":
            if not psch:
                raise ValueError("Для диспетчера ПСЧ выберите ПСО и ПСЧ")
            data["unit_id"] = psch.id
        else:
            data["unit_id"] = target_id

        unit_id = data["unit_id"]
        unit = db.get(Unit, unit_id) if unit_id else None
        if role in ("PSO_DISPATCHER", "PSCH_DISPATCHER") and (
            not unit or unit.unit_type != role.split("_")[0]
        ):
            raise ValueError("Выберите подразделение, соответствующее роли")
        if role == "VIEWER" and unit_id and (not unit or unit.unit_type != "PSO"):
            raise ValueError("Наблюдателю можно назначить только ПСО")
        if unit and not unit.is_active and data["is_active"] and (not pk or obj.unit_id != unit.id):
            raise ValueError("Нельзя назначить пользователя отключённому подразделению")
        if obj.id == request.state.admin_id and (role != "ADMIN" or not data["is_active"]):
            raise ValueError("Нельзя отключить свою административную учётную запись")
        if pk and (
            obj.role != role
            or obj.unit_id != unit_id
            or not data["is_active"]
            or prepared.get("password_changed")
        ):
            db.execute(
                update(UserSession)
                .where(
                    UserSession.user_id == obj.id,
                    UserSession.revoked_at.is_(None),
                )
                .values(revoked_at=dt.datetime.now(dt.UTC))
            )
        if prepared.get("password_changed"):
            obj.password_hash = prepared["password_hash"]


class UnitForm(WtForm):
    unit_type = SelectField(
        "Уровень",
        choices=[("PSCH", "ПСЧ"), ("PSO", "ПСО")],
    )
    parent_id = SelectField(
        "ПСО",
        choices=lambda: _units("PSO", active_only=True),
        coerce=_optional_id,
    )
    code = StringField(
        "Номер ПСЧ",
        [Optional()],
        description="Например: «21» — краткое и полное названия сформируются автоматически.",
    )
    name = StringField(
        "Полное название",
        [Optional()],
        description="Для ПСО обязательно (напр. «ПСО Выборгского района»). Для ПСЧ можно оставить пустым — соберётся само.",
    )
    head_psch_id = SelectField(
        "Головная ПСЧ",
        choices=lambda: _units("PSCH", active_only=True),
        coerce=_optional_id,
        description="Используется для подписей в отрядном Word.",
    )
    participates_in_report = BooleanField("Подаёт суточную записку", default=True)
    is_active = BooleanField("Действует", default=True)
    approver_title = StringField("Должность утверждающего")
    approver_fio = StringField("ФИО утверждающего")
    chief_title = StringField("Должность начальника части")
    chief_fio = StringField("ФИО начальника части")
    short_name = StringField(
        "Краткое название",
        [Optional()],
        description="Показывается в меню и аналитике. Если оставить пустым — заполнится автоматически.",
    )
    pps_name = StringField(
        "Наименование для формы НЦУКС (столбец F)",
        [Optional()],
        description="Заполняется для ПСЧ, участвующих в выгрузке НЦУКС.",
    )
    sort_order = IntegerField(
        "Порядок в списках",
        [Optional()],
        default=100,
        description="Меньше число — выше в меню и сводках (по умолчанию 100).",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        obj = kwargs.get("obj")
        self.parent_id.choices = _units(
            "PSO", active_only=True, include_id=obj.parent_id if obj else None
        )
        if obj is not None and obj.unit_type == "PSO":
            with SessionLocal() as db:
                own_pschs = db.scalars(
                    select(Unit)
                    .where(
                        Unit.unit_type == "PSCH",
                        Unit.parent_id == obj.id,
                        Unit.is_active.is_(True),
                    )
                    .order_by(Unit.sort_order, Unit.short_name)
                ).all()
                self.head_psch_id.choices = [("", "—")] + [
                    (u.id, u.short_name) for u in own_pschs
                ]
        else:
            self.head_psch_id.choices = [("", "—")]


class Units(Catalog, model=Unit):
    name_plural = "Подразделения"
    form = UnitForm
    column_list = [
        Unit.unit_type,
        Unit.short_name,
        Unit.parent,
        Unit.participates_in_report,
        Unit.is_active,
    ]
    column_searchable_list = [Unit.short_name, Unit.name, Unit.code]

    def lock_units_for(self, db, pk, data: dict) -> tuple[int, ...] | None:
        ids: set[int] = set()
        if pk:
            cur = db.get(Unit, int(pk))
            if cur is not None:
                ids.add(cur.id)
                if cur.parent_id:
                    ids.add(cur.parent_id)
        if data.get("parent_id"):
            ids.add(int(data["parent_id"]))
        return tuple(sorted(ids)) if ids else None

    def validate_and_apply(self, request, db, pk, obj, data: dict, prepared: dict) -> None:
        if pk and obj.unit_type != data["unit_type"]:
            raise ValueError("Уровень действующего подразделения менять нельзя")

        utype = data["unit_type"]
        if utype == "PSO":
            data["parent_id"] = None
            data["pps_name"] = ""
            data["chief_title"] = ""
            data["chief_fio"] = ""
            if not data.get("name"):
                if data.get("short_name"):
                    data["name"] = data["short_name"]
                else:
                    raise ValueError("Укажите название ПСО")
            if not data.get("short_name"):
                data["short_name"] = data["name"]
            if not data.get("code"):
                data["code"] = data["short_name"][:64]
        else:
            data["head_psch_id"] = None
            parent = db.get(Unit, data["parent_id"]) if data.get("parent_id") else None
            if not parent or parent.unit_type != "PSO" or parent.id == obj.id:
                raise ValueError("Для ПСЧ выберите ПСО")
            if (
                not parent.is_active
                and data["is_active"]
                and (not pk or obj.parent_id != parent.id)
            ):
                raise ValueError("Нельзя привязать действующую ПСЧ к отключённому ПСО")
            if not data.get("code"):
                raise ValueError("Укажите номер ПСЧ")
            if not data.get("short_name"):
                data["short_name"] = f"ПСЧ № {data['code']}"
            if not data.get("name"):
                pso_label = parent.short_name
                if pso_label.lower().startswith("псо "):
                    pso_label = pso_label[4:].strip()
                data["name"] = (
                    f"ПСЧ-{data['code']} ({pso_label})" if pso_label else f"ПСЧ-{data['code']}"
                )

        parent = db.get(Unit, data["parent_id"]) if data.get("parent_id") else None
        if utype == "PSO" and parent:
            raise ValueError("У ПСО не может быть родительского отряда")
        head = db.get(Unit, data["head_psch_id"]) if data.get("head_psch_id") else None
        if head and (
            not pk or head.parent_id != obj.id or utype != "PSO" or not head.is_active
        ):
            raise ValueError("Головная ПСЧ должна входить в этот отряд и быть действующей")
        if pk and (obj.parent_id != data["parent_id"] or not data["is_active"]):
            if db.scalar(select(Unit.id).where(Unit.head_psch_id == obj.id).limit(1)):
                raise ValueError("Сначала укажите другую головную часть отряда")
        if pk and not data["is_active"]:
            if obj.unit_type == "PSO":
                if db.scalar(
                    select(Unit.id)
                    .where(Unit.parent_id == obj.id, Unit.is_active.is_(True))
                    .limit(1)
                ):
                    raise ValueError(
                        "Сначала отключите или перенесите все действующие ПСЧ этого отряда"
                    )
                if db.scalar(
                    select(User.id).where(User.unit_id == obj.id, User.is_active.is_(True)).limit(1)
                ):
                    raise ValueError(
                        "Сначала отключите или переназначьте пользователей этого отряда"
                    )
                if db.scalar(
                    select(Vehicle.id)
                    .where(Vehicle.home_unit_id == obj.id, Vehicle.is_active.is_(True))
                    .limit(1)
                ):
                    raise ValueError(
                        "Сначала выведите из эксплуатации или перенесите технику этого отряда"
                    )
            elif obj.unit_type == "PSCH":
                if db.scalar(
                    select(User.id).where(User.unit_id == obj.id, User.is_active.is_(True)).limit(1)
                ):
                    raise ValueError("Сначала отключите или переназначьте пользователей этой части")
                if db.scalar(
                    select(Vehicle.id)
                    .where(Vehicle.home_unit_id == obj.id, Vehicle.is_active.is_(True))
                    .limit(1)
                ):
                    raise ValueError(
                        "Сначала выведите из эксплуатации или перенесите технику этой части"
                    )
                if db.scalar(
                    select(Redeployment.id)
                    .where(
                        Redeployment.status == "ACTIVE",
                        (Redeployment.from_unit_id == obj.id) | (Redeployment.to_unit_id == obj.id),
                    )
                    .limit(1)
                ):
                    raise ValueError("Сначала завершите все активные передислокации части")


class FleetForm(WtForm):
    pso_id = SelectField(
        "ПСО",
        choices=lambda: _units("PSO", active_only=True),
        coerce=_optional_id,
    )
    psch_id = SelectField(
        "ПСЧ",
        choices=lambda: _units("PSCH", active_only=True),
        coerce=_optional_id,
        description="Оставьте пустым, чтобы закрепить технику напрямую за ПСО.",
    )
    vehicle_type_id = SelectField("Тип техники", choices=lambda: _types(), coerce=int)
    model = StringField(
        "Марка и модель",
        [InputRequired()],
        description="Например: «АЦ-3,2-40 (КамАЗ-43253)» или «ПАЗ-3205».",
    )
    plate_number = StringField(
        "Госномер",
        [Optional()],
        description="Можно оставить пустым для прицепов, кузовов или техники без номеров.",
    )
    is_active = BooleanField("В эксплуатации", default=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        obj = kwargs.get("obj")
        self.psch_parent_map = _psch_parent_map()
        current_type_id = obj.vehicle_type_id if obj is not None else None
        if current_type_id is None and self.vehicle_type_id.data:
            current_type_id = self.vehicle_type_id.data
        self.vehicle_type_id.choices = _types(active_only=True, include_id=current_type_id)
        cur_pso_id: int | None = None
        cur_psch_id: int | None = None
        if obj is not None and obj.home_unit_id:
            with SessionLocal() as db:
                u = db.get(Unit, obj.home_unit_id)
                if u is not None:
                    if u.unit_type == "PSCH":
                        cur_psch_id = u.id
                        cur_pso_id = u.parent_id
                    elif u.unit_type == "PSO":
                        cur_pso_id = u.id
        self.pso_id.choices = _units("PSO", active_only=True, include_id=cur_pso_id)
        self.psch_id.choices = _units("PSCH", active_only=True, include_id=cur_psch_id)
        if not args and obj is not None:
            self.pso_id.data = cur_pso_id
            self.psch_id.data = cur_psch_id


class Fleet(Catalog, model=Vehicle):
    name_plural = "Техника"
    form = FleetForm
    column_list = [
        Vehicle.home_unit,
        Vehicle.short_label,
        Vehicle.dispatch_order,
        Vehicle.model,
        Vehicle.plate_number,
        Vehicle.status,
        Vehicle.is_active,
    ]
    column_searchable_list = [Vehicle.model, Vehicle.plate_number, Vehicle.short_label]

    def lock_units_for(self, db, pk, data: dict) -> tuple[int, ...] | None:
        ids: set[int] = set()
        if pk:
            cur = db.get(Vehicle, int(pk))
            if cur is not None:
                ids.add(cur.home_unit_id)
        for key in ("home_unit_id", "psch_id", "pso_id"):
            if data.get(key):
                ids.add(int(data[key]))
        return tuple(sorted(ids)) if ids else None

    def validate_and_apply(self, request, db, pk, obj, data: dict, prepared: dict) -> None:
        if not data.get("model"):
            raise ValueError("Укажите марку и модель машины")
        target_id, _pso, _psch = _resolve_pso_psch_target(db, data, "home_unit_id")
        data["home_unit_id"] = target_id
        unit = db.get(Unit, data["home_unit_id"]) if data["home_unit_id"] else None
        typ = db.get(VehicleType, data["vehicle_type_id"]) if data["vehicle_type_id"] else None
        if not unit or unit.unit_type not in ("PSCH", "PSO") or not typ:
            raise ValueError("Выберите ПСО (и ПСЧ при необходимости) и тип техники")
        if not unit.is_active and data["is_active"] and (not pk or obj.home_unit_id != unit.id):
            raise ValueError("Нельзя привязать активную машину к отключённому подразделению")
        if not typ.is_active and (not pk or obj.vehicle_type_id != typ.id):
            raise ValueError("Нельзя назначить отключённый тип техники")

        order = data.get("dispatch_order", obj.dispatch_order if pk else None)
        if not typ.has_dispatch_order:
            order = None
            data["dispatch_order"] = None
        if order is not None:
            if order < 1:
                raise ValueError("Проверьте ход выезда для выбранного типа техники")
            if db.scalar(
                select(Vehicle.id)
                .where(
                    Vehicle.id != (obj.id or 0),
                    Vehicle.is_active.is_(True),
                    Vehicle.vehicle_type_id == typ.id,
                    Vehicle.home_unit_id == unit.id,
                    Vehicle.dispatch_order == order,
                )
                .limit(1)
            ):
                raise ValueError("Ход выезда уже занят")
            if db.scalar(
                select(Redeployment.id)
                .join(Vehicle, Redeployment.vehicle_id == Vehicle.id)
                .where(
                    Redeployment.status == "ACTIVE",
                    Redeployment.to_unit_id == unit.id,
                    Redeployment.assigned_dispatch_order == order,
                    Vehicle.vehicle_type_id == typ.id,
                    Vehicle.id != (obj.id or 0),
                )
                .limit(1)
            ):
                raise ValueError("Ход выезда уже занят переданной в часть машиной")

        if pk and (obj.home_unit_id != unit.id or not data["is_active"]):
            if (
                obj.vp_source_vehicle_id
                or db.scalar(
                    select(Vehicle.id).where(Vehicle.vp_source_vehicle_id == obj.id).limit(1)
                )
                or db.scalar(
                    select(Redeployment.id)
                    .where(
                        Redeployment.vehicle_id == obj.id,
                        Redeployment.status == "ACTIVE",
                    )
                    .limit(1)
                )
            ):
                raise ValueError("У машины есть действующая передача или связь ВП")

        # При переводе в вспомогательную/прочую группу обнуляем скрытые пожарные показатели
        if typ.category not in FIRE_CATEGORIES:
            obj.gdzs_count = 0
            for eq_field in VEHICLE_EQUIP_FIELDS:
                setattr(obj, eq_field, 0)

        data.update(short_label=typ.short_code, full_type_label=typ.name)


_MAIN_FAMILIES = {"АЦ", "АНР", "АЦЛ", "АП", "АПТ", "АКТ", "ПНС"}
_AERIAL_FAMILIES = {"АЛ", "АКП", "АПК"}
_AUX_FAMILIES = {"АШ", "ОМ"}


class TypeForm(WtForm):
    short_code = StringField(
        "Обозначение",
        [InputRequired()],
        description="Например: АЦ, АЛ-30, АШ, Автобус. Ход, высотность и группа в отчётах определяются автоматически.",
    )
    name = StringField(
        "Название",
        [InputRequired()],
        description="Например: «Автоцистерна пожарная» или «Автобус».",
    )
    category = SelectField(
        "Назначение",
        choices=[
            ("SPECIAL", "Пожарная"),
            ("OTHER", "Непожарная"),
        ],
    )
    is_active = BooleanField("Действует", default=True)
    sort_order = IntegerField(
        "Порядок в списках",
        [Optional()],
        default=100,
        description="Меньше число — выше в таблицах и сводках.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        obj = kwargs.get("obj")
        if obj is not None and not args:
            self.category.data = "SPECIAL" if obj.category in ("MAIN", "SPECIAL") else "OTHER"


class ExternalForm(WtForm):
    name = StringField("Название части ФПС", [InputRequired()])
    code = StringField(
        "Краткий код",
        [InputRequired()],
        description="Уникальное обозначение, например: «ПСЧ-5 ФПС».",
    )
    district = StringField("Район")
    sort_order = IntegerField("Порядок в списках", [Optional()], default=100)
    is_active = BooleanField("Действующая часть", default=True)


class GarrisonForm(WtForm):
    title = StringField("Название гарнизона", [InputRequired()])
    approver_title = StringField("Должность утверждающего (Word)")
    approver_fio = StringField("ФИО утверждающего (Word)")


class Types(Catalog, model=VehicleType):
    form = TypeForm
    name_plural = "Типы техники"
    column_list = [
        VehicleType.short_code,
        VehicleType.name,
        VehicleType.kind,
        VehicleType.is_aerial,
        VehicleType.is_active,
    ]
    column_searchable_list = [
        VehicleType.short_code,
        VehicleType.name,
        VehicleType.family_code,
    ]

    def lock_units_for(self, db, pk, data: dict) -> tuple[int, ...] | None:
        if pk:
            return ()
        return None

    def validate_and_apply(self, request, db, pk, obj, data: dict, prepared: dict) -> None:
        if not data.get("short_code") or not data.get("name"):
            raise ValueError("Укажите обозначение и название типа техники")
        if db.scalar(
            select(VehicleType.id)
            .where(
                VehicleType.id != (obj.id or 0),
                func.lower(VehicleType.short_code) == data["short_code"].lower(),
            )
            .limit(1)
        ):
            raise ValueError("Тип техники с таким обозначением уже существует")

        # Автоматический расчёт всех технических признаков из обозначения и выбора «Пожарная / Непожарная»
        short_upper = data["short_code"].strip().upper()
        family = short_upper.split("-")[0].strip()
        data["family_code"] = family
        raw_cat = data["category"]
        if raw_cat in ("MAIN", "SPECIAL"):
            data["kind"] = "SPECIAL"
            data["category"] = "MAIN" if family in _MAIN_FAMILIES else "SPECIAL"
            data["has_dispatch_order"] = family == "АЦ"
            data["show_in_excel_summary"] = True
            data["is_aerial"] = family in _AERIAL_FAMILIES
        else:
            data["kind"] = "OTHER"
            if family in _AUX_FAMILIES or raw_cat == "AUXILIARY":
                data["category"] = "AUXILIARY"
                data["show_in_excel_summary"] = family == "АШ"
            else:
                data["category"] = "OTHER"
                data["show_in_excel_summary"] = False
            data["has_dispatch_order"] = False
            data["is_aerial"] = False

        if pk and not data["is_active"]:
            if db.scalar(
                select(Vehicle.id)
                .where(Vehicle.vehicle_type_id == obj.id, Vehicle.is_active.is_(True))
                .limit(1)
            ):
                raise ValueError(
                    "Сначала выведите из эксплуатации или измените тип у действующих машин"
                )
        if (
            pk
            and not data["has_dispatch_order"]
            and db.scalar(
                select(Vehicle.id)
                .where(
                    Vehicle.vehicle_type_id == obj.id,
                    Vehicle.dispatch_order.is_not(None),
                )
                .limit(1)
            )
        ):
            raise ValueError("Сначала освободите ходы машин этого типа")
        if pk and data["category"] not in FIRE_CATEGORIES:
            db.execute(
                update(Vehicle)
                .where(Vehicle.vehicle_type_id == obj.id)
                .values(gdzs_count=0, **{f: 0 for f in VEHICLE_EQUIP_FIELDS})
            )
        if pk and (obj.short_code != data["short_code"] or obj.name != data["name"]):
            db.execute(
                update(Vehicle)
                .where(Vehicle.vehicle_type_id == obj.id)
                .values(
                    short_label=data["short_code"],
                    full_type_label=data["name"],
                )
            )


class External(Catalog, model=ExternalUnit):
    form = ExternalForm
    name_plural = "Сторонние части"
    column_list = [
        ExternalUnit.id,
        ExternalUnit.code,
        ExternalUnit.name,
        ExternalUnit.district,
        ExternalUnit.is_active,
    ]
    column_searchable_list = [
        ExternalUnit.code,
        ExternalUnit.name,
        ExternalUnit.district,
    ]

    def validate_and_apply(self, request, db, pk, obj, data: dict, prepared: dict) -> None:
        if db.scalar(
            select(ExternalUnit.id)
            .where(
                ExternalUnit.id != (obj.id or 0),
                func.lower(ExternalUnit.code) == data["code"].lower(),
            )
            .limit(1)
        ):
            raise ValueError("Сторонняя часть с таким обозначением уже существует")


class Garrison(Catalog, model=GarrisonSettings):
    form = GarrisonForm
    name_plural = "Реквизиты гарнизона"
    can_create = False
    column_list = [
        GarrisonSettings.title,
        GarrisonSettings.approver_title,
        GarrisonSettings.approver_fio,
    ]


def install_admin(app, templates_dir):
    admin = Admin(
        app,
        engine,
        title="Справочники гарнизона",
        templates_dir=str(templates_dir),
        authentication_backend=Access(
            config.SECRET_KEY,
            session_cookie="catalog_ui",
            https_only=False,
        ),
    )
    for view in (Users, Units, Fleet, Types, External, Garrison):
        admin.add_view(view)
