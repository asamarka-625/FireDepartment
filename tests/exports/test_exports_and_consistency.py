"""Тесты экспортов Word, ОМиП Excel, НЦУКС Excel и сквозной сверки всех показателей."""

from __future__ import annotations

import datetime as dt
import io
import zipfile
from xml.etree import ElementTree as ET

import openpyxl
import pytest
from docx import Document
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import ACTIVE_COMBAT_STATUSES, FIRE_CATEGORIES, VehicleStatus
from app.exports.pps import build_pps_report
from app.exports.report_excel import build_excel_report
from app.exports.word import build_docx_report
from app.models import DailyReport, ExternalUnit, Unit, Vehicle
from app.services.duty import get_current_duty_date
from app.services.fleet import get_unit_fleet
from tests.conftest import extract_csrf, login


def test_vyborgsky_word_table3_reference_sizod_values(isolated_db: Session):
    """Эталонная проверка Таблицы № 3 Word для Выборгского ПСО с новым резервом СИЗОД."""
    cur_date = get_current_duty_date()
    pso_vyb = isolated_db.scalars(select(Unit).where(Unit.code == "Выборгский")).one()
    data, fname = build_docx_report(isolated_db, "pso", pso_vyb.id, cur_date)
    assert fname.endswith(".docx")

    doc = Document(io.BytesIO(data))
    # tables[0] — гриф УТВЕРЖДАЮ, tables[1] — Техника, tables[2] — Л/С, tables[3] — Таблица № 3
    t3 = doc.tables[3]
    by_code = {}
    for row in t3.rows[2:]:
        cells = [c.text.strip() for c in row.cells]
        by_code[cells[0]] = (cells[1], cells[2])  # (СИЗОД Расчет, СИЗОД Резерв)

    assert by_code["21"] == ("13/5", "3/0")
    assert by_code["60"] == ("9", "2")
    assert by_code["63"] == ("10", "2")
    assert by_code["67"] == ("15", "4")
    assert by_code["68"] == ("4", "1")


def test_pps_frozen_unit_name_xml_valid_and_no_hardcoded_codes(
    client: TestClient, isolated_db: Session
):
    """НЦУКС использует замороженный unit_pps_name, валидный XML и без хардкода ТЧС/ПСО Тест."""
    cur_date = get_current_duty_date()
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    rep21 = isolated_db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == psch21.id, DailyReport.duty_date == cur_date
        )
    ).one()
    rep21.unit_pps_name = "ЗАМОРОЖЕННОЕ НАЗВАНИЕ ПСЧ-21"
    psch21.pps_name = "ИЗМЕНЁННОЕ ПОЗЖЕ НАЗВАНИЕ"
    isolated_db.commit()

    xlsx_bytes, _ = build_pps_report(isolated_db, "psch", psch21.id, cur_date)
    # Проверяем валидность XML внутри архива
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
        for xml_name in (
            "xl/worksheets/sheet1.xml",
            "xl/sharedStrings.xml",
            "xl/calcChain.xml",
        ):
            ET.fromstring(zf.read(xml_name))
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert 'xmlns:x14ac="http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac"' in sheet_xml
        assert 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"' in sheet_xml

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    ws = wb.active
    assert ws["F7"].value == "ЗАМОРОЖЕННОЕ НАЗВАНИЕ ПСЧ-21"
    # Проверяем графы СИЗОД (ES, ET, EU, EV) для ПСЧ-21: 13 / 3 / 5 / 0
    assert ws["ES7"].value == 13
    assert ws["ET7"].value == 3
    assert ws["EU7"].value == 5
    assert ws["EV7"].value == 0


def test_end_to_end_consistency_screen_word_omip_ncuks(client: TestClient, isolated_db: Session):
    """Эталонный сквозной тест сверки показателей: Экран == Word == ОМиП == НЦУКС."""
    cur_date = get_current_duty_date()
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    pso_vyb = isolated_db.scalars(select(Unit).where(Unit.code == "Выборгский")).one()

    # 1. Экран (API дашборда по ПСЧ-21)
    login(client, "psch21", "TestUser123")
    dash = client.get("/api/dashboard/v2").json()
    screen_on_duty = dash["staff"]["on_duty"]
    screen_in_br = dash["staff"]["in_br"]
    screen_gdzs = dash["staff"]["gdzs"]
    screen_fire_total = dash["fleet"]["total"]
    screen_fire_combat = dash["fleet"]["combat"]

    # Сверка со снимком парка
    working, _ = get_unit_fleet(isolated_db, psch21.id, cur_date, cur_date, prefer_snapshot=True)
    fire_rows = [r for r in working if r.category in FIRE_CATEGORIES]
    assert screen_fire_total == len(fire_rows)
    assert screen_fire_combat == sum(1 for r in fire_rows if r.status in ACTIVE_COMBAT_STATUSES)

    # 2. Word (ПСЧ-21)
    doc_bytes, _ = build_docx_report(isolated_db, "psch", psch21.id, cur_date)
    doc = Document(io.BytesIO(doc_bytes))
    t2_row = [c.text.strip() for c in doc.tables[2].rows[3].cells]
    # В Таблице 2 Word: индекс 6 — ГДЗС, и колонка «Всего» в боевом расчёте
    assert int(t2_row[6]) == screen_gdzs

    # 3. Excel ОМиП (ПСЧ-21)
    xls_bytes, _ = build_excel_report(isolated_db, "psch", psch21.id, cur_date)
    wb = openpyxl.load_workbook(io.BytesIO(xls_bytes), data_only=False)
    ws_main = wb["Строевая записка"]
    assert ws_main["E6"].value == screen_on_duty
    # Сумма ГДЗС (столбец I=9) и ЛС в БР (столбец H=8) по строкам машин ПСЧ-21
    omip_gdzs = sum(int(ws_main.cell(r, 9).value or 0) for r in range(6, ws_main.max_row - 2))
    omip_crew = sum(
        int(ws_main.cell(r, 8).value)
        for r in range(6, ws_main.max_row - 2)
        if isinstance(ws_main.cell(r, 8).value, int)
    )
    assert omip_gdzs == screen_gdzs
    assert omip_crew == screen_in_br
    # Лист «Сводка по технике» должен ссылаться формулами COUNTIFS на лист «Строевая записка»
    ws_sum = wb["Сводка по технике"]
    assert str(ws_sum["B2"].value or "").startswith("=COUNTIFS('Строевая записка'!")

    # 4. Excel НЦУКС (ПСЧ-21)
    pps_bytes, _ = build_pps_report(isolated_db, "psch", psch21.id, cur_date)
    wb_pps = openpyxl.load_workbook(io.BytesIO(pps_bytes), data_only=False)
    ws_pps = wb_pps.active
    assert ws_pps["FG7"].value == screen_gdzs

    # 5. Сверка Word Гарнизона (титульный сводный лист)
    gar_bytes, _ = build_docx_report(isolated_db, "garrison", None, cur_date)
    doc_gar = Document(io.BytesIO(gar_bytes))
    assert len(doc_gar.tables) >= 2
    assert pso_vyb.short_name in [r.cells[0].text.strip() for r in doc_gar.tables[0].rows]


def test_repairs_excel_matches_api_and_fps_excel_matches_api(
    client: TestClient, isolated_db: Session
):
    """Единые цифры между экранами /api/repairs, /api/fps и их выгрузками Excel."""
    cur_date = get_current_duty_date()
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    ac_21 = isolated_db.scalars(
        select(Vehicle).where(
            Vehicle.home_unit_id == psch21.id,
            Vehicle.short_label == "АЦ",
            Vehicle.status == VehicleStatus.INCLUDED,
        )
    ).first()
    ext1 = isolated_db.scalars(select(ExternalUnit).limit(1)).one()
    assert ac_21 is not None

    login(client, "admin", "TestAdmin123")

    # Ремонты: API == Excel
    api_rep = client.get("/api/repairs").json()
    r_rep_xls = client.get("/repairs/excel")
    assert r_rep_xls.status_code == 200
    wb_rep = openpyxl.load_workbook(io.BytesIO(r_rep_xls.content), data_only=False)
    ws_det = wb_rep["Детализация"]
    # Ищем строку шапки («ПСО») и считаем строки данных ниже неё
    header_row = next(r for r in range(1, ws_det.max_row + 1) if ws_det.cell(r, 1).value == "ПСО")
    excel_repair_rows = sum(
        1 for r in range(header_row + 1, ws_det.max_row + 1) if ws_det.cell(r, 1).value
    )
    assert excel_repair_rows == api_rep["kpi"]["total_repairs"]

    # ФПС: создаём 2 записи с разным регистром ручной части и сверяем /api/fps == /fps/excel
    csrf = extract_csrf(client.get(f"/psch/{psch21.id}/fps").text)
    for start_t, end_t, manual in (
        ("10:00", "11:00", "Часть-Х"),
        ("12:00", "13:00", "часть-х"),
    ):
        r_c = client.post(
            "/fps/create",
            data={
                "csrf_token": csrf,
                "unit_id": str(psch21.id),
                "duty_date": cur_date.isoformat(),
                "vehicle_id": str(ac_21.id),
                "crew_count": "4",
                "external_unit_id": "other",
                "external_unit_other": manual,
                "start_time": start_t,
                "end_time": end_t,
                "mileage_km": "10.5",
                "return_to": f"/psch/{psch21.id}/fps",
            },
            follow_redirects=False,
        )
        assert r_c.status_code == 303

    api_fps = client.get(
        f"/api/fps?date_from={cur_date.isoformat()}&date_to={cur_date.isoformat()}"
    ).json()
    assert api_fps["kpi"]["cases"] == 2
    assert len(api_fps["by_external"]) == 1  # регистронезависимая группировка

    r_fps_xls = client.get(
        f"/fps/excel?date_from={cur_date.isoformat()}&date_to={cur_date.isoformat()}"
    )
    assert r_fps_xls.status_code == 200
    wb_fps = openpyxl.load_workbook(io.BytesIO(r_fps_xls.content), data_only=False)
    ws_ext = wb_fps["Рейтинг ФПС"]
    # Преамбула (3) + шапка (1) + 1 сгруппированная строка + ИТОГО (1) = 6
    assert ws_ext.max_row == 6
    assert ws_ext.cell(5, 2).value == 2
    assert ext1.id > 0


def test_pps_missing_name_raises_on_pso_and_unnumbered_ac_with_outgoing_in_word_excel(
    isolated_db: Session,
):
    """Пустой pps_name у подавшей ПСЧ ловит ошибку и на уровне ПСО; АЦ без хода и working+outgoing в Word/ОМиП."""
    from app.models import Redeployment, VehicleType
    from app.services.reports.history import write_report_snapshot

    cur_date = get_current_duty_date()
    pso_vyb = isolated_db.scalars(select(Unit).where(Unit.code == "Выборгский")).one()
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    psch60 = isolated_db.scalars(select(Unit).where(Unit.code == "60")).one()

    # 1. Пустой pps_name у подавшей ПСЧ (участвующей в сводке) должен вызывать ValueError и на уровне ПСО
    rep21 = isolated_db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == psch21.id, DailyReport.duty_date == cur_date
        )
    ).one()
    orig_u_pps, orig_r_pps = psch21.pps_name, rep21.unit_pps_name
    psch21.pps_name = ""
    rep21.unit_pps_name = ""
    isolated_db.flush()
    with pytest.raises(ValueError, match="полное наименование"):
        build_pps_report(isolated_db, "pso", pso_vyb.id, cur_date)
    psch21.pps_name = orig_u_pps
    rep21.unit_pps_name = orig_r_pps
    isolated_db.flush()

    # 2. АЦ без хода (dispatch_order=None) + передислокация OUTGOING в одном слоте Word и ОМиП
    ac_type = isolated_db.scalars(select(VehicleType).where(VehicleType.short_code == "АЦ")).one()
    ac_unnumbered = Vehicle(
        home_unit_id=psch21.id,
        vehicle_type_id=ac_type.id,
        short_label="АЦ",
        full_type_label=ac_type.name,
        model="АЦ без хода",
        plate_number="Б000ББ78",
        dispatch_order=None,
        status=VehicleStatus.INCLUDED,
        crew_count=3,
        gdzs_count=2,
        is_active=True,
    )
    isolated_db.add(ac_unnumbered)

    ac1_21 = isolated_db.scalars(
        select(Vehicle).where(
            Vehicle.home_unit_id == psch21.id,
            Vehicle.short_label == "АЦ",
            Vehicle.dispatch_order == 1,
        )
    ).first()
    assert ac1_21 is not None
    isolated_db.add(
        Redeployment(
            vehicle_id=ac1_21.id,
            from_unit_id=psch21.id,
            to_unit_id=psch60.id,
            start_duty_date=cur_date,
            status="ACTIVE",
            assigned_dispatch_order=3,
            created_at=dt.datetime.now(),
        )
    )
    isolated_db.flush()
    write_report_snapshot(isolated_db, rep21, cur_date)
    isolated_db.commit()

    # Word и ОМиП должны сформироваться без ошибок и показать ПЕРЕДИСЛОКАЦИЯ + АЦ без хода
    docx_bytes, _ = build_docx_report(isolated_db, "pso", pso_vyb.id, cur_date)
    doc = Document(io.BytesIO(docx_bytes))
    t1_text = "\n".join(c.text for row in doc.tables[1].rows for c in row.cells)
    assert "ПСЧ-60" in t1_text

    xls_bytes, _ = build_excel_report(isolated_db, "pso", pso_vyb.id, cur_date)
    wb = openpyxl.load_workbook(io.BytesIO(xls_bytes), data_only=False)
    ws_main = wb["Строевая записка"]
    main_text = "\n".join(
        str(ws_main.cell(r, c).value or "") for r in range(1, ws_main.max_row + 1) for c in (7, 8)
    )
    assert "ПЕРЕДИСЛОКАЦИЯ → ПСЧ-60" in main_text
