"""Выгрузка отчёта «Привлечение в ФПС» в Excel (.xlsx)."""

import io
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter

from app.exports.cells import save_workbook, set_formula_cell
from app.exports.report_excel import (
    FONT_BOLD,
    FONT_TITLE,
    TOTAL_FILL,
    append_header_row,
    append_styled_row,
    set_column_widths,
)


def _preamble(sheet, title: str, report: dict[str, Any]) -> None:
    append_styled_row(sheet, [title])[0].font = FONT_TITLE
    append_styled_row(
        sheet, ["Период", f"{report['date_from']:%d.%m.%Y} — {report['date_to']:%d.%m.%Y}"]
    )
    append_styled_row(sheet, ["Сформировано (МСК)", report["formed"].replace(tzinfo=None)])


def build_fps_excel(report: dict[str, Any]) -> tuple[bytes, str]:
    """Формирует книгу Excel с листами «По подразделениям», «Рейтинг ФПС» и «Детализация»."""
    wb = Workbook()

    # 1. Лист «По подразделениям»
    ws_units = wb.active
    ws_units.title = "По подразделениям"
    _preamble(ws_units, "Привлечение сил и средств в ФПС — по подразделениям", report)
    h1 = append_header_row(
        ws_units,
        [
            "Подразделение",
            "Случаев",
            "Не закрыто",
            "Машино-часы",
            "Человеко-часы",
            "Пробег (км)",
            "По типам техники",
        ],
    )
    set_column_widths(ws_units, [34, 13, 13, 16, 17, 15, 36])
    ws_units.freeze_panes = f"B{h1 + 1}"

    pso_rows: list[int] = []
    cur_pso: int | None = None
    cur_parts: list[int] = []

    def _flush_pso():
        if cur_pso is None or not cur_parts:
            return
        r1, r2 = cur_parts[0], cur_parts[-1]
        for ci, fmt in ((2, "0"), (3, "0"), (4, "0.00"), (5, "0.00"), (6, "0.0")):
            col = get_column_letter(ci)
            c = set_formula_cell(ws_units, cur_pso, ci, f"=SUM({col}{r1}:{col}{r2})")
            c.number_format = fmt

    for row in report["by_units"]:
        lvl = row["level"]
        if lvl == "pso":
            _flush_pso()
            cells = append_styled_row(
                ws_units, [row["name"], 0, 0, 0.0, 0.0, 0.0, row["by_type_text"]]
            )
            for c in cells:
                c.font = FONT_BOLD
                c.fill = TOTAL_FILL
            cur_pso = int(ws_units.max_row)
            cur_parts = []
            pso_rows.append(cur_pso)
        elif lvl == "part":
            cells = append_styled_row(
                ws_units,
                [
                    row["name"],
                    row["cases"],
                    row["open_cases"],
                    row["vehicle_hours"],
                    row["person_hours"],
                    row.get("mileage_km", 0.0),
                    row["by_type_text"],
                ],
            )
            cells[0].alignment = Alignment(indent=1)
            cells[3].number_format = "0.00"
            cells[4].number_format = "0.00"
            cells[5].number_format = "0.0"
            cur_parts.append(ws_units.max_row)
        else:
            _flush_pso()
            cur_pso = None
            cur_parts = []
            cells = append_styled_row(
                ws_units, [row["name"], 0, 0, 0.0, 0.0, 0.0, row["by_type_text"]]
            )
            tot_r = ws_units.max_row
            for c in cells:
                c.font = FONT_BOLD
                c.fill = TOTAL_FILL
            for ci, fmt in ((2, "0"), (3, "0"), (4, "0.00"), (5, "0.00"), (6, "0.0")):
                col = get_column_letter(ci)
                val = f"=SUM({','.join(f'{col}{pr}' for pr in pso_rows)})" if pso_rows else 0
                c = set_formula_cell(ws_units, tot_r, ci, val)
                c.number_format = fmt

    # 2. Лист «Рейтинг ФПС»
    ws_ext = wb.create_sheet("Рейтинг ФПС")
    _preamble(ws_ext, "Привлечение сил и средств в ФПС — рейтинг федеральных частей", report)
    h2 = append_header_row(
        ws_ext,
        [
            "Федеральная часть",
            "Случаев",
            "Не закрыто",
            "Машино-часы",
            "Человеко-часы",
            "Пробег (км)",
            "По типам техники",
        ],
    )
    set_column_widths(ws_ext, [34, 13, 13, 16, 17, 15, 36])
    ws_ext.freeze_panes = f"B{h2 + 1}"

    ext_first = ws_ext.max_row + 1
    for item in report["by_external"]:
        cells = append_styled_row(
            ws_ext,
            [
                item["external_label"],
                item["cases"],
                item["open_cases"],
                item["vehicle_hours"],
                item["person_hours"],
                item.get("mileage_km", 0.0),
                item["by_type_text"],
            ],
        )
        cells[3].number_format = "0.00"
        cells[4].number_format = "0.00"
        cells[5].number_format = "0.0"
    ext_last = ws_ext.max_row
    tot_cells = append_styled_row(ws_ext, ["ИТОГО", 0, 0, 0.0, 0.0, 0.0, ""])
    tot_ext_r = ws_ext.max_row
    for c in tot_cells:
        c.font = FONT_BOLD
        c.fill = TOTAL_FILL
    for ci, fmt in ((2, "0"), (3, "0"), (4, "0.00"), (5, "0.00"), (6, "0.0")):
        col = get_column_letter(ci)
        val = f"=SUM({col}{ext_first}:{col}{ext_last})" if ext_last >= ext_first else 0
        c = set_formula_cell(ws_ext, tot_ext_r, ci, val)
        c.number_format = fmt

    # 3. Лист «Детализация» (плоский)
    ws_det = wb.create_sheet("Детализация")
    _preamble(ws_det, "Привлечение сил и средств в ФПС — реестр случаев", report)
    h3 = append_header_row(
        ws_det,
        [
            "Дата суток",
            "ПСО",
            "ПСЧ",
            "Тип",
            "Модель",
            "Госномер",
            "Экипаж",
            "Федеральная часть",
            "Начало",
            "Окончание",
            "Статус",
            "Машино-часы",
            "Человеко-часы",
            "Пробег (км)",
            "Примечание",
            "Создал",
            "Изменил",
        ],
    )
    set_column_widths(ws_det, [14, 24, 18, 12, 22, 16, 10, 26, 17, 17, 16, 14, 15, 13, 32, 20, 20])
    ws_det.freeze_panes = f"D{h3 + 1}"
    for rec in report["records"]:
        status_txt = (
            "Укажите возврат"
            if rec["needs_return_time"]
            else ("Открыта" if rec["is_open"] else "Закрыта")
        )
        cells = append_styled_row(
            ws_det,
            [
                rec["duty_date"],
                rec["pso_name"],
                rec["psch_name"],
                rec["veh_code"],
                rec["veh_model"],
                rec["veh_plate"],
                rec["crew_count"],
                rec["external_label"],
                rec["started_at"],
                rec["ended_at"] if rec["ended_at"] else "—",
                status_txt,
                rec["vehicle_hours"] if rec["vehicle_hours"] is not None else 0.0,
                rec["person_hours"] if rec["person_hours"] is not None else 0.0,
                rec["mileage_km"] if rec.get("mileage_km") is not None else "—",
                rec["note"] or "—",
                rec["creator_name"],
                rec["updater_name"] or "—",
            ],
        )
        cells[11].number_format = "0.00"
        cells[12].number_format = "0.00"
        if rec.get("mileage_km") is not None:
            cells[13].number_format = "0.0"
    ws_det.auto_filter.ref = f"A{h3}:Q{ws_det.max_row}"

    buf = io.BytesIO()
    save_workbook(wb, buf)
    fname = f"Привлечение_в_ФПС_{report['date_from']:%d.%m.%Y}_{report['date_to']:%d.%m.%Y}.xlsx"
    return buf.getvalue(), fname
