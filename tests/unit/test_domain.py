"""Модульные тесты чистого доменного ядра app/domain/ (без обращений к БД)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.domain.duty import (
    MSK,
    get_duty_date_for_dt,
    guard_number_for_date,
    repair_days,
)
from app.domain.enums import (
    RedeploymentDirection,
    VehicleCategory,
    VehicleStatus,
)
from app.domain.equipment import compute_equipment_totals, compute_table3
from app.domain.exceptions import ValidationError
from app.domain.fps import (
    external_grouping_key,
    fps_minutes,
    parse_fps_times,
    parse_mileage,
)
from app.domain.personnel import compute_balances, parse_nk
from app.domain.repairs import analyze_vehicle_episodes
from app.domain.vehicles import is_ac_family, is_high_ladder
from app.schemas.report import FleetVehicleRow


def _make_row(**kw) -> FleetVehicleRow:
    defaults = dict(
        vehicle_id=1,
        home_unit_id=10,
        effective_unit_id=10,
        redeployment_id=None,
        redeployment_direction=RedeploymentDirection.NONE.value,
        redeployment_peer_code="",
        redeployment_start_date=None,
        redeployment_end_date=None,
        vehicle_type_id=1,
        full_type_label="АЦ 3,5-40",
        short_label="АЦ",
        category=VehicleCategory.MAIN.value,
        show_in_excel_summary=True,
        has_dispatch_order=True,
        type_sort_order=10,
        dispatch_order=1,
        assigned_dispatch_order=None,
        model="МАЗ",
        plate_number="А001АА78",
        status=VehicleStatus.INCLUDED.value,
        crew_leader="ИВАНОВ И.И.",
        crew_count=5,
        gdzs_count=4,
        vp_source_vehicle_id=None,
        vp_source_short_label="",
        comment_reason=None,
        comment_date=None,
        sizod_air_count=5,
        sizod_air_reserve_count=2,
        sizod_oxygen_count=0,
        sizod_oxygen_reserve_count=0,
        gasi_count=1,
        motopump_count=0,
        suit_l1_count=2,
        suit_task_count=0,
        suit_tok_count=1,
        suit_hydro_count=0,
        foam_liters=200,
        family_code="АЦ",
        kind="SPECIAL",
        is_aerial=False,
    )
    defaults.update(kw)
    return FleetVehicleRow(**defaults)


def _make_report(**kw):
    defaults = dict(
        use_extended_fields=True,
        staff_authorized=20,
        staff_listed=18,
        staff_present_regular=12,
        attached_nk=0,
        attached_disp=0,
        attached_ko=0,
        attached_master_gdzs=99,  # устаревшее поле не должно влиять на баланс
        attached_drivers=0,
        attached_firefighters=0,
        nk_status="1",
        dispatchers_count=1,
        ko_count=2,
        drivers_count=3,
        firefighters_count=5,
        use_combat_roles=False,
        combat_ko_count=0,
        combat_drivers_count=0,
        combat_firefighters_count=0,
        absent_vacation=2,
        absent_sick=2,
        absent_trip=1,
        absent_other=1,
        foam_stock_liters=500,
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def test_duty_date_boundary_and_guard_rotation():
    assert get_duty_date_for_dt(dt.datetime(2026, 12, 18, 8, 59, tzinfo=MSK)) == dt.date(
        2026, 12, 17
    )
    assert get_duty_date_for_dt(dt.datetime(2026, 12, 18, 9, 0, tzinfo=MSK)) == dt.date(
        2026, 12, 18
    )
    assert guard_number_for_date(dt.date(2026, 12, 14)) == 1
    assert guard_number_for_date(dt.date(2026, 12, 15)) == 2
    assert guard_number_for_date(dt.date(2026, 12, 16)) == 3
    assert guard_number_for_date(dt.date(2026, 12, 17)) == 4
    assert guard_number_for_date(dt.date(2026, 12, 18)) == 1


def test_repair_days_midnight_boundary():
    # Поломка в 02:00 МСК 19.12 относится к дежурным суткам 18.12 (comment_date == duty_date + 1)
    now_night = dt.datetime(2026, 12, 19, 2, 0, tzinfo=MSK)
    assert repair_days(dt.date(2026, 12, 19), dt.date(2026, 12, 18), now=now_night) == 1
    # Но днём 18.12 дата 19.12 — это будущее и невалидна
    now_day = dt.datetime(2026, 12, 18, 14, 0, tzinfo=MSK)
    assert repair_days(dt.date(2026, 12, 19), dt.date(2026, 12, 18), now=now_day) is None


def test_parse_nk_bounds_and_text():
    assert parse_nk("1") == (1, "")
    assert parse_nk("5") == (5, "")
    assert parse_nk("99") == (0, "99")
    assert parse_nk("КОМ") == (0, "КОМ")


def test_sizod_calc_and_reserve_only_from_combat_vehicles():
    combat_ac = _make_row(
        vehicle_id=1,
        status=VehicleStatus.INCLUDED.value,
        sizod_air_count=5,
        sizod_air_reserve_count=2,
        sizod_oxygen_count=1,
        sizod_oxygen_reserve_count=1,
        gasi_count=1,
        foam_liters=200,
    )
    reserve_ac = _make_row(
        vehicle_id=2,
        status=VehicleStatus.RESERVE.value,
        crew_count=0,
        gdzs_count=0,
        crew_leader="-",
        sizod_air_count=9,  # резервная машина НЕ участвует в расчёте СИЗОД
        sizod_air_reserve_count=9,
        sizod_oxygen_count=4,
        sizod_oxygen_reserve_count=4,
        gasi_count=2,  # ГАСИ резервной машины по-прежнему идёт в резерв
        foam_liters=300,
    )
    rep = _make_report()
    eq = compute_equipment_totals(rep, [combat_ac, reserve_ac])
    assert eq.sizod_air_calc == 5
    assert eq.sizod_air_res == 2
    assert eq.sizod_ox_calc == 1
    assert eq.sizod_ox_res == 1
    assert eq.gasi_calc == 1
    assert eq.gasi_res == 2
    assert eq.foam_calc == 200
    assert eq.foam_res == 300

    t3 = compute_table3(rep, [combat_ac, reserve_ac])
    assert t3.sizod_calc_str == "5/1"
    assert t3.sizod_res_str == "2/1"
    assert t3.gasi_calc_str == "1"
    assert t3.gasi_res_str == "2"


def test_balances_sizod_warnings_and_auxiliary_crew_check():
    ac = _make_row(
        vehicle_id=1,
        crew_count=10,
        gdzs_count=5,
        sizod_air_count=3,
        sizod_air_reserve_count=0,
        sizod_oxygen_count=0,
        sizod_oxygen_reserve_count=0,
    )
    aux_om = _make_row(
        vehicle_id=2,
        short_label="ОМ",
        category=VehicleCategory.AUXILIARY.value,
        crew_count=2,
        gdzs_count=0,
        crew_leader="ПЕТРОВ П.П.",
    )
    rep = _make_report(staff_present_regular=12, dispatchers_count=1)
    bal = compute_balances(rep, [ac, aux_om])
    # В боевом расчёте только пожарная АЦ (10 чел.), но всего на машинах 12 > max_combat (11)
    assert bal.combat_crew_total == 10
    assert any("На машинах (12 чел.) больше" in w for w in bal.warnings)
    assert any(
        "аппаратов СИЗОД в расчёте (3) меньше численности ГДЗС (5)" in w for w in bal.warnings
    )
    assert any("не указан резервный СИЗОД" in w for w in bal.warnings)


def test_repair_episodes_midnight_and_no_false_carryover():
    d1, d2, d3 = dt.date(2026, 12, 16), dt.date(2026, 12, 17), dt.date(2026, 12, 18)
    res = analyze_vehicle_episodes(
        date_list=[d1, d2, d3],
        day_records={
            d1: {"canon": "combat", "status": "Включено", "reason": "", "since_iso": ""},
            d2: {"canon": "repair", "status": "Ремонт", "reason": "КПП", "since_iso": "2026-12-18"},
            d3: {"canon": "repair", "status": "Ремонт", "reason": "КПП", "since_iso": "2026-12-18"},
        },
        earlier_records={
            dt.date(2026, 12, 15): {
                "canon": "repair",
                "status": "Ремонт",
                "reason": "Старый",
                "since_iso": "2026-12-15",
            }
        },
        next_day_rec=None,
        cur_date=d3,
    )
    assert res["repair_count"] == 1
    assert res["episodes"][0]["is_carry_over"] is False
    assert res["episodes"][0]["full_days"] == 2
    assert res["episodes"][0]["is_ongoing"] is True


def test_fps_mileage_times_and_grouping():
    assert parse_mileage("12,5", required=True) == Decimal("12.5")
    assert parse_mileage("", required=False) is None
    for bad in ("nan", "NaN", "inf", "-inf", "-1", "100001", "abc"):
        with pytest.raises(ValidationError):
            parse_mileage(bad, required=True)

    duty = dt.date(2026, 12, 18)
    s, e = parse_fps_times(duty, "23:30", "01:00")
    assert s == dt.datetime(2026, 12, 18, 23, 30)
    assert e == dt.datetime(2026, 12, 19, 1, 0)
    assert fps_minutes(duty, s, e, dt.datetime(2026, 12, 19, 8, 0, tzinfo=MSK)) == 90

    assert external_grouping_key(None, "ПСЧ-99 ФПС") == external_grouping_key(None, "псч-99 фпс ")
    assert is_ac_family("АЦ", "АЦ") is True
    assert is_high_ladder("АЛ-50") is True
    assert is_high_ladder("АЛ-30") is False


def test_sizod_excluded_for_vp_vehicle_while_equipment_kept():
    combat_ac = _make_row(
        vehicle_id=1,
        status=VehicleStatus.INCLUDED.value,
        sizod_air_count=5,
        sizod_air_reserve_count=2,
        gasi_count=1,
        foam_liters=200,
    )
    vp_al = _make_row(
        vehicle_id=2,
        short_label="АЛ-30",
        family_code="АЛ",
        category=VehicleCategory.SPECIAL.value,
        status=VehicleStatus.VP.value,
        crew_count=0,
        gdzs_count=0,
        crew_leader="-",
        vp_source_vehicle_id=1,
        sizod_air_count=4,
        sizod_air_reserve_count=2,
        gasi_count=1,
        foam_liters=100,
    )
    eq = compute_equipment_totals(_make_report(), [combat_ac, vp_al])
    assert eq.sizod_air_calc == 5
    assert eq.sizod_air_res == 2
    assert eq.gasi_calc == 2
    assert eq.foam_calc == 300


def test_combat_roles_sum_warning():
    ac = _make_row(vehicle_id=1, crew_count=5, gdzs_count=4)
    rep = _make_report(
        use_combat_roles=True,
        ko_count=2,
        drivers_count=3,
        firefighters_count=5,
        combat_ko_count=2,
        combat_drivers_count=2,
        combat_firefighters_count=3,  # сумма 7 > 5 в БР
    )
    bal = compute_balances(rep, [ac])
    assert any("По должностям в боевом расчёте (7 чел.) больше" in w for w in bal.warnings)


def test_word_table1_ac_family_reserve_and_other_main_slot():
    from docx import Document

    from app.exports.word.styles import PschRenderData
    from app.exports.word.table1_vehicles import (
        collect_columns_for_section,
        render_table1_vehicles,
    )

    ac_res = _make_row(
        vehicle_id=1,
        short_label="АЦ-3,0",
        family_code="АЦ",
        category=VehicleCategory.MAIN.value,
        status=VehicleStatus.RESERVE.value,
        dispatch_order=2,
        crew_count=0,
        gdzs_count=0,
        crew_leader="-",
    )
    pns_main = _make_row(
        vehicle_id=2,
        short_label="ПНС",
        family_code="ПНС",
        category=VehicleCategory.MAIN.value,
        status=VehicleStatus.INCLUDED.value,
        has_dispatch_order=False,
        dispatch_order=None,
        crew_count=2,
        gdzs_count=0,
    )
    unit = SimpleNamespace(id=10, code="21", short_name="ПСЧ-21")
    rep = SimpleNamespace(is_submitted=True, unit_code="21")
    pd = PschRenderData(
        unit=unit,  # type: ignore[arg-type]
        report=rep,  # type: ignore[arg-type]
        working=[ac_res, pns_main],
        outgoing=[],
        table3=None,
    )
    cols = collect_columns_for_section({}, [pd])
    assert ("ПНС", None) in cols["main_slots"]
    assert "ПНС" not in cols["special_slots"]
    assert "АЦ" in cols["reserve_codes"]

    doc = Document()
    render_table1_vehicles(doc, [pd], cols, base_pt=8.0, hdr_pt=7.5)
    tbl = doc.tables[0]
    row_texts = [c.text for c in tbl.rows[5].cells]
    res_ac_idx = 1 + len(cols["main_slots"]) + len(cols["special_slots"]) + len(cols["aux_slots"])
    assert row_texts[res_ac_idx] == "1"


def test_word_pso_header_uses_head_psch_and_psch_signature_prefix():
    from docx import Document

    from app.exports.word.pso_page import render_pso_or_psch_page
    from app.exports.word.styles import PschRenderData

    pso = SimpleNamespace(
        id=1,
        code="VYB",
        short_name="ПСО Выборгского района",
        approver_title="Начальник ПСО",
        approver_fio="ПЕТРОВ П.П.",
        head_psch_id=20,
    )
    u1 = SimpleNamespace(
        id=10,
        code="60",
        short_name="ПСЧ-60",
        approver_title="Начальник ПСЧ-60",
        approver_fio="СИДОРОВ С.С.",
        chief_title="НЧ ПСЧ-60",
        chief_fio="СИДОРОВ С.С.",
    )
    u2 = SimpleNamespace(
        id=20,
        code="21",
        short_name="ПСЧ-21",
        approver_title="Начальник ПСЧ-21",
        approver_fio="КУЗНЕЦОВ К.К.",
        chief_title="НЧ ПСЧ-21",
        chief_fio="КУЗНЕЦОВ К.К.",
    )
    base_rep = dict(
        is_submitted=True,
        use_extended_fields=True,
        use_combat_roles=False,
        guard_number=1,
        approver_title="Начальник ПСЧ",
        approver_fio="КУЗНЕЦОВ К.К.",
        responsible_officer="ОТВЕТСТВЕННЫЙ",
        guard_chief_fio="ИВАНОВ И.И.",
        dispatcher_fio="СМИРНОВА А.А.",
        chief_title="НЧ ПСЧ-21",
        chief_fio="КУЗНЕЦОВ К.К.",
        staff_authorized=20,
        staff_listed=18,
        staff_present_regular=12,
        attached_total=0,
        attached_nk=0,
        attached_disp=0,
        attached_ko=0,
        attached_drivers=0,
        attached_firefighters=0,
        nk_status="1",
        dispatchers_count=1,
        ko_count=2,
        drivers_count=3,
        firefighters_count=5,
        combat_ko_count=0,
        combat_drivers_count=0,
        combat_firefighters_count=0,
        absent_vacation=0,
        absent_sick=0,
        absent_trip=0,
        absent_other=0,
        foam_stock_liters=0,
    )
    r1 = SimpleNamespace(
        **base_rep,
        unit_code="60",
        unit_short_name="ПСЧ-60",
        report_number=111,
        report_time_label="08:00",
    )
    r2 = SimpleNamespace(
        **base_rep,
        unit_code="21",
        unit_short_name="ПСЧ-21",
        report_number=222,
        report_time_label="09:00",
    )
    ac = _make_row(vehicle_id=1)
    pd1 = PschRenderData(
        unit=u1,
        report=r1,
        working=[ac],
        outgoing=[],
        table3=compute_table3(r1, [ac]),  # type: ignore[arg-type]
    )
    pd2 = PschRenderData(
        unit=u2,
        report=r2,
        working=[ac],
        outgoing=[],
        table3=compute_table3(r2, [ac]),  # type: ignore[arg-type]
    )

    doc_pso = Document()
    render_pso_or_psch_page(
        doc_pso,
        {},
        pso,
        [pd1, pd2],
        None,
        dt.date(2026, 12, 19),
        is_single_psch=False,  # type: ignore[arg-type]
    )
    pso_text = "\n".join(p.text for p in doc_pso.paragraphs)
    assert "на 09:00 часов" in pso_text
    assert "№ 222" in pso_text
    assert "огнетушащих веществ:" in pso_text

    doc_psch = Document()
    render_pso_or_psch_page(
        doc_psch,
        {},
        pso,
        [pd2],
        None,
        dt.date(2026, 12, 19),
        is_single_psch=True,  # type: ignore[arg-type]
    )
    psch_text = "\n".join(p.text for p in doc_psch.paragraphs)
    assert "НК ПСЧ-21 ИВАНОВ И.И." in psch_text
