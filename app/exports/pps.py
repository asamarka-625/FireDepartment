"""Выгрузка формы НЦУКС (Excel) с сохранением шапки, стилей и параметров печати шаблона."""

from __future__ import annotations

import copy
import datetime as dt
import io
import re
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl.utils import column_index_from_string, get_column_letter
from sqlalchemy.orm import Session

from app.domain.duty import get_now_msk
from app.domain.enums import ACTIVE_COMBAT_STATUSES, RESERVE_STATUSES, VehicleStatus
from app.domain.equipment import compute_equipment_totals
from app.domain.personnel import parse_nk
from app.domain.vehicles import is_high_ladder, sum_combat_crew_and_gdzs
from app.exports.report_excel import _part_order, _select_submitted_units
from app.models import DailyReport
from app.schemas.report import FleetVehicleRow
from app.services.fleet import get_fleet_from_loaded_report

TEMPLATE = Path(__file__).with_name("pps_template.xlsx")

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
X14AC_NS = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac"
XML_NS = "http://www.w3.org/XML/1998/namespace"

ET.register_namespace("", MAIN_NS)
ET.register_namespace("r", REL_NS)
ET.register_namespace("mc", MC_NS)
ET.register_namespace("x14ac", X14AC_NS)


def _tag(name: str) -> str:
    return f"{{{MAIN_NS}}}{name}"


def _col_letters(ref: str) -> str:
    return re.sub(r"\d+", "", ref)


def _serialize_sheet(sheet_root: ET.Element) -> bytes:
    """Сериализует лист с сохранением xmlns:r и xmlns:x14ac (нужны Excel для mc:Ignorable)."""
    xml = ET.tostring(sheet_root, encoding="utf-8", xml_declaration=True).decode("utf-8")
    open_tag_end = xml.find(">", xml.find("<worksheet"))
    if open_tag_end != -1:
        open_tag = xml[:open_tag_end]
        missing = [
            f'xmlns:{prefix}="{uri}"'
            for prefix, uri in (("r", REL_NS), ("x14ac", X14AC_NS))
            if f"xmlns:{prefix}=" not in open_tag
        ]
        if missing:
            xml = xml[:open_tag_end] + " " + " ".join(missing) + xml[open_tag_end:]
    return xml.encode("utf-8")


def _workbook(rows: list[tuple[str, dict[str, int]]]) -> bytes:
    """Обновляет строки данных, sharedStrings и calcChain в шаблоне через ElementTree."""
    if not rows:
        raise ValueError("Нет подразделений для формы НЦУКС.")
    output = io.BytesIO()
    with ZipFile(TEMPLATE) as source, ZipFile(output, "w") as result:
        sheet_root = ET.fromstring(source.read("xl/worksheets/sheet1.xml"))
        sheet_data = sheet_root.find(_tag("sheetData"))
        if sheet_data is None:
            raise ValueError("В шаблоне НЦУКС отсутствует элемент sheetData.")

        sample_row: ET.Element | None = None
        header_refs: list[int] = []
        header_str_cells = 0
        rows_to_remove: list[ET.Element] = []

        for row_el in list(sheet_data.findall(_tag("row"))):
            r_num = int(row_el.attrib.get("r", "0"))
            if r_num < 7:
                for cell in row_el.findall(_tag("c")):
                    if cell.attrib.get("t") == "s":
                        header_str_cells += 1
                        v_el = cell.find(_tag("v"))
                        if v_el is not None and v_el.text and v_el.text.isdigit():
                            header_refs.append(int(v_el.text))
            else:
                if r_num == 7 and sample_row is None:
                    sample_row = copy.deepcopy(row_el)
                rows_to_remove.append(row_el)

        if sample_row is None:
            raise ValueError("В шаблоне НЦУКС отсутствует эталонная строка 7.")

        fixed_refs: list[int] = []
        for cell in sample_row.findall(_tag("c")):
            if cell.attrib.get("t") == "s" and _col_letters(cell.attrib.get("r", "")) in (
                "B",
                "C",
                "D",
                "E",
            ):
                v_el = cell.find(_tag("v"))
                if v_el is not None and v_el.text and v_el.text.isdigit():
                    fixed_refs.append(int(v_el.text))

        keep_count = max(header_refs + fixed_refs, default=-1) + 1

        # Обновляем sharedStrings.xml
        sst_root = ET.fromstring(source.read("xl/sharedStrings.xml"))
        all_si = list(sst_root.findall(_tag("si")))
        for extra_si in all_si[keep_count:]:
            sst_root.remove(extra_si)
        kept_count = len(sst_root.findall(_tag("si")))

        names = list(dict.fromkeys(name for name, _ in rows))
        indices: dict[str, int] = {}
        for idx_offset, name in enumerate(names):
            indices[name] = kept_count + idx_offset
            si_el = ET.SubElement(sst_root, _tag("si"))
            t_el = ET.SubElement(si_el, _tag("t"))
            if name != name.strip() or "\n" in name:
                t_el.set(f"{{{XML_NS}}}space", "preserve")
            t_el.text = name

        total_refs = header_str_cells + (len(fixed_refs) + 1) * len(rows)
        sst_root.set("count", str(total_refs))
        sst_root.set("uniqueCount", str(kept_count + len(names)))

        # Перестраиваем строки данных с 7-й строки
        for old_row in rows_to_remove:
            sheet_data.remove(old_row)

        today = (get_now_msk().date() - dt.date(1899, 12, 30)).days
        for number, (name, values) in enumerate(rows, start=7):
            new_row = copy.deepcopy(sample_row)
            new_row.set("r", str(number))
            for cell in new_row.findall(_tag("c")):
                col = _col_letters(cell.attrib.get("r", ""))
                cell.set("r", f"{col}{number}")
                if col == "A":
                    v_el = cell.find(_tag("v"))
                    if v_el is None:
                        v_el = ET.SubElement(cell, _tag("v"))
                    v_el.text = str(today)
                elif col == "F":
                    v_el = cell.find(_tag("v"))
                    if v_el is None:
                        v_el = ET.SubElement(cell, _tag("v"))
                    v_el.text = str(indices[name])
                elif col not in ("B", "C", "D", "E"):
                    cell.attrib.pop("t", None)
                    for child in list(cell):
                        cell.remove(child)
                    ET.SubElement(cell, _tag("v")).text = str(values.get(col, 0))
            sheet_data.append(new_row)

        dim_el = sheet_root.find(_tag("dimension"))
        if dim_el is not None:
            dim_ref = dim_el.attrib.get("ref", "")
            dim_el.set(
                "ref",
                re.sub(r"A1:FY\d+", f"A1:FY{6 + len(rows)}", dim_ref) or f"A1:FY{6 + len(rows)}",
            )

        # Обновляем calcChain.xml для формул TODAY() в столбце A
        calc_root = ET.fromstring(source.read("xl/calcChain.xml"))
        for c_el in list(calc_root.findall(_tag("c"))):
            if re.fullmatch(r"A\d+", c_el.attrib.get("r", "")):
                calc_root.remove(c_el)
        for number in range(7, 7 + len(rows)):
            c_el = ET.SubElement(calc_root, _tag("c"))
            c_el.set("r", f"A{number}")
            c_el.set("i", "1")
            c_el.set("l", "1")

        updates = {
            "xl/worksheets/sheet1.xml": _serialize_sheet(sheet_root),
            "xl/sharedStrings.xml": ET.tostring(sst_root, encoding="utf-8", xml_declaration=True),
            "xl/calcChain.xml": ET.tostring(calc_root, encoding="utf-8", xml_declaration=True),
        }
        for item in source.infolist():
            result.writestr(
                item,
                updates[item.filename] if item.filename in updates else source.read(item),
            )
    return output.getvalue()


# Первый столбец каждой четвёрки: расчёт, резерв (исправна), ТО, ремонт.
_GROUPS: dict[str, str] = {
    "АЦ": "G",
    "АЦЛ": "K",
    "АПС": "O",
    "ПСА": "O",
    "АПП": "S",
    "АНР": "W",
    "АП": "AA",
    "АПТ": "AE",
    "АКТ": "AI",
    "ПНС": "AM",
    "НРК": "AQ",
    "ППП": "AU",
    "АЛ": "BC",
    "АЛ30+": "BG",
    "АПК": "BK",
    "АКП": "BK",
    "АР": "BO",
    "АСА": "BS",
    "АГ": "BW",
    "АД": "CA",
    "АШ": "CE",
    "АСО": "CI",
    "АВЗ": "CM",
    "АВТОБУС": "CQ",
    "БЕНЗОВОЗ": "CU",
    "ГРУЗОВОЙ": "CY",
    "ФУРГОН": "CY",
    "КРАН": "DC",
    "ИНЖЕНЕРНАЯ": "DG",
    "ЛОДКА": "DK",
    "ЛОДОЧНЫЙ": "DK",
    "МОТОТЕХНИКА": "DO",
    "ОМ": "DS",
    "ХОЗ": "DS",
    "ПРИЦЕП": "DS",
    "АРС": "DW",
    "БАС": "EA",
    "МП": "EE",
}
_STATUS_OFFSET: dict[str, int] = {
    **dict.fromkeys(ACTIVE_COMBAT_STATUSES, 0),
    **dict.fromkeys(RESERVE_STATUSES, 1),
    VehicleStatus.TO_1.value: 2,
    VehicleStatus.TO_2.value: 2,
    VehicleStatus.REPAIR.value: 3,
}


def _vehicle_column(vehicle: FleetVehicleRow) -> str | None:
    offset = _STATUS_OFFSET.get(vehicle.status)
    if offset is None:
        return None
    label = vehicle.short_label.strip().upper()
    family = (vehicle.family_code or label.split("-")[0]).strip().upper()
    if label.startswith("АЛ"):
        family = "АЛ30+" if is_high_ladder(label) else "АЛ"
    other = {"MAIN": "AY", "SPECIAL": "CM", "AUXILIARY": "DS"}
    start = _GROUPS.get(family, other.get(vehicle.category, "EI"))
    return get_column_letter(column_index_from_string(start) + offset)


def _values(report: DailyReport, fleet: list[FleetVehicleRow]) -> dict[str, int]:
    values = {get_column_letter(i): 0 for i in range(7, column_index_from_string("EL") + 1)}
    for vehicle in fleet:
        column = _vehicle_column(vehicle)
        if column:
            values[column] += 1
    _, gdzs_tot = sum_combat_crew_and_gdzs(fleet)
    values["FG"] = gdzs_tot
    if not report.use_extended_fields:
        return values

    eq = compute_equipment_totals(report, fleet)
    values.update(
        EO=eq.foam_calc,
        EQ=eq.foam_res + eq.foam_stock,
        ES=eq.sizod_air_calc,
        ET=eq.sizod_air_res,
        EU=eq.sizod_ox_calc,
        EV=eq.sizod_ox_res,
        EW=eq.l1_calc,
        EX=eq.tok_calc,
        EY=eq.task_calc + eq.hydro_calc,
        EZ=eq.gasi_calc,
        FA=eq.gasi_res,
        FB=parse_nk(report.nk_status)[0] + report.attached_nk,
        FD=report.ko_count + report.attached_ko,
        FE=report.drivers_count + report.attached_drivers,
        FF=report.firefighters_count + report.attached_firefighters,
        FL=report.dispatchers_count + report.attached_disp,
        FM=report.absent_vacation,
        FN=report.absent_sick,
        FO=report.absent_trip,
        FP=report.absent_other,
    )
    return values


def build_pps_report(
    db: Session, scope: str, target_id: int, duty_date: dt.date
) -> tuple[bytes, str]:
    """Формирует книгу НЦУКС по поданным запискам части или отряда (без хардкода кодов)."""
    if scope not in ("psch", "pso"):
        raise ValueError("Форма НЦУКС доступна для части и отряда.")
    pairs, label = _select_submitted_units(db, scope, target_id, duty_date)
    rows: list[tuple[str, dict[str, int]]] = []
    for unit, report in sorted(pairs, key=_part_order):
        if not unit.participates_in_report:
            continue
        pps_name = (report.unit_pps_name or unit.pps_name or "").strip()
        if not pps_name:
            raise ValueError(
                f"В справочнике укажите полное наименование ПСЧ-{unit.code} для формы НЦУКС."
            )
        fleet, _ = get_fleet_from_loaded_report(report)
        rows.append((pps_name, _values(report, fleet)))
    if not rows:
        raise ValueError("За выбранные сутки нет поданных записок ПСЧ для формы НЦУКС.")
    return _workbook(rows), f"НЦУКС_{label}_{duty_date:%d.%m.%Y}.xlsx"
