"""Интеграционные тесты роли VIEWER, сессионных черновиков, расширенных полей и подписей автора."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models import DailyReport, ExternalUnit, ReportDraft, Unit, User, Vehicle
from app.services.duty import get_current_duty_date
from tests.conftest import build_submit_payload, extract_csrf, login


def test_viewer_garrison_and_pso_read_only_and_mutation_blocks(
    client: TestClient, isolated_db: Session
):
    """Гарнизонный и отрядный VIEWER читают экраны/выгрузки, но получают 403 на POST и /admin/."""
    cur_date = get_current_duty_date()
    pso_vyb = isolated_db.scalars(
        select(Unit).where(Unit.code == "Выборгский", Unit.unit_type == "PSO")
    ).one()
    pso_other = isolated_db.scalars(
        select(Unit).where(
            Unit.unit_type == "PSO",
            Unit.is_active.is_(True),
            Unit.id != pso_vyb.id,
        )
    ).first()
    assert pso_other is not None
    psch21 = isolated_db.scalars(
        select(Unit).where(Unit.code == "21", Unit.unit_type == "PSCH")
    ).one()
    veh21 = isolated_db.scalars(
        select(Vehicle).where(Vehicle.home_unit_id == psch21.id, Vehicle.is_active.is_(True))
    ).first()
    ext = isolated_db.scalars(select(ExternalUnit).limit(1)).first()
    assert veh21 is not None and ext is not None

    # 1. Гарнизонный VIEWER (unit_id=None)
    gar_viewer = User(
        username="viewer_gar",
        password_hash=hash_password("TestUser123"),
        full_name="Наблюдатель гарнизона",
        role="VIEWER",
        unit_id=None,
        is_active=True,
    )
    isolated_db.add(gar_viewer)
    isolated_db.commit()

    login(client, "viewer_gar", "TestUser123")
    for url in (
        "/dashboard",
        "/api/dashboard/v2",
        f"/pso/{pso_vyb.id}",
        f"/psch/{psch21.id}",
        "/repairs",
        "/api/repairs",
        "/fps",
        "/api/fps",
        f"/export/docx/pso/{pso_vyb.id}?date={cur_date.isoformat()}",
        f"/export/excel/pso/{pso_vyb.id}?date={cur_date.isoformat()}",
        f"/export/excel/pso/{pso_vyb.id}?date={cur_date.isoformat()}&pps=1",
    ):
        resp = client.get(url)
        assert resp.status_code == 200, f"VIEWER не смог открыть {url}: {resp.status_code}"

    # Запрет админки и всех POST-мутаций
    assert client.get("/admin/").status_code == 403
    csrf_v = extract_csrf(client.get(f"/psch/{psch21.id}").text)
    payload = build_submit_payload(isolated_db, psch21.id, cur_date, csrf_v)
    assert (
        client.post(
            f"/psch/{psch21.id}/submit",
            data=payload,
            headers={"Origin": "http://testserver"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/pso/{pso_vyb.id}/meta",
            data={"csrf_token": csrf_v, "duty_date": cur_date.isoformat()},
            headers={"Origin": "http://testserver"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/fps/create",
            data={
                "csrf_token": csrf_v,
                "duty_date": cur_date.isoformat(),
                "unit_id": str(psch21.id),
                "vehicle_id": str(veh21.id),
                "external_unit_id": str(ext.id),
                "start_time": "10:00",
                "end_time": "11:00",
                "mileage_km": "5",
            },
            headers={"Origin": "http://testserver"},
        ).status_code
        == 403
    )

    # 2. Отрядный VIEWER (привязан к Выборгскому ПСО) — не видит Приморский ПСО
    pso_viewer = User(
        username="viewer_vyb",
        password_hash=hash_password("TestUser123"),
        full_name="Наблюдатель Выборгского ПСО",
        role="VIEWER",
        unit_id=pso_vyb.id,
        is_active=True,
    )
    isolated_db.add(pso_viewer)
    isolated_db.commit()

    login(client, "viewer_vyb", "TestUser123")
    assert client.get(f"/pso/{pso_vyb.id}").status_code == 200
    assert client.get(f"/pso/{pso_other.id}").status_code == 403
    assert client.get("/admin/").status_code == 403


def test_independent_session_drafts_and_clear_on_submit(client: TestClient, isolated_db: Session):
    """Черновики ReportDraft изолированы по сессиям и очищаются после подачи записки."""
    cur_date = get_current_duty_date()
    psch21 = isolated_db.scalars(
        select(Unit).where(Unit.code == "21", Unit.unit_type == "PSCH")
    ).one()

    # Первая сессия (psch21) сохраняет черновик перед передислокацией
    login(client, "psch21", "TestUser123")
    csrf1 = extract_csrf(client.get(f"/psch/{psch21.id}").text)
    payload1 = build_submit_payload(isolated_db, psch21.id, cur_date, csrf1)
    orig_chief = payload1["guard_chief_fio"]
    payload1["guard_chief_fio"] = "Черновик-Сессия-1"
    r_d1 = client.post(
        f"/psch/{psch21.id}/draft?duty_date={cur_date.isoformat()}",
        json={"guard_chief_fio": ["Черновик-Сессия-1", orig_chief]},
        headers={"Origin": "http://testserver", "X-CSRF-Token": csrf1},
    )
    assert r_d1.status_code == 200

    # Вторая независимая сессия (admin) сохраняет свой черновик
    with TestClient(client.app) as client2:
        login(client2, "admin", "TestAdmin123")
        csrf2 = extract_csrf(client2.get(f"/psch/{psch21.id}").text)
        r_d2 = client2.post(
            f"/psch/{psch21.id}/draft?duty_date={cur_date.isoformat()}",
            json={"guard_chief_fio": ["Черновик-Сессия-2", orig_chief]},
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf2},
        )
        assert r_d2.status_code == 200

        # В БД хранятся 2 независимых черновика для двух сессий с разными значениями
        isolated_db.expire_all()
        drafts = isolated_db.scalars(
            select(ReportDraft).where(
                ReportDraft.unit_id == psch21.id,
                ReportDraft.duty_date == cur_date,
            )
        ).all()
        assert len(drafts) == 2
        assert len({d.session_hash for d in drafts}) == 2
        draft_vals = {d.fields["guard_chief_fio"][0] for d in drafts}
        assert draft_vals == {"Черновик-Сессия-1", "Черновик-Сессия-2"}

    # После подачи первой сессией её черновик очищается
    r_sub = client.post(
        f"/psch/{psch21.id}/submit",
        data=payload1,
        headers={"Origin": "http://testserver"},
        follow_redirects=False,
    )
    assert r_sub.status_code == 303
    isolated_db.expire_all()
    remaining = isolated_db.scalars(
        select(ReportDraft).where(
            ReportDraft.unit_id == psch21.id,
            ReportDraft.duty_date == cur_date,
        )
    ).all()
    assert len(remaining) == 1


def test_extended_fields_preservation_when_toggled_off(client: TestClient, isolated_db: Session):
    """Снятие галочки use_extended_fields не затирает скрытые расширенные поля в БД."""
    login(client, "admin", "TestAdmin123")
    cur_date = get_current_duty_date()
    psch21 = isolated_db.scalars(
        select(Unit).where(Unit.code == "21", Unit.unit_type == "PSCH")
    ).one()

    rep_before = isolated_db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == psch21.id, DailyReport.duty_date == cur_date
        )
    ).one()
    orig_foam = rep_before.foam_stock_liters
    orig_ko = rep_before.ko_count
    orig_vac = rep_before.absent_vacation

    csrf = extract_csrf(client.get(f"/psch/{psch21.id}").text)
    payload = build_submit_payload(isolated_db, psch21.id, cur_date, csrf)
    payload["use_extended_fields"] = "0"
    # При выключенном расширенном режиме скрытые расширенные поля сохраняют прежние значения в БД
    payload["foam_stock_liters"] = "0"
    payload["ko_count"] = "0"
    payload["absent_vacation"] = "0"
    r = client.post(
        f"/psch/{psch21.id}/submit",
        data=payload,
        headers={"Origin": "http://testserver"},
        follow_redirects=False,
    )
    assert r.status_code == 303

    isolated_db.expire_all()
    rep_after = isolated_db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == psch21.id, DailyReport.duty_date == cur_date
        )
    ).one()
    assert rep_after.use_extended_fields is False
    assert rep_after.foam_stock_liters == orig_foam
    assert rep_after.ko_count == orig_ko
    assert rep_after.absent_vacation == orig_vac


def test_author_labels_anonymized_in_history_and_fps(client: TestClient, isolated_db: Session):
    """В истории записки и журнале ФПС автор отображается обезличенно: Диспетчер / Отряд / ОМиП."""
    cur_date = get_current_duty_date()
    psch21 = isolated_db.scalars(
        select(Unit).where(Unit.code == "21", Unit.unit_type == "PSCH")
    ).one()
    veh21 = isolated_db.scalars(
        select(Vehicle).where(Vehicle.home_unit_id == psch21.id, Vehicle.is_active.is_(True))
    ).first()
    ext = isolated_db.scalars(select(ExternalUnit).limit(1)).first()
    assert veh21 is not None and ext is not None

    # Подача от psch21 -> «Диспетчер»
    login(client, "psch21", "TestUser123")
    csrf1 = extract_csrf(client.get(f"/psch/{psch21.id}").text)
    p1 = build_submit_payload(isolated_db, psch21.id, cur_date, csrf1)
    p1["guard_chief_fio"] = "НК Проверка 1"
    assert (
        client.post(
            f"/psch/{psch21.id}/submit",
            data=p1,
            headers={"Origin": "http://testserver"},
            follow_redirects=False,
        ).status_code
        == 303
    )

    # Подача от pso_vyborg -> «Отряд»
    login(client, "pso_vyborg", "TestUser123")
    csrf2 = extract_csrf(client.get(f"/psch/{psch21.id}").text)
    p2 = build_submit_payload(isolated_db, psch21.id, cur_date, csrf2)
    p2["guard_chief_fio"] = "НК Проверка 2"
    assert (
        client.post(
            f"/psch/{psch21.id}/submit",
            data=p2,
            headers={"Origin": "http://testserver"},
            follow_redirects=False,
        ).status_code
        == 303
    )

    # Подача и ФПС от admin -> «ОМиП»
    login(client, "admin", "TestAdmin123")
    csrf3 = extract_csrf(client.get(f"/psch/{psch21.id}").text)
    p3 = build_submit_payload(isolated_db, psch21.id, cur_date, csrf3)
    p3["guard_chief_fio"] = "НК Проверка 3"
    assert (
        client.post(
            f"/psch/{psch21.id}/submit",
            data=p3,
            headers={"Origin": "http://testserver"},
            follow_redirects=False,
        ).status_code
        == 303
    )

    hist_html = client.get(f"/psch/{psch21.id}/history?date={cur_date.isoformat()}").text
    assert "Диспетчер" in hist_html
    assert "Отряд" in hist_html
    assert "ОМиП" in hist_html

    csrf_fps = extract_csrf(client.get("/fps").text)
    r_fps = client.post(
        "/fps/create",
        data={
            "csrf_token": csrf_fps,
            "duty_date": cur_date.isoformat(),
            "unit_id": str(psch21.id),
            "vehicle_id": str(veh21.id),
            "external_unit_id": str(ext.id),
            "start_time": "10:00",
            "end_time": "11:00",
            "mileage_km": "10",
        },
        headers={"Origin": "http://testserver"},
        follow_redirects=False,
    )
    assert r_fps.status_code == 303
    fps_html = client.get(
        f"/psch/{psch21.id}/fps?date_from={cur_date.isoformat()}&date_to={cur_date.isoformat()}"
    ).text
    assert "ОМиП" in fps_html
