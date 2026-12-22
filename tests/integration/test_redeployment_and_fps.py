"""Интеграционные тесты: передислокация, СИЗОД на INCOMING и контур «Привлечение в ФПС»."""

from __future__ import annotations

import datetime as dt

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import VehicleStatus
from app.models import ExternalUnit, FpsEngagement, Redeployment, Unit, Vehicle
from app.services.duty import MSK, ensure_duty_day_initialized, get_current_duty_date
from tests.conftest import build_submit_payload, extract_csrf, login


def test_redeployment_incoming_sizod_editable_and_fps_follows_vehicle(
    client: TestClient, isolated_db: Session
):
    cur_date = get_current_duty_date()
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    psch68 = isolated_db.scalars(select(Unit).where(Unit.code == "68")).one()
    ac_21 = isolated_db.scalars(
        select(Vehicle).where(
            Vehicle.home_unit_id == psch21.id,
            Vehicle.short_label == "АЦ",
            Vehicle.status == VehicleStatus.INCLUDED,
        )
    ).first()
    assert ac_21 is not None
    orig_gasi = ac_21.gasi_count

    # Передаём АЦ из ПСЧ-21 в ПСЧ-68
    login(client, "pso_vyborg", "TestUser123")
    csrf = extract_csrf(client.get(f"/psch/{psch21.id}").text)
    r_red = client.post(
        f"/psch/{psch21.id}/redeploy",
        data={
            "csrf_token": csrf,
            "vehicle_id": str(ac_21.id),
            "to_unit_id": str(psch68.id),
            "end_duty_date": "",
        },
        follow_redirects=False,
    )
    assert r_red.status_code == 303

    # Принимающая ПСЧ-68 может редактировать все 4 поля СИЗОД на INCOMING машине
    login(client, "psch68", "TestUser123")
    csrf68 = extract_csrf(client.get(f"/psch/{psch68.id}").text)
    payload68 = build_submit_payload(isolated_db, psch68.id, cur_date, csrf68)
    payload68[f"v_{ac_21.id}_sizod_air_count"] = "6"
    payload68[f"v_{ac_21.id}_sizod_air_reserve_count"] = "2"
    payload68[f"v_{ac_21.id}_sizod_oxygen_count"] = "1"
    payload68[f"v_{ac_21.id}_sizod_oxygen_reserve_count"] = "1"
    r_ok = client.post(f"/psch/{psch68.id}/submit", data=payload68, follow_redirects=False)
    assert r_ok.status_code == 303

    isolated_db.expire_all()
    ac_after = isolated_db.get(Vehicle, ac_21.id)
    assert ac_after.sizod_air_count == 6
    assert ac_after.sizod_air_reserve_count == 2
    assert ac_after.sizod_oxygen_count == 1
    assert ac_after.sizod_oxygen_reserve_count == 1

    # Но редактирование остальных полей оснащения (ГАСИ) на INCOMING запрещено
    csrf68_2 = extract_csrf(client.get(f"/psch/{psch68.id}").text)
    payload68_bad = build_submit_payload(isolated_db, psch68.id, cur_date, csrf68_2)
    payload68_bad[f"v_{ac_21.id}_gasi_count"] = str(orig_gasi + 3)
    r_bad = client.post(f"/psch/{psch68.id}/submit", data=payload68_bad)
    assert r_bad.status_code == 400
    assert "кроме СИЗОД" in r_bad.text

    # ФПС: принимающая ПСЧ-68 может оформить выезд на INCOMING-машине
    ext1 = isolated_db.scalars(select(ExternalUnit).limit(1)).one()
    csrf_fps = extract_csrf(client.get(f"/psch/{psch68.id}/fps").text)
    r_fps_in = client.post(
        "/fps/create",
        data={
            "csrf_token": csrf_fps,
            "unit_id": str(psch68.id),
            "duty_date": cur_date.isoformat(),
            "vehicle_id": str(ac_21.id),
            "crew_count": "4",
            "external_unit_id": str(ext1.id),
            "start_time": "10:00",
            "end_time": "11:30",
            "mileage_km": "14.5",
            "return_to": f"/psch/{psch68.id}/fps",
        },
        follow_redirects=False,
    )
    assert r_fps_in.status_code == 303

    # Отдавшая ПСЧ-21 НЕ может оформить выезд на отданной (OUTGOING) машине
    login(client, "psch21", "TestUser123")
    csrf_fps21 = extract_csrf(client.get(f"/psch/{psch21.id}/fps").text)
    r_fps_out = client.post(
        "/fps/create",
        data={
            "csrf_token": csrf_fps21,
            "unit_id": str(psch21.id),
            "duty_date": cur_date.isoformat(),
            "vehicle_id": str(ac_21.id),
            "crew_count": "4",
            "external_unit_id": str(ext1.id),
            "start_time": "12:00",
            "end_time": "13:00",
            "mileage_km": "5",
            "return_to": f"/psch/{psch21.id}/fps",
        },
    )
    assert r_fps_out.status_code == 400
    assert "не находится" in r_fps_out.text

    # Автовозврат в 09:00 следующих суток закрывает передислокацию
    next_day = cur_date + dt.timedelta(days=1)
    ensure_duty_day_initialized(
        isolated_db,
        next_day,
        now=dt.datetime.combine(next_day, dt.time(9, 0), tzinfo=MSK),
    )
    red_closed = isolated_db.scalars(
        select(Redeployment).where(Redeployment.vehicle_id == ac_21.id)
    ).one()
    assert red_closed.status == "CLOSED"


def test_fps_archive_rbac_open_prev_day_block_and_nan_mileage(
    client: TestClient, isolated_db: Session
):
    cur_date = get_current_duty_date()
    yesterday = cur_date - dt.timedelta(days=1)
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    ac_21 = isolated_db.scalars(
        select(Vehicle).where(Vehicle.home_unit_id == psch21.id, Vehicle.short_label == "АЦ")
    ).first()
    ext1 = isolated_db.scalars(select(ExternalUnit).limit(1)).one()
    assert ac_21 is not None

    # PSCH_DISPATCHER НЕ может создавать архивный выезд ФПС за прошлые сутки
    login(client, "psch21", "TestUser123")
    csrf_psch = extract_csrf(client.get(f"/psch/{psch21.id}/fps").text)
    r_forbid = client.post(
        "/fps/create",
        data={
            "csrf_token": csrf_psch,
            "unit_id": str(psch21.id),
            "duty_date": yesterday.isoformat(),
            "vehicle_id": str(ac_21.id),
            "crew_count": "5",
            "external_unit_id": str(ext1.id),
            "start_time": "10:00",
            "end_time": "",
            "return_to": f"/psch/{psch21.id}/fps",
        },
    )
    assert r_forbid.status_code == 403

    # PSO_DISPATCHER МОЖЕТ создать архивный выезд (открытый) за прошлые сутки
    login(client, "pso_vyborg", "TestUser123")
    csrf_pso = extract_csrf(client.get(f"/psch/{psch21.id}/fps").text)
    r_arch_ok = client.post(
        "/fps/create",
        data={
            "csrf_token": csrf_pso,
            "unit_id": str(psch21.id),
            "duty_date": yesterday.isoformat(),
            "vehicle_id": str(ac_21.id),
            "crew_count": "5",
            "external_unit_id": str(ext1.id),
            "start_time": "22:00",
            "end_time": "",
            "return_to": f"/psch/{psch21.id}/fps",
        },
        follow_redirects=False,
    )
    assert r_arch_ok.status_code == 303
    arch_eng = isolated_db.scalars(
        select(FpsEngagement).where(
            FpsEngagement.vehicle_id == ac_21.id,
            FpsEngagement.duty_date == yesterday,
        )
    ).one()

    # PSCH_DISPATCHER НЕ может удалить или править архивный выезд
    login(client, "psch21", "TestUser123")
    csrf_psch2 = extract_csrf(client.get(f"/psch/{psch21.id}/fps").text)
    r_del_forbid = client.post(
        f"/fps/{arch_eng.id}/delete",
        data={"csrf_token": csrf_psch2, "return_to": f"/psch/{psch21.id}/fps"},
    )
    assert r_del_forbid.status_code == 403

    # Нельзя создать новый выезд на сегодня, пока висит незакрытый выезд за прошлые сутки
    r_open_block = client.post(
        "/fps/create",
        data={
            "csrf_token": csrf_psch2,
            "unit_id": str(psch21.id),
            "duty_date": cur_date.isoformat(),
            "vehicle_id": str(ac_21.id),
            "crew_count": "5",
            "external_unit_id": str(ext1.id),
            "start_time": "10:00",
            "end_time": "11:00",
            "mileage_km": "10",
            "return_to": f"/psch/{psch21.id}/fps",
        },
    )
    assert r_open_block.status_code == 400
    assert "незакрытое привлечение за прошлые сутки" in r_open_block.text

    # PSO_DISPATCHER закрывает вчерашний выезд, но NaN пробег отвергается
    login(client, "pso_vyborg", "TestUser123")
    csrf_pso2 = extract_csrf(client.get(f"/psch/{psch21.id}/fps").text)
    r_nan = client.post(
        f"/fps/{arch_eng.id}/update",
        data={
            "csrf_token": csrf_pso2,
            "unit_id": str(psch21.id),
            "duty_date": yesterday.isoformat(),
            "vehicle_id": str(ac_21.id),
            "crew_count": "5",
            "external_unit_id": str(ext1.id),
            "start_time": "22:00",
            "end_time": "23:30",
            "mileage_km": "NaN",
            "return_to": f"/psch/{psch21.id}/fps",
        },
    )
    assert r_nan.status_code == 400
    assert "конечным числом" in r_nan.text
