"""Интеграционные тесты CLI-переноса: import_from_v1 и import_sqlite."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

import app.cli.import_sqlite as import_sqlite_mod
from app.cli.import_from_v1 import TABLES, transfer
from app.core.database import Base
from app.models import (
    DailyReport,
    DailyReportRevision,
    DailyReportVehicle,
    Redeployment,
    Unit,
    User,
    Vehicle,
)
from app.models.org import LegacyMap
from tests.conftest import drop_isolated_schema, make_isolated_schema_engine


def test_import_from_v1_repeat_legacy_map_and_admin_without_unit():
    """Повторный импорт v1 идемпотентен, сохраняет LegacyMap и ADMIN без подразделения."""
    day = dt.date(2026, 11, 12)
    stamp = dt.datetime(2026, 11, 12, 8)
    rows = {name: [] for name in TABLES}
    rows["departments"] = [{"id": 1, "title": "Первый отряд"}]
    rows["sections"] = [{"id": i, "department_id": 1, "title": f"ПСЧ-{i}"} for i in (1, 2)]
    rows["users"] = [
        {
            "id": 1,
            "email": "TEST@example.test",
            "admin": True,
            "section_id": None,
            "department_id": 1,
            "password_hash": "условный хеш",
        }
    ]
    vehicle = {
        "id": 1,
        "title": "Автоцистерна",
        "model": "Тест",
        "number": "123",
        "short_title": "АЦ",
        "kind": "SPECIAL",
        "departure_order": 1,
        "section_id": 1,
        "status": "ON",
        "current_personnel": 1,
        "gdzs": 0,
        "supervisor": "",
    }
    rows["machineries"] = [vehicle]
    rows["relocations"] = [
        {
            "id": 1,
            "machinery_id": 1,
            "date_from": day,
            "date_to": None,
            "from_section_id": 1,
            "to_section_id": 2,
            "created_at": stamp,
            "created_by_id": None,
            "closed_by_id": None,
            "received_status": "RESERVE",
        }
    ]
    for ident in (1, 2):
        rows["reports"].append(
            {
                "id": ident,
                "section_id": 1,
                "date": day,
                "total_personnel": 10,
                "personnel": 8,
                "current_personnel": ident,
                "leadership": "Начальник смены",
                "operational_machinery": False,
                "created_at": stamp,
                "data": [
                    {
                        **vehicle,
                        "status": "включено",
                        "relocation": {
                            "partner_id": 2,
                            "direction": "out",
                            "date_from": day.isoformat(),
                        },
                    }
                ],
            }
        )

    eng, schema = make_isolated_schema_engine()
    try:
        Base.metadata.create_all(eng)
        with Session(eng) as db:
            transfer(rows, db, day, ZoneInfo("UTC"), {1})
            db.commit()
            # Повторный запуск должен быть полностью идемпотентным
            transfer(rows, db, day, ZoneInfo("UTC"), {1})
            db.commit()

            assert db.scalar(select(func.count()).select_from(DailyReportRevision)) == 2
            assert db.scalar(select(func.count()).select_from(LegacyMap)) >= 7
            admin_u = db.scalar(select(User).where(User.username == "test@example.test"))
            assert admin_u is not None and admin_u.role == "ADMIN" and admin_u.unit_id is None

            rep = db.scalar(select(DailyReport))
            assert rep is not None
            assert rep.staff_present_regular == 2
            assert rep.submitted_at is not None and rep.submitted_at.hour == 11
            assert rep.vehicles[0].redeployment_peer_code == "2"

            veh = db.scalar(select(Vehicle))
            assert veh is not None and veh.status == "Резерв"
    finally:
        drop_isolated_schema(eng, schema)


def test_import_from_v1_closed_relocation_and_aerial_mapping():
    """Закрытая передислокация по closed_by_id и разбор высоты АЛ-30 с assigned_dispatch_order."""
    day = dt.date(2026, 11, 13)
    stamp = dt.datetime(2026, 11, 13, 8)
    rows = {name: [] for name in TABLES}
    rows["departments"] = [{"id": 1, "title": "Отряд-1"}]
    rows["sections"] = [
        {"id": 1, "department_id": 1, "title": "ПСЧ-1"},
        {"id": 2, "department_id": 1, "title": "ПСЧ-2"},
    ]
    rows["users"] = [
        {
            "id": 1,
            "email": "admin@v1.test",
            "admin": True,
            "section_id": None,
            "department_id": 1,
            "password_hash": "hash",
        }
    ]
    ladder = {
        "id": 10,
        "title": "Автолестница 30 м",
        "model": "КАМАЗ",
        "number": "А030АА",
        "short_title": "АЛ",
        "kind": "SPECIAL",
        "departure_order": 1,
        "section_id": 1,
        "status": "ON",
        "current_personnel": 2,
        "gdzs": 0,
        "supervisor": "Петров",
    }
    rows["machineries"] = [ladder]
    rows["relocations"] = [
        {
            "id": 5,
            "machinery_id": 10,
            "date_from": day,
            "date_to": None,
            "from_section_id": 1,
            "to_section_id": 2,
            "created_at": stamp,
            "created_by_id": 1,
            "closed_by_id": 1,
            "received_status": "RESERVE",
        }
    ]
    rows["reports"] = [
        {
            "id": 1,
            "section_id": 2,
            "date": day,
            "total_personnel": 10,
            "personnel": 10,
            "current_personnel": 5,
            "leadership": "НК Сидоров",
            "operational_machinery": None,
            "created_at": stamp,
            "data": [
                {
                    **ladder,
                    "departure_order": 2,
                    "status": "включено",
                    "relocation": {
                        "partner_id": None,
                        "partner": "ПСЧ-1",
                        "direction": "in",
                        "date_from": day.isoformat(),
                    },
                }
            ],
        }
    ]

    eng, schema = make_isolated_schema_engine()
    try:
        Base.metadata.create_all(eng)
        with Session(eng) as db:
            transfer(rows, db, day, ZoneInfo("UTC"), {1})
            db.commit()
            red_imp = db.scalar(select(Redeployment))
            assert red_imp is not None and red_imp.status == "CLOSED"
            veh_imp = db.scalar(select(Vehicle))
            assert veh_imp is not None and veh_imp.short_label == "АЛ-30"
            drv_imp = db.scalar(select(DailyReportVehicle))
            assert drv_imp is not None
            assert drv_imp.short_label == "АЛ-30"
            assert drv_imp.is_aerial is True
            assert drv_imp.dispatch_order == 1
            assert drv_imp.assigned_dispatch_order == 2
            assert drv_imp.redeployment_peer_code == "1"
    finally:
        drop_isolated_schema(eng, schema)


def test_import_sqlite_dry_run_and_transfer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """CLI import_sqlite: --dry-run не записывает в PostgreSQL, обычный режим переносит данные."""
    src_path = tmp_path / "source.db"
    sqlite_eng = create_engine(f"sqlite:///{src_path}")
    Base.metadata.create_all(sqlite_eng)
    with Session(sqlite_eng) as sdb:
        pso = Unit(
            unit_type="PSO",
            code="ТестПСО",
            name="ПСО Тест",
            short_name="ПСО Тест",
            sort_order=1,
            is_active=True,
            participates_in_report=False,
        )
        sdb.add(pso)
        sdb.flush()
        psch = Unit(
            unit_type="PSCH",
            parent_id=pso.id,
            code="99",
            name="99 ПСЧ",
            short_name="99 ПСЧ",
            pps_name="99 пожарно-спасательная часть",
            sort_order=1,
            is_active=True,
            participates_in_report=True,
        )
        sdb.add(psch)
        sdb.commit()
    sqlite_eng.dispose()

    eng, schema = make_isolated_schema_engine()
    try:
        Base.metadata.create_all(eng)
        monkeypatch.setattr(import_sqlite_mod, "engine", eng)

        import_sqlite_mod.transfer(src_path, dry_run=True)
        with Session(eng) as db:
            assert db.scalar(select(func.count()).select_from(Unit)) == 0

        import_sqlite_mod.transfer(src_path, dry_run=False)
        with Session(eng) as db:
            assert db.scalar(select(func.count()).select_from(Unit)) == 2
            psch99 = db.scalar(select(Unit).where(Unit.code == "99"))
            assert psch99 is not None and psch99.short_name == "99 ПСЧ"
    finally:
        drop_isolated_schema(eng, schema)
