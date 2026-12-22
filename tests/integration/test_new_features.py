"""Интеграционные тесты: дата окончания ремонта, техника ПСО и переключатель прочей техники."""

from __future__ import annotations

import datetime as dt

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DailyReport, Unit, Vehicle, VehicleType
from app.services.duty import get_current_duty_date
from tests.conftest import (
    build_submit_payload,
    extract_csrf,
    login,
)


def test_repair_expected_end_date_validation_and_clear(client: TestClient, isolated_db: Session):
    cur_date = get_current_duty_date()
    psch = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    veh = isolated_db.scalars(
        select(Vehicle).where(Vehicle.home_unit_id == psch.id, Vehicle.is_active.is_(True))
    ).first()
    assert veh is not None

    login(client, "admin", "TestAdmin123")
    page = client.get(f"/psch/{psch.id}")
    assert page.status_code == 200
    assert "Резерв СИЗОД" in page.text

    # 1. Дата окончания раньше даты постановки — отклоняется (400)
    bad_payload = build_submit_payload(isolated_db, psch.id, cur_date, extract_csrf(page.text))
    bad_payload[f"v_{veh.id}_status"] = "Ремонт"
    bad_payload[f"v_{veh.id}_crew_count"] = "0"
    bad_payload[f"v_{veh.id}_gdzs_count"] = "0"
    bad_payload[f"v_{veh.id}_crew_leader"] = "-"
    bad_payload[f"v_{veh.id}_comment_reason"] = "Двигатель"
    bad_payload[f"v_{veh.id}_comment_date"] = cur_date.isoformat()
    bad_payload[f"v_{veh.id}_repair_expected_end_date"] = (
        cur_date - dt.timedelta(days=1)
    ).isoformat()
    r_bad = client.post(f"/psch/{psch.id}/submit", data=bad_payload, follow_redirects=False)
    assert r_bad.status_code == 400
    assert "раньше даты постановки" in r_bad.text

    # 2. Корректная дата окончания сохраняется и попадает в /api/repairs
    expected_end = cur_date + dt.timedelta(days=5)
    ok_payload = dict(bad_payload)
    ok_payload[f"v_{veh.id}_repair_expected_end_date"] = expected_end.isoformat()
    r_ok = client.post(f"/psch/{psch.id}/submit", data=ok_payload, follow_redirects=False)
    assert r_ok.status_code == 303

    isolated_db.expire_all()
    rep_api = client.get(f"/api/repairs?psch={psch.id}").json()
    matched = [i for i in rep_api["items"] if i["vehicle_id"] == veh.id]
    assert len(matched) == 1
    assert matched[0]["expected_end_iso"] == expected_end.isoformat()

    # 3. При выходе из ремонта дата окончания очищается
    page2 = client.get(f"/psch/{psch.id}")
    exit_payload = build_submit_payload(isolated_db, psch.id, cur_date, extract_csrf(page2.text))
    exit_payload[f"v_{veh.id}_status"] = "Резерв"
    exit_payload[f"v_{veh.id}_crew_count"] = "0"
    exit_payload[f"v_{veh.id}_gdzs_count"] = "0"
    exit_payload[f"v_{veh.id}_crew_leader"] = "-"
    r_exit = client.post(f"/psch/{psch.id}/submit", data=exit_payload, follow_redirects=False)
    assert r_exit.status_code == 303

    isolated_db.expire_all()
    veh_refreshed = isolated_db.get(Vehicle, veh.id)
    assert veh_refreshed is not None
    assert veh_refreshed.repair_expected_end_date is None


def test_pso_direct_vehicle_and_include_other_filter(client: TestClient, isolated_db: Session):
    cur_date = get_current_duty_date()
    # Создаём автономное ПСО «Гараж» без ПСЧ и привязываем к нему непожарную машину
    garage = Unit(
        unit_type="PSO",
        code="GARAGE",
        name="Гараж ПСО",
        short_name="Гараж",
        sort_order=900,
        is_active=True,
    )
    isolated_db.add(garage)
    isolated_db.flush()

    vt_other = VehicleType(
        name="Автобус",
        short_code="АВТ",
        category="OTHER",
        kind="OTHER",
        family_code="АВТ",
        has_dispatch_order=False,
        is_aerial=False,
        show_in_excel_summary=True,
        sort_order=500,
        is_active=True,
    )
    isolated_db.add(vt_other)
    isolated_db.flush()

    bus = Vehicle(
        home_unit_id=garage.id,
        vehicle_type_id=vt_other.id,
        full_type_label="Автобус",
        short_label="АВТ",
        model="ПАЗ-3205",
        plate_number="А001АА78",
        status="Резерв",
        is_active=True,
    )
    isolated_db.add(bus)
    isolated_db.commit()

    login(client, "admin", "TestAdmin123")
    page = client.get(f"/pso/{garage.id}")
    assert page.status_code == 200
    assert "ПАЗ-3205" in page.text

    csrf = extract_csrf(page.text)
    import re

    state_m = re.search(r'name="state_hash"\s+value="([^"]+)"', page.text)
    rep_m = re.search(r'name="report_orig_hash"\s+value="([^"]+)"', page.text)
    assert state_m and rep_m

    # Подаём сведения по технике ПСО со статусом Ремонт и плановой датой окончания
    end_d = cur_date + dt.timedelta(days=3)
    form_data = {
        "csrf_token": csrf,
        "duty_date": cur_date.isoformat(),
        "state_hash": state_m.group(1),
        "report_orig_hash": rep_m.group(1),
        "fleet_vehicle_ids": str(bus.id),
        f"v_{bus.id}_status": "Ремонт",
        f"v_{bus.id}_crew_leader": "-",
        f"v_{bus.id}_crew_count": "0",
        f"v_{bus.id}_comment_reason": "КПП",
        f"v_{bus.id}_comment_date": cur_date.isoformat(),
        f"v_{bus.id}_repair_expected_end_date": end_d.isoformat(),
    }
    r_sub = client.post(f"/pso/{garage.id}/fleet", data=form_data, follow_redirects=False)
    assert r_sub.status_code == 303

    isolated_db.expire_all()
    pso_rep = isolated_db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == garage.id, DailyReport.duty_date == cur_date
        )
    ).first()
    assert pso_rep is not None and pso_rep.is_submitted

    # По умолчанию (include_other=false) прочая техника не попадает в /api/repairs и /api/tech-history
    rep_fire = client.get(f"/api/repairs?pso={garage.id}").json()
    assert not any(i["vehicle_id"] == bus.id for i in rep_fire["items"])
    th_fire = client.get(f"/api/tech-history?pso={garage.id}").json()
    assert not any(i["vehicle_id"] == bus.id for i in th_fire["items"])

    # При include_other=1 машина Гаража видна и в ремонтах, и в истории, и по клику /api/tech-history/{id}
    rep_all = client.get(f"/api/repairs?pso={garage.id}&include_other=1").json()
    bus_items = [i for i in rep_all["items"] if i["vehicle_id"] == bus.id]
    assert len(bus_items) == 1
    assert bus_items[0]["expected_end_iso"] == end_d.isoformat()

    th_all = client.get(f"/api/tech-history?pso={garage.id}&include_other=1").json()
    assert any(i["vehicle_id"] == bus.id and i["type_group"] == "other" for i in th_all["items"])

    th_one = client.get(f"/api/tech-history/{bus.id}")
    assert th_one.status_code == 200
    assert th_one.json()["vehicle"]["vehicle_id"] == bus.id

    # В Excel ОМиП по ПСО выгрузка успешно собирается
    r_xlsx = client.get(f"/export/excel/pso/{garage.id}")
    assert r_xlsx.status_code == 200
    assert len(r_xlsx.content) > 1000


def test_tech_history_blocks_cross_pso_access(client: TestClient, isolated_db: Session):
    """Диспетчер ПСО не может получить историю техники чужого ПСО через ?psch=."""
    pso_user = isolated_db.scalars(
        select(Unit).where(Unit.unit_type == "PSO", Unit.is_active.is_(True))
    ).all()
    assert len(pso_user) >= 2
    from app.models import User

    disp = isolated_db.scalars(
        select(User).where(User.role == "PSO_DISPATCHER", User.is_active.is_(True))
    ).first()
    assert disp is not None and disp.unit_id is not None
    foreign_psch = isolated_db.scalars(
        select(Unit).where(
            Unit.unit_type == "PSCH",
            Unit.parent_id != disp.unit_id,
            Unit.is_active.is_(True),
        )
    ).first()
    assert foreign_psch is not None

    login(client, disp.username, "TestUser123")
    r = client.get(f"/api/tech-history?psch={foreign_psch.id}")
    assert r.status_code == 200
    assert r.json()["items"] == []


def test_fps_cancelled_redeployment_history_and_close_past_open(
    client: TestClient, isolated_db: Session
):
    """Досрочный возврат (CANCELLED) на следующие сутки сохраняет историю ФПС, а ПСЧ может закрыть прошлый незакрытый выезд."""
    from app.models import ExternalUnit, FpsEngagement, Redeployment, User
    from app.services.fps.crud import update_fps_engagement
    from app.services.fps.validation import _is_vehicle_at_unit_on_date

    cur_date = get_current_duty_date()
    yesterday = cur_date - dt.timedelta(days=1)

    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    psch68 = isolated_db.scalars(select(Unit).where(Unit.code == "68")).one()
    veh = isolated_db.scalars(
        select(Vehicle).where(Vehicle.home_unit_id == psch21.id, Vehicle.is_active.is_(True))
    ).first()
    assert veh is not None

    # Передали вчера, досрочно вернули сегодня (CANCELLED) — за вчера машина была в ПСЧ-68
    red = Redeployment(
        vehicle_id=veh.id,
        from_unit_id=psch21.id,
        to_unit_id=psch68.id,
        start_duty_date=yesterday,
        end_duty_date=cur_date + dt.timedelta(days=2),
        status="CANCELLED",
        created_at=dt.datetime.combine(yesterday, dt.time(10, 0)),
        closed_at=dt.datetime.combine(cur_date, dt.time(11, 0)),
    )
    isolated_db.add(red)
    isolated_db.flush()
    assert _is_vehicle_at_unit_on_date(isolated_db, veh, psch68.id, yesterday, cur_date)
    assert not _is_vehicle_at_unit_on_date(isolated_db, veh, psch21.id, yesterday, cur_date)

    # Незакрытый вчерашний выезд ФПС: диспетчер ПСЧ-21 может его закрыть (указать end_time и пробег)
    psch_disp = isolated_db.scalars(
        select(User).where(
            User.role == "PSCH_DISPATCHER",
            User.unit_id == psch21.id,
            User.is_active.is_(True),
        )
    ).first()
    ext = isolated_db.scalars(select(ExternalUnit).where(ExternalUnit.is_active.is_(True))).first()
    assert psch_disp is not None and ext is not None

    eng = FpsEngagement(
        duty_date=yesterday,
        unit_id=psch21.id,
        pso_unit_id=psch21.parent_id,
        vehicle_id=veh.id,
        external_unit_id=ext.id,
        external_unit_other="",
        crew_count=4,
        mileage_km=None,
        started_at=dt.datetime.combine(yesterday, dt.time(12, 0)),
        ended_at=None,
        note="",
        is_deleted=False,
        created_by=psch_disp.id,
        created_at=dt.datetime.combine(yesterday, dt.time(12, 0)),
    )
    isolated_db.add(eng)
    isolated_db.commit()

    updated = update_fps_engagement(
        isolated_db,
        psch_disp,
        eng.id,
        {
            "duty_date": yesterday.isoformat(),
            "unit_id": str(psch21.id),
            "vehicle_id": str(veh.id),
            "external_unit_id": str(ext.id),
            "crew_count": "4",
            "start_time": "12:00",
            "end_time": "15:30",
            "mileage_km": "24.5",
            "note": "Закрыто после смены",
        },
    )
    assert updated.ended_at == dt.datetime.combine(yesterday, dt.time(15, 30))
    assert float(updated.mileage_km or 0) == 24.5
