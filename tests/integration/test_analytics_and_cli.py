"""Интеграционные тесты: дашборд, ремонты (psch/type_id), высотная (OUTGOING), история и CLI."""

from __future__ import annotations

import datetime as dt

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import Base
from app.domain.enums import RedeploymentDirection
from app.models import (
    DailyReport,
    DailyReportVehicle,
    Unit,
    Vehicle,
    VehicleType,
)
from app.services.duty import get_current_duty_date
from tests.conftest import (
    drop_isolated_schema,
    login,
    make_isolated_schema_engine,
)


def test_repairs_api_filters_psch_and_type_id(client: TestClient, isolated_db: Session):
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    vt_ac = isolated_db.scalars(select(VehicleType).where(VehicleType.short_code == "АЦ")).one()

    login(client, "admin", "TestAdmin123")
    r = client.get(f"/api/repairs?psch={psch21.id}&type_id={vt_ac.id}")
    assert r.status_code == 200
    data = r.json()
    assert data["meta"]["selected_psch_id"] == psch21.id
    assert data["meta"]["selected_type_id"] == vt_ac.id
    assert all(item["unit_id"] == psch21.id for item in data["items"])
    assert all(item["type_id"] == vt_ac.id for item in data["items"])


def test_outgoing_aerial_bound_to_effective_unit_not_giving_unit(
    client: TestClient, isolated_db: Session
):
    cur_date = get_current_duty_date()
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    psch68 = isolated_db.scalars(select(Unit).where(Unit.code == "68")).one()

    # Убираем у ПСЧ-68 статус поданной записки, а в снимке ПСЧ-21 помечаем единственную
    # включённую АЛ-50 как OUTGOING в ПСЧ-68: она НЕ должна закрывать ПСЧ-21!
    rep68 = isolated_db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == psch68.id, DailyReport.duty_date == cur_date
        )
    ).one()
    rep68.is_submitted = False

    rep21 = isolated_db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == psch21.id, DailyReport.duty_date == cur_date
        )
    ).one()
    al50_drv = isolated_db.scalars(
        select(DailyReportVehicle).where(
            DailyReportVehicle.daily_report_id == rep21.id,
            DailyReportVehicle.short_label == "АЛ-50",
        )
    ).one()
    al50_drv.redeployment_direction = RedeploymentDirection.OUTGOING
    al50_drv.effective_unit_id = psch68.id
    isolated_db.commit()

    login(client, "admin", "TestAdmin123")
    data = client.get("/api/aerial").json()
    # АЛ-50 привязана к ПСЧ-68 (принимающей), а ПСЧ-21 теперь без боевой высотной (только АЛ-30 в ремонте)
    al50_items = [i for i in data["items"] if i["vehicle_id"] == al50_drv.vehicle_id]
    assert len(al50_items) == 1
    assert al50_items[0]["unit_id"] == psch68.id
    uncovered_ids = {u["unit_id"] for u in data["uncovered_units"]}
    assert psch21.id in uncovered_ids


def test_dashboard_and_tech_history_endpoints(client: TestClient, isolated_db: Session):
    login(client, "admin", "TestAdmin123")
    r_dash = client.get("/api/dashboard/v2")
    assert r_dash.status_code == 200
    dash = r_dash.json()
    assert dash["fleet"]["total"] > 0
    assert dash["staff"]["submitted_count"] == 12

    r_hist = client.get("/api/tech-history")
    assert r_hist.status_code == 200
    hist = r_hist.json()
    assert len(hist["items"]) > 0
    vid = hist["items"][0]["vehicle_id"]
    r_one = client.get(f"/api/tech-history/{vid}")
    assert r_one.status_code == 200
    assert r_one.json()["vehicle"]["vehicle_id"] == vid


def test_cli_rollover_and_isolated_schema_seed():
    eng, schema = make_isolated_schema_engine()
    try:
        Base.metadata.create_all(bind=eng)
        from sqlalchemy.orm import sessionmaker

        from app.cli.seed import seed_database
        from app.services.duty import ensure_duty_day_initialized

        factory = sessionmaker(bind=eng, autoflush=False, autocommit=False)
        with factory() as db:
            seed_database(db)
            d = ensure_duty_day_initialized(db)
            assert isinstance(d, dt.date)
            assert db.scalars(select(Vehicle).where(Vehicle.is_active.is_(True))).all()
    finally:
        drop_isolated_schema(eng, schema)
