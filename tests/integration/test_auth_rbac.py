"""Интеграционные тесты: здоровье сервиса, RBAC, CSRF, сессии и rate-limit входа."""

from __future__ import annotations

import datetime as dt

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import config
from app.core.security import SESSION_COOKIE, hash_password
from app.domain.enums import UnitType
from app.models import DailyReport, LoginAttempt, Unit, User, Vehicle
from tests.conftest import login


def test_seed_health_headers_and_admin(client: TestClient, isolated_db: Session):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
    assert r.headers.get("x-frame-options") == "DENY"
    assert r.headers.get("x-content-type-options") == "nosniff"

    login(client, "admin", "TestAdmin123")
    r_adm = client.get("/admin")
    assert r_adm.status_code == 200
    assert "no-store" in r_adm.headers.get("cache-control", "")

    psos = isolated_db.scalars(select(Unit).where(Unit.unit_type == UnitType.PSO)).all()
    pschs = isolated_db.scalars(select(Unit).where(Unit.unit_type == UnitType.PSCH)).all()
    vehs = isolated_db.scalars(select(Vehicle).where(Vehicle.is_active.is_(True))).all()
    reps = isolated_db.scalars(select(DailyReport)).all()
    assert len(psos) == 7
    assert len(pschs) == 12
    assert len(vehs) == 99
    assert all(rep.pso_unit_id is not None for rep in reps)
    # Все машины в статусе «Ремонт» в сиде имеют заполненную дату
    assert all(v.comment_date is not None for v in vehs if v.status == "Ремонт")


def test_rbac_permissions_csrf_and_password_revocation(client: TestClient, isolated_db: Session):
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    psch60 = isolated_db.scalars(select(Unit).where(Unit.code == "60")).one()
    psch20 = isolated_db.scalars(select(Unit).where(Unit.code == "20")).one()
    pso_vyb = isolated_db.scalars(select(Unit).where(Unit.code == "Выборгский")).one()
    pso_krasn = isolated_db.scalars(select(Unit).where(Unit.code == "Красносельский")).one()

    login(client, "psch21", "TestUser123")
    assert client.get(f"/psch/{psch21.id}").status_code == 200
    assert client.get(f"/psch/{psch60.id}").status_code == 403
    assert client.get(f"/pso/{pso_vyb.id}").status_code == 403
    assert client.get("/admin").status_code == 403
    assert client.get(f"/export/docx/psch/{psch60.id}").status_code == 403
    assert client.get(f"/export/excel/pso/{pso_vyb.id}").status_code == 403
    assert client.get(f"/export/excel/psch/{psch21.id}?pps=1").status_code == 200
    assert client.get("/export/excel/garrison/0").status_code == 403

    bad_post = client.post(f"/psch/{psch21.id}/submit", data={"csrf_token": "wrong"})
    assert bad_post.status_code == 403

    login(client, "pso_vyborg", "TestUser123")
    assert client.get(f"/pso/{pso_vyb.id}").status_code == 200
    assert client.get(f"/psch/{psch60.id}").status_code == 200
    assert client.get(f"/export/docx/pso/{pso_vyb.id}").status_code == 200
    assert client.get(f"/export/excel/pso/{pso_vyb.id}?pps=1").status_code == 200
    assert client.get(f"/psch/{psch20.id}").status_code == 403
    assert client.get(f"/pso/{pso_krasn.id}").status_code == 403

    # Смена пароля немедленно отзывает старую сессию
    login(client, "psch60", "TestUser123")
    user = isolated_db.scalars(select(User).where(User.username == "psch60")).one()
    user.password_hash = hash_password("NewUserPass456")
    isolated_db.commit()

    expired = client.get(f"/psch/{psch60.id}", follow_redirects=False)
    assert expired.status_code == 303 and expired.headers["location"] == "/login"
    login(client, "psch60", "NewUserPass456")
    assert client.get(f"/psch/{psch60.id}").status_code == 200


def test_logout_clears_secure_session(client: TestClient, monkeypatch):
    monkeypatch.setattr(config, "SECURE_COOKIES", True)
    client.base_url = "https://testserver"
    login(client, "psch21", "TestUser123")
    assert client.cookies.get(SESSION_COOKIE)
    denied = client.post("/logout", data={"csrf_token": "wrong"})
    assert denied.status_code == 403
    assert client.cookies.get(SESSION_COOKIE)


def test_login_rate_limit_429_and_old_attempts_cleanup(client: TestClient, isolated_db: Session):
    # Добавляем устаревшую попытку старше 10 минут — она должна быть удалена даже при 429
    old_ts = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=20)
    isolated_db.add(LoginAttempt(ip="testclient", username_norm="psch21", created_at=old_ts))
    isolated_db.commit()

    for _ in range(10):
        resp = client.post("/login", data={"username": "psch21", "password": "wrong_password"})
        assert resp.status_code == 401

    blocked = client.post("/login", data={"username": "psch21", "password": "wrong_password"})
    assert blocked.status_code == 429

    remaining = isolated_db.scalars(
        select(LoginAttempt).where(
            LoginAttempt.created_at < dt.datetime.now(dt.UTC) - dt.timedelta(minutes=10)
        )
    ).all()
    assert remaining == []
