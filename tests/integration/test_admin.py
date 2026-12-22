"""Интеграционные тесты админки SQLAdmin: справочники, запреты деактивации, аудит и сброс сессий."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import SESSION_COOKIE
from app.models import (
    AdminAuditLog,
    ExternalUnit,
    Unit,
    User,
    UserSession,
    Vehicle,
    VehicleType,
)
from tests.conftest import extract_csrf, login


def test_admin_catalog_crud_autocalc_and_audit(client: TestClient, isolated_db: Session):
    """Создание/редактирование справочников, авторасчёт VehicleType, CSRF и AdminAuditLog."""
    login(client, "admin", "TestAdmin123")

    page = client.get("/admin/external-unit/create")
    assert page.status_code == 200
    token = extract_csrf(page.text)
    values = {
        "code": "ТЕСТ-КАТ",
        "name": "Тестовая часть ФПС",
        "sort_order": "100",
        "is_active": "y",
    }

    # Без CSRF — отказ 403
    assert client.post("/admin/external-unit/create", data=values).status_code == 403

    r_create = client.post(
        "/admin/external-unit/create",
        data={**values, "csrf_token": token},
        headers={"Origin": "http://testserver"},
        follow_redirects=False,
    )
    assert r_create.status_code in (302, 303)

    isolated_db.expire_all()
    ext = isolated_db.scalar(select(ExternalUnit).where(ExternalUnit.code == "ТЕСТ-КАТ"))
    assert ext is not None and ext.is_active is True
    audit = isolated_db.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.model_name == "external_units",
            AdminAuditLog.record_id == str(ext.id),
        )
    )
    assert audit is not None and audit.changes["code"][1] == "ТЕСТ-КАТ"

    # Создание VehicleType проверяет авторасчёт family_code и kind
    vt_page = client.get("/admin/vehicle-type/create")
    assert vt_page.status_code == 200
    vt_csrf = extract_csrf(vt_page.text)
    r_vt = client.post(
        "/admin/vehicle-type/create",
        data={
            "csrf_token": vt_csrf,
            "name": "Автолестница 77 м",
            "short_code": "АЛ-77",
            "category": "SPECIAL",
            "sort_order": "77",
            "is_aerial": "y",
            "is_active": "y",
        },
        headers={"Origin": "http://testserver"},
        follow_redirects=False,
    )
    assert r_vt.status_code in (302, 303)
    isolated_db.expire_all()
    vt = isolated_db.scalar(select(VehicleType).where(VehicleType.short_code == "АЛ-77"))
    assert vt is not None
    assert vt.family_code == "АЛ"
    assert vt.kind == "SPECIAL"
    assert vt.is_aerial is True


def test_admin_deactivate_guards_and_vehicle_type_change(client: TestClient, isolated_db: Session):
    """Запрет деактивации ПСО/ПСЧ/типа с активными зависимостями и обнуление оснащения при OTHER."""
    login(client, "admin", "TestAdmin123")

    psch21 = isolated_db.scalars(
        select(Unit).where(Unit.code == "21", Unit.unit_type == "PSCH")
    ).one()
    pso_vyb = isolated_db.scalars(
        select(Unit).where(Unit.code == "Выборгский", Unit.unit_type == "PSO")
    ).one()
    other_type = isolated_db.scalars(
        select(VehicleType).where(VehicleType.category == "OTHER")
    ).first()
    ac_type = isolated_db.scalars(select(VehicleType).where(VehicleType.short_code == "АЦ")).one()
    assert other_type is not None

    adm_csrf = extract_csrf(client.get(f"/admin/unit/edit/{psch21.id}").text)

    # Нельзя отключить ПСЧ с активной техникой
    r_deact_psch = client.post(
        f"/admin/unit/edit/{psch21.id}",
        data={
            "csrf_token": adm_csrf,
            "name": psch21.name,
            "short_name": psch21.short_name,
            "code": psch21.code,
            "unit_type": "PSCH",
            "parent_id": str(pso_vyb.id),
            "sort_order": str(psch21.sort_order),
            "default_foam_stock_l": str(psch21.default_foam_stock_l),
            "participates_in_report": "y",
            "is_active": "",
        },
        headers={"Origin": "http://testserver"},
    )
    assert r_deact_psch.status_code == 400 and "Сначала" in r_deact_psch.text

    # Нельзя отключить ПСО с активными ПСЧ
    r_deact_pso = client.post(
        f"/admin/unit/edit/{pso_vyb.id}",
        data={
            "csrf_token": adm_csrf,
            "name": pso_vyb.name,
            "short_name": pso_vyb.short_name,
            "code": pso_vyb.code,
            "unit_type": "PSO",
            "parent_id": "",
            "sort_order": str(pso_vyb.sort_order),
            "default_foam_stock_l": "0",
            "participates_in_report": "",
            "is_active": "",
        },
        headers={"Origin": "http://testserver"},
    )
    assert r_deact_pso.status_code == 400 and "Сначала" in r_deact_pso.text

    # Нельзя отключить тип техники с активными машинами
    r_deact_vt = client.post(
        f"/admin/vehicle-type/edit/{ac_type.id}",
        data={
            "csrf_token": adm_csrf,
            "name": ac_type.name,
            "short_code": ac_type.short_code,
            "category": "SPECIAL",
            "sort_order": str(ac_type.sort_order),
            "is_aerial": "",
            "is_active": "",
        },
        headers={"Origin": "http://testserver"},
    )
    assert r_deact_vt.status_code == 400 and "Сначала" in r_deact_vt.text

    # Смена типа существующей пожарной машины на OTHER обнуляет ГДЗС и оснащение
    target_veh = isolated_db.scalars(
        select(Vehicle).where(
            Vehicle.home_unit_id == psch21.id,
            Vehicle.vehicle_type_id == ac_type.id,
            Vehicle.is_active.is_(True),
        )
    ).first()
    assert target_veh is not None
    r_to_other = client.post(
        f"/admin/vehicle/edit/{target_veh.id}",
        data={
            "csrf_token": adm_csrf,
            "model": target_veh.model,
            "plate_number": target_veh.plate_number,
            "pso_id": str(pso_vyb.id),
            "psch_id": str(psch21.id),
            "vehicle_type_id": str(other_type.id),
            "is_active": "y",
        },
        headers={"Origin": "http://testserver"},
        follow_redirects=False,
    )
    assert r_to_other.status_code in (302, 303)
    isolated_db.expire_all()
    upd_v = isolated_db.get(Vehicle, target_veh.id)
    assert upd_v is not None
    assert upd_v.gdzs_count == 0
    assert upd_v.sizod_air_count == 0


def test_admin_revoke_user_sessions(client: TestClient, isolated_db: Session):
    """Принудительный сброс сессий пользователя через POST /admin/users/{id}/revoke-sessions."""
    login(client, "psch21", "TestUser123")
    disp_cookie = client.cookies.get(SESSION_COOKIE)
    assert disp_cookie

    login(client, "admin", "TestAdmin123")
    disp_user = isolated_db.scalars(select(User).where(User.username == "psch21")).one()
    page = client.get(f"/admin/user/edit/{disp_user.id}")
    assert page.status_code == 200
    csrf = extract_csrf(page.text)

    r_rev = client.post(
        f"/admin/users/{disp_user.id}/revoke-sessions",
        data={"csrf_token": csrf},
        headers={"Origin": "http://testserver"},
        follow_redirects=False,
    )
    assert r_rev.status_code == 303 and "ok=revoked" in r_rev.headers["location"]

    isolated_db.expire_all()
    active_sessions = isolated_db.scalars(
        select(UserSession).where(
            UserSession.user_id == disp_user.id,
            UserSession.revoked_at.is_(None),
        )
    ).all()
    assert active_sessions == []

    audit = isolated_db.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.model_name == "users",
            AdminAuditLog.record_id == str(disp_user.id),
        )
    )
    assert audit is not None and "сессии" in audit.changes

    # Старая cookie диспетчера больше не работает
    client.cookies.set(SESSION_COOKIE, disp_cookie)
    assert client.get("/api/dashboard/v2").status_code == 401
