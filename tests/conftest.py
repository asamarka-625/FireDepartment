"""Общие фикстуры и полная транзакционная изоляция тестов через SAVEPOINT."""

from __future__ import annotations

import datetime as dt
import os
import re
from collections.abc import Generator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

_test_url = make_url(os.environ.get("TEST_DATABASE_URL") or "postgresql://")
if _test_url.get_backend_name() != "postgresql" or not (_test_url.database or "").startswith(
    "test_stroyevaya_"
):
    raise RuntimeError("Нужна отдельная тестовая PostgreSQL. Запустите ./scripts/test_pg.sh")

os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
os.environ["SECRET_KEY"] = "test-secret-key-for-pytest-at-least-32-chars"
os.environ["SECURE_COOKIES"] = "false"
os.environ["SEED_ON_EMPTY"] = "true"
os.environ["SEED_ADMIN_PASSWORD"] = "TestAdmin123"
os.environ["SEED_USER_PASSWORD"] = "TestUser123"

from app.admin import views as admin_views_mod  # noqa: E402
from app.cli.seed import ensure_external_units_seeded, seed_database  # noqa: E402
from app.core import database as db_mod  # noqa: E402
from app.main import app  # noqa: E402
from app.models import DailyReport  # noqa: E402
from app.routers import fps as fps_router_mod  # noqa: E402
from app.routers import psch as psch_router_mod  # noqa: E402
from app.services.duty import ensure_duty_day_initialized  # noqa: E402
from app.services.fleet import compute_psch_state_hashes, get_unit_fleet  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _seed_test_db() -> None:
    """Однократное заполнение тестовой БД демо-гарнизоном до запуска тестов."""
    with db_mod.SessionLocal() as db:
        seed_database(db)
        ensure_external_units_seeded(db)
        ensure_duty_day_initialized(db)


@pytest.fixture(autouse=True)
def isolated_db(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[Session, None, None]:
    """Изолирует каждый тест во внешней транзакции с SAVEPOINT и откатывает её после теста."""
    conn = db_mod.engine.connect()
    outer_tx = conn.begin()
    test_session_factory = sessionmaker(
        bind=conn,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    monkeypatch.setattr(db_mod, "SessionLocal", test_session_factory)
    monkeypatch.setattr(admin_views_mod, "SessionLocal", test_session_factory)
    monkeypatch.setattr(psch_router_mod, "SessionLocal", test_session_factory)
    monkeypatch.setattr(fps_router_mod, "SessionLocal", test_session_factory)

    def _override_get_db() -> Generator[Session, None, None]:
        session = test_session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[db_mod.get_db] = _override_get_db
    session = test_session_factory()
    try:
        yield session
    finally:
        session.close()
        app.dependency_overrides.pop(db_mod.get_db, None)
        outer_tx.rollback()
        conn.close()


@pytest.fixture()
def client() -> Generator[TestClient, None, None]:
    """HTTP-клиент FastAPI с изолированной БД."""
    with TestClient(app) as c:
        yield c


def extract_csrf(html: str) -> str:
    """Извлекает CSRF-токен из HTML-страницы."""
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert m, "CSRF-токен не найден в HTML"
    return m.group(1)


def login(client: TestClient, username: str, password: str) -> None:
    """Выполняет вход пользователя и проверяет редирект 303."""
    r = client.post(
        "/login",
        data={"username": username, "password": password},
        follow_redirects=False,
    )
    assert r.status_code == 303, f"Не удалось войти под {username}: {r.status_code}"


def build_submit_payload(
    db: Session, unit_id: int, duty_date: dt.date, csrf: str
) -> dict[str, str]:
    """Собирает полный валидный словарь формы подачи ПСЧ по текущему состоянию БД."""
    db.expire_all()
    rep = db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == unit_id, DailyReport.duty_date == duty_date
        )
    ).one()
    working, outgoing = get_unit_fleet(db, unit_id, duty_date, duty_date, prefer_snapshot=False)
    hashes = compute_psch_state_hashes(db, rep, working, outgoing)
    data: dict[str, str] = {
        "csrf_token": csrf,
        "duty_date": duty_date.isoformat(),
        "state_hash": hashes["state_hash"],
        "report_orig_hash": hashes["report_hash"],
        "fleet_vehicle_ids": ",".join(str(x) for x in hashes["fleet_ids"]),
        "use_extended_fields_present": "1",
        "use_extended_fields": "1" if rep.use_extended_fields else "0",
        "guard_number": str(rep.guard_number),
        "report_number": str(rep.report_number),
        "report_time_label": rep.report_time_label,
        "approver_title": rep.approver_title,
        "approver_fio": rep.approver_fio,
        "guard_chief_fio": rep.guard_chief_fio,
        "dispatcher_fio": rep.dispatcher_fio,
        "operational_car_until": rep.operational_car_until,
        "staff_authorized": str(rep.staff_authorized),
        "staff_listed": str(rep.staff_listed),
        "staff_present_regular": str(rep.staff_present_regular),
        "attached_nk": str(rep.attached_nk),
        "attached_disp": str(rep.attached_disp),
        "attached_ko": str(rep.attached_ko),
        "attached_drivers": str(rep.attached_drivers),
        "attached_firefighters": str(rep.attached_firefighters),
        "nk_status": rep.nk_status,
        "dispatchers_count": str(rep.dispatchers_count),
        "ko_count": str(rep.ko_count),
        "drivers_count": str(rep.drivers_count),
        "firefighters_count": str(rep.firefighters_count),
        "absent_vacation": str(rep.absent_vacation),
        "absent_sick": str(rep.absent_sick),
        "absent_trip": str(rep.absent_trip),
        "absent_other": str(rep.absent_other),
        "foam_stock_liters": str(rep.foam_stock_liters),
    }
    for v in working:
        p = f"v_{v.vehicle_id}_"
        data[p + "orig_hash"] = hashes["row_hashes"][v.vehicle_id]
        data[p + "status"] = v.status
        data[p + "dispatch_order"] = str(v.effective_dispatch_order or "")
        data[p + "crew_leader"] = v.crew_leader
        data[p + "crew_count"] = str(v.crew_count)
        data[p + "gdzs_count"] = str(v.gdzs_count)
        data[p + "vp_source_vehicle_id"] = str(v.vp_source_vehicle_id or "")
        data[p + "comment_reason"] = v.comment_reason or ""
        data[p + "comment_date"] = v.comment_date.isoformat() if v.comment_date else ""
        data[p + "sizod_air_count"] = str(v.sizod_air_count)
        data[p + "sizod_air_reserve_count"] = str(v.sizod_air_reserve_count)
        data[p + "sizod_oxygen_count"] = str(v.sizod_oxygen_count)
        data[p + "sizod_oxygen_reserve_count"] = str(v.sizod_oxygen_reserve_count)
        data[p + "gasi_count"] = str(v.gasi_count)
        data[p + "motopump_count"] = str(v.motopump_count)
        data[p + "suit_l1_count"] = str(v.suit_l1_count)
        data[p + "suit_task_count"] = str(v.suit_task_count)
        data[p + "suit_tok_count"] = str(v.suit_tok_count)
        data[p + "suit_hydro_count"] = str(v.suit_hydro_count)
        data[p + "foam_liters"] = str(v.foam_liters)
    return data


def make_isolated_schema_engine():
    """Создаёт отдельную временную схему PostgreSQL для CLI-тестов миграции/импорта."""
    schema = "test_" + uuid4().hex
    with db_mod.engine.begin() as conn:
        conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
    eng = create_engine(_test_url, connect_args={"options": f"-csearch_path={schema}"})
    return eng, schema


def drop_isolated_schema(eng, schema: str) -> None:
    eng.dispose()
    with db_mod.engine.begin() as conn:
        conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
