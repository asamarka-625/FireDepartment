"""Генерация отчёта Excel (.xlsx) из 3 листов: Техника, Строевая записка, Сводка по технике."""

import datetime as dt
import io
import re
from collections import defaultdict

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.domain.personnel import effective_staff_present
from app.exports.cells import save_workbook, set_formula_cell
from app.exports.labels import format_operational_car_excel
from app.models import ACTIVE_COMBAT_STATUSES, DailyReport, PsoDailyMeta, Unit
from app.schemas.report import FIRE_CATEGORIES, FleetVehicleRow, is_ac_family
from app.services.duty import MONTHS_GENITIVE, get_current_duty_date, get_now_msk
from app.services.fleet import get_fleet_from_loaded_report

THIN = Side(border_style="thin", color="888888")
BORDER_ALL = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEADER_FILL = PatternFill("solid", fgColor="E8EEF5")
SUBHEADER_FILL = PatternFill("solid", fgColor="DCE9F6")
TOTAL_FILL = PatternFill("solid", fgColor="F2F4F8")
FONT_BODY = Font(name="Times New Roman", size=12, color="111827")
FONT_BOLD = Font(name="Times New Roman", size=12, bold=True, color="111827")
FONT_HEADER = FONT_SUBHEADER = FONT_TITLE = FONT_BOLD

# Цвета соответствуют статусам на форме ПСЧ.
STATUS_COLORS = {
    "Включено": ("ECFDF3", "15803D"),
    "ВП": ("FFFFFF", "15803D"),
    "Резерв": ("FEF3C7", "92400E"),
    "Ремонт": ("FEF2F2", "B91C1C"),
    "Передислокация": ("F5F5F5", "404040"),
}
STATUS_COLORS_DEFAULT = ("F5F5F5", "525252")


def _style_status(cell, row):
    status = row.status
    if row.redeployment_direction == "OUTGOING":
        status = "Передислокация"
    elif status.startswith("Резерв"):
        status = "Резерв"
    bg, text = STATUS_COLORS.get(status, STATUS_COLORS_DEFAULT)
    cell.fill = PatternFill("solid", fgColor=bg)
    cell.font = Font(name="Times New Roman", size=12, bold=False, color=text)


def _format_unit_multiline(raw_name: str) -> str:
    """Переносит район в скобках на новую строку: «ПСЧ-20\\n(КРАСНОСЕЛЬСКИЙ РАЙОН)»."""
    txt = (raw_name or "").strip().upper()
    return re.sub(r"\s+\(", "\n(", txt, count=1)


def _autofit_columns(
    sheet,
    min_widths: list[int],
    max_widths: list[int],
    *,
    skip_rows: set[int] | None = None,
) -> None:
    """Автоподбор ширины столбцов с учётом переносов строк и ограничений min/max."""
    skip = skip_rows or set()
    widths = list(min_widths)
    for row in sheet.iter_rows():
        if row and row[0].row in skip:
            continue
        for idx, cell in enumerate(row):
            if idx >= len(widths):
                break
            val = cell.value
            if val is None:
                continue
            if isinstance(val, str) and val.startswith("="):
                continue
            if isinstance(val, dt.datetime):
                text = "00.00.0000 00:00"
            elif isinstance(val, dt.date):
                text = "00.00.0000"
            else:
                text = str(val)
            longest = max((len(line) for line in text.split("\n")), default=0)
            est = min(max_widths[idx], max(min_widths[idx], longest + 3))
            if est > widths[idx]:
                widths[idx] = est
    set_column_widths(sheet, widths)


def _part_order(pair):
    unit, report = pair
    label = report.unit_short_name or report.unit_full_name or unit.code
    number = re.search(r"\d+", label) or re.search(r"\d+", unit.code)
    return (int(number[0]) if number else float("inf"), label.casefold(), unit.id)


INTEGER_WITHOUT_ZERO = "0;-0;;@"
PERCENT_WITHOUT_ZERO = "0.00%;-0.00%;;@"


def append_styled_row(sheet, values):
    """Добавляет строку с безопасной записью текста (защита от формул) и форматом дат."""
    sheet.append(values)
    for cell in sheet[sheet.max_row]:
        cell.font = FONT_BODY
        if isinstance(cell.value, str):
            cell.data_type = "s"
        if isinstance(cell.value, dt.date) and not isinstance(cell.value, dt.datetime):
            cell.number_format = "dd.mm.yyyy"
        elif isinstance(cell.value, dt.datetime):
            cell.number_format = "dd.mm.yyyy hh:mm"
    return sheet[sheet.max_row]


def append_header_row(sheet, values, height: int = 28) -> int:
    """Добавляет шапку таблицы в Excel и возвращает номер строки."""
    for cell in append_styled_row(sheet, values):
        cell.fill = HEADER_FILL
        cell.font = FONT_HEADER
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    sheet.row_dimensions[sheet.max_row].height = height
    return sheet.max_row


def set_column_widths(sheet, widths) -> None:
    """Устанавливает ширины столбцов листа Excel."""
    for idx, w in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(idx)].width = w


def _excel_person_name(value: str | None) -> str | None:
    name = (value or "").strip()
    return name if name not in ("", "-", "–", "—") else None


def _excel_status_label(row: FleetVehicleRow) -> str:
    if row.redeployment_direction == "OUTGOING":
        dt_str = (
            row.redeployment_start_date.strftime("%d.%m.%Y") if row.redeployment_start_date else ""
        )
        return f"Передислокация → ПСЧ-{row.redeployment_peer_code} с {dt_str}".strip()
    return row.status


def _excel_combat_status_cell(row: FleetVehicleRow):
    if row.redeployment_direction == "OUTGOING":
        return f"ПЕРЕДИСЛОКАЦИЯ → ПСЧ-{row.redeployment_peer_code}"
    if row.status == "Включено" and row.category in FIRE_CATEGORIES:
        return row.crew_count
    return row.status.upper()


def _select_submitted_units(
    db: Session, scope: str, target_id: int | None, duty_date: dt.date
) -> tuple[list[tuple[Unit, DailyReport]], str]:
    cur_date = get_current_duty_date()
    is_archive = duty_date < cur_date

    if is_archive:
        q = (
            select(Unit, DailyReport)
            .join(DailyReport, DailyReport.unit_id == Unit.id)
            .options(joinedload(DailyReport.vehicles))
            .where(
                DailyReport.duty_date == duty_date,
                DailyReport.is_submitted.is_(True),
            )
        )
        effective_pso = func.coalesce(DailyReport.pso_unit_id, Unit.parent_id, Unit.id)
        if scope == "psch":
            u = db.get(Unit, target_id)
            if not u or u.unit_type != "PSCH":
                raise ValueError("ПСЧ не найдена")
            q = q.where(Unit.unit_type == "PSCH", Unit.id == u.id)
            scope_label = f"ПСЧ-{u.code}"
        elif scope == "pso":
            pso = db.get(Unit, target_id)
            if not pso or pso.unit_type != "PSO":
                raise ValueError("ПСО не найдено")
            q = q.where(Unit.unit_type.in_(("PSCH", "PSO")), effective_pso == pso.id)
            scope_label = f"ПСО_{pso.code}"
        elif scope == "garrison":
            q = q.where(Unit.unit_type.in_(("PSCH", "PSO")))
            scope_label = "Гарнизон"
        else:
            raise ValueError("Неизвестный уровень выгрузки")

        rows = db.execute(q.order_by(Unit.sort_order, Unit.id)).unique().all()
        return [(u, rep) for u, rep in rows], scope_label

    if scope == "psch":
        u = db.get(Unit, target_id)
        if not u or u.unit_type != "PSCH":
            raise ValueError("ПСЧ не найдена")
        q_units = select(Unit).where(
            Unit.unit_type == "PSCH",
            Unit.is_active.is_(True),
            Unit.participates_in_report.is_(True),
            Unit.id == u.id,
        )
        scope_label = f"ПСЧ-{u.code}"
    elif scope == "pso":
        pso = db.get(Unit, target_id)
        if not pso or pso.unit_type != "PSO":
            raise ValueError("ПСО не найдено")
        q_units = select(Unit).where(
            Unit.is_active.is_(True),
            (
                (Unit.unit_type == "PSCH")
                & (Unit.participates_in_report.is_(True))
                & (Unit.parent_id == pso.id)
            )
            | ((Unit.unit_type == "PSO") & (Unit.id == pso.id)),
        )
        scope_label = f"ПСО_{pso.code}"
    elif scope == "garrison":
        q_units = select(Unit).where(
            Unit.is_active.is_(True),
            ((Unit.unit_type == "PSCH") & (Unit.participates_in_report.is_(True)))
            | (Unit.unit_type == "PSO"),
        )
        scope_label = "Гарнизон"
    else:
        raise ValueError("Неизвестный уровень выгрузки")

    units = db.scalars(q_units.order_by(Unit.sort_order, Unit.id)).all()
    if not units:
        return [], scope_label

    unit_ids = [u.id for u in units]
    reports = {
        r.unit_id: r
        for r in db.scalars(
            select(DailyReport)
            .options(joinedload(DailyReport.vehicles))
            .where(
                DailyReport.unit_id.in_(unit_ids),
                DailyReport.duty_date == duty_date,
                DailyReport.is_submitted.is_(True),
            )
        )
        .unique()
        .all()
    }
    result = [(u, reports[u.id]) for u in units if u.id in reports]
    return result, scope_label


def _build_tech_sheet(
    ws_tech,
    db: Session,
    submitted_pairs: list[tuple[Unit, DailyReport]],
    duty_date: dt.date,
) -> dict[int, tuple[list[FleetVehicleRow], list[FleetVehicleRow]]]:
    """Лист 1: Техника (без группировки, без лишних заливок, с плановой датой окончания ремонта)."""
    tech_headers = [
        "Подразделение",
        "Тип техники",
        "Модель",
        "Номер",
        "Статус",
        "Комментарий",
        "Дата",
        "Планируемая дата окончания ремонта",
    ]
    ws_tech.append(tech_headers)
    for col_i in range(1, 9):
        c = ws_tech.cell(1, col_i)
        c.font = FONT_HEADER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = BORDER_ALL
    ws_tech.row_dimensions[1].height = 30

    row_t = 2
    fleets_cache: dict[int, tuple[list[FleetVehicleRow], list[FleetVehicleRow]]] = {}
    pso_names: dict[int | None, str] = {
        row[0]: row[1]
        for row in db.execute(
            select(PsoDailyMeta.pso_unit_id, PsoDailyMeta.pso_short_name).where(
                PsoDailyMeta.duty_date == duty_date
            )
        ).all()
    }
    groups: dict[int | None, list[tuple[Unit, DailyReport]]] = defaultdict(list)
    for unit, rep in submitted_pairs:
        groups[rep.pso_unit_id or unit.parent_id or unit.id].append((unit, rep))

    missing_pso_ids = [pid for pid in groups if pid and not pso_names.get(pid)]
    if missing_pso_ids:
        for pso_u in db.scalars(select(Unit).where(Unit.id.in_(missing_pso_ids))).all():
            pso_names[pso_u.id] = pso_u.short_name

    def district_name(pid: int | None) -> str:
        return pso_names.get(pid) or "Без ПСО"

    def district_order(pid: int | None) -> tuple[str, int]:
        name = district_name(pid).casefold().replace("ё", "е")
        return (name.partition("псо ")[-1] if "псо " in name else name, pid or 0)

    ws_tech.freeze_panes = "B2"
    for pid in sorted(groups, key=district_order):
        for unit, _rep in groups[pid]:
            working, outgoing = get_fleet_from_loaded_report(_rep)
            fleets_cache[unit.id] = (working, outgoing)

            own_rows = [r for r in working if r.redeployment_direction != "INCOMING"] + outgoing
            own_rows.sort(key=lambda r: (r.type_sort_order, r.dispatch_order or 999, r.vehicle_id))
            if not own_rows:
                continue
            start_r = row_t
            unit_label = _rep.unit_full_name or _rep.unit_short_name or unit.name
            for r_item in own_rows:
                ws_tech.cell(row_t, 1, unit_label)
                ws_tech.cell(row_t, 2, r_item.full_type_label)
                ws_tech.cell(row_t, 3, r_item.model)
                ws_tech.cell(row_t, 4, r_item.plate_number)
                ws_tech.cell(row_t, 5, _excel_status_label(r_item))
                ws_tech.cell(row_t, 6, r_item.comment_reason or "")
                date_cell = ws_tech.cell(
                    row_t, 7, r_item.comment_date if r_item.comment_date else None
                )
                if r_item.comment_date:
                    date_cell.number_format = "DD.MM.YYYY"
                end_dt = (
                    r_item.repair_expected_end_date
                    if r_item.status == "Ремонт" and r_item.repair_expected_end_date
                    else None
                )
                end_cell = ws_tech.cell(row_t, 8, end_dt)
                if end_dt:
                    end_cell.number_format = "DD.MM.YYYY"
                for ci in range(1, 9):
                    cell = ws_tech.cell(row_t, ci)
                    cell.font = FONT_BOLD if ci == 1 else FONT_BODY
                    cell.border = BORDER_ALL
                    cell.alignment = Alignment(
                        horizontal="center" if ci in (4, 5, 7, 8) else "left",
                        vertical="center",
                        wrap_text=True,
                    )
                _style_status(ws_tech.cell(row_t, 5), r_item)
                ws_tech.row_dimensions[row_t].height = (
                    42
                    if len(r_item.full_type_label) > 30 or len(r_item.comment_reason or "") > 36
                    else 28
                )
                row_t += 1
            end_r = row_t - 1
            if end_r > start_r:
                ws_tech.merge_cells(start_row=start_r, start_column=1, end_row=end_r, end_column=1)
            ws_tech.cell(start_r, 1).alignment = Alignment(
                horizontal="left", vertical="center", wrap_text=True
            )

    _autofit_columns(
        ws_tech,
        min_widths=[24, 22, 18, 14, 18, 22, 13, 18],
        max_widths=[36, 34, 30, 20, 32, 44, 16, 22],
    )
    return fleets_cache


def _build_main_sheet(
    ws_main,
    submitted_pairs: list[tuple[Unit, DailyReport]],
    fleets_cache: dict[int, tuple[list[FleetVehicleRow], list[FleetVehicleRow]]],
    duty_date: dt.date,
    cur_date: dt.date,
    now_msk: dt.datetime,
) -> tuple[list[tuple[str, bool]], int]:
    """Лист 2: Строевая записка (13 столбцов A..M без лишних объединений и заливок)."""
    main_pairs = [
        (u, rep)
        for u, rep in submitted_pairs
        if not (
            rep.staff_authorized == 0
            and rep.staff_listed == 0
            and effective_staff_present(rep) == 0
        )
    ]

    ws_main.merge_cells("A1:M1")
    ws_main["A1"] = "Строевая записка противопожарной службы Санкт-Петербурга"
    ws_main["A1"].font = FONT_TITLE
    ws_main["A1"].alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws_main.row_dimensions[1].height = 24

    ws_main.merge_cells("A2:D2")
    if duty_date < cur_date:
        ref_time = next(
            (rep.report_time_label for _, rep in main_pairs if rep.report_time_label),
            "09:00",
        )
        m_time = re.match(r"^(\d{1,2}):(\d{2})$", ref_time.strip())
        hdr_h, hdr_m = (int(m_time.group(1)), int(m_time.group(2))) if m_time else (9, 0)
        ws_main["A2"] = f"На {hdr_h:02d} часов {hdr_m:02d} минут"
    else:
        ws_main["A2"] = f"На {now_msk.hour:02d} часов {now_msk.minute:02d} минут"
    ws_main["A2"].font = FONT_BODY
    ws_main["A2"].alignment = Alignment(horizontal="center", vertical="center")
    ws_main["E2"] = duty_date.day
    ws_main["E2"].font = FONT_BODY
    ws_main["E2"].alignment = Alignment(horizontal="center", vertical="center")
    ws_main.merge_cells("F2:G2")
    ws_main["F2"] = MONTHS_GENITIVE[duty_date.month]
    ws_main["F2"].font = FONT_BODY
    ws_main["F2"].alignment = Alignment(horizontal="center", vertical="center")
    ws_main["H2"] = duty_date.year
    ws_main["H2"].font = FONT_BODY
    ws_main["H2"].alignment = Alignment(horizontal="center", vertical="center")
    ws_main.merge_cells("I2:M2")
    ws_main["I2"] = "года"
    ws_main["I2"].font = FONT_BODY
    ws_main["I2"].alignment = Alignment(horizontal="center", vertical="center")
    ws_main.row_dimensions[2].height = 20

    for rr in (1, 2):
        for cc in range(1, 14):
            ws_main.cell(rr, cc).border = BORDER_ALL

    ws_main.merge_cells("A3:A5")
    ws_main["A3"] = "№"
    ws_main.merge_cells("B3:B5")
    ws_main["B3"] = "Подразделение"
    ws_main.merge_cells("C3:C5")
    ws_main["C3"] = "По штату"
    ws_main.merge_cells("D3:D5")
    ws_main["D3"] = "По списку"
    ws_main.merge_cells("E3:E5")
    ws_main["E3"] = "На лицо"
    ws_main.merge_cells("F3:F5")
    ws_main["F3"] = "Отсутствуют"

    ws_main.merge_cells("G3:K4")
    ws_main["G3"] = "В боевом расчёте (на дежурстве)"
    ws_main["G5"] = "Техника"
    ws_main["H5"] = "Личный состав"
    ws_main["I5"] = "ГДЗС"
    ws_main["J5"] = "Всего"
    ws_main["K5"] = "Старший на машине"

    ws_main.merge_cells("L3:L5")
    ws_main["L3"] = "Оперативный автомобиль"
    ws_main.merge_cells("M3:M5")
    ws_main["M3"] = "Руководство караула"

    for rr in range(3, 6):
        ws_main.row_dimensions[rr].height = 23
        for cc in range(1, 14):
            c = ws_main.cell(rr, cc)
            c.font = FONT_BODY
            c.border = BORDER_ALL
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    cur_r = 6
    first_data_row = 6
    total_units_count = 0
    total_combat_units = 0
    submitted_unit_ids = {u.id for u, _ in main_pairs}
    outgoing_outside_count = 0
    vt_order: dict[str, int] = {}
    vt_has_order: dict[str, bool] = {}

    for idx_u, (unit, rep) in enumerate(main_pairs, start=1):
        working, outgoing = fleets_cache[unit.id]
        excel_rows = [r for r in (working + outgoing) if r.show_in_excel_summary]
        excel_rows.sort(
            key=lambda r: (
                0
                if is_ac_family(r.family_code, r.short_label)
                else (1 if r.short_label.startswith("АЛ") else 2),
                r.effective_dispatch_order if r.effective_dispatch_order is not None else 999,
                r.type_sort_order,
                r.vehicle_id,
            )
        )

        outgoing_outside_count += sum(
            1
            for out_r in outgoing
            if out_r.show_in_excel_summary and out_r.effective_unit_id not in submitted_unit_ids
        )

        for wr in working:
            if not wr.show_in_excel_summary:
                continue
            vt_order[wr.short_label] = wr.type_sort_order
            vt_has_order[wr.short_label] = bool(wr.has_dispatch_order)
            total_units_count += 1
            if wr.status in ACTIVE_COMBAT_STATUSES:
                total_combat_units += 1

        start_r = cur_r
        rows_count = max(1, len(excel_rows))
        end_r = start_r + rows_count - 1

        if excel_rows:
            for m in excel_rows:
                tech_label = m.display_code
                if m.redeployment_direction == "INCOMING":
                    tech_label = f"{m.display_code} (из ПСЧ-{m.redeployment_peer_code})"
                ws_main.cell(cur_r, 7, tech_label)
                ws_main.cell(cur_r, 8, _excel_combat_status_cell(m))
                gdzs_val = (
                    m.gdzs_count
                    if (m.status == "Включено" and m.redeployment_direction != "OUTGOING")
                    else 0
                )
                ws_main.cell(cur_r, 9, gdzs_val)
                leader_val = (
                    _excel_person_name(m.crew_leader)
                    if (m.status == "Включено" and m.redeployment_direction != "OUTGOING")
                    else None
                )
                ws_main.cell(cur_r, 11, leader_val)
                cur_r += 1
        else:
            ws_main.cell(cur_r, 7, "-")
            ws_main.cell(cur_r, 8, "-")
            ws_main.cell(cur_r, 9, 0)
            cur_r += 1

        actual_present = effective_staff_present(rep)
        ws_main.cell(start_r, 1, idx_u)
        ws_main.cell(
            start_r,
            2,
            _format_unit_multiline(rep.unit_full_name or rep.unit_short_name or unit.name),
        )
        ws_main.cell(start_r, 3, rep.staff_authorized)
        ws_main.cell(start_r, 4, rep.staff_listed)
        ws_main.cell(start_r, 5, actual_present)
        set_formula_cell(
            ws_main, start_r, 6, f"=IF(D{start_r}>0,MAX(0,(D{start_r}-E{start_r})/D{start_r}),0)"
        )
        set_formula_cell(ws_main, start_r, 10, f"=SUM(H{start_r}:H{end_r})")
        ws_main.cell(start_r, 12, format_operational_car_excel(rep.operational_car_until))
        ws_main.cell(start_r, 13, _excel_person_name(rep.guard_chief_fio))

        for single_col in (1, 2, 3, 4, 5, 6, 10, 12, 13):
            if end_r > start_r:
                ws_main.merge_cells(
                    start_row=start_r, start_column=single_col, end_row=end_r, end_column=single_col
                )

        for rr in range(start_r, end_r + 1):
            ws_main.row_dimensions[rr].height = 32 if rows_count == 1 else 23
            for cc in range(1, 14):
                c = ws_main.cell(rr, cc)
                c.font = FONT_BOLD if cc == 2 else FONT_BODY
                c.border = BORDER_ALL
                if cc == 8 and excel_rows:
                    _style_status(c, excel_rows[rr - start_r])
                if cc in (3, 4, 5, 8, 9, 10):
                    c.number_format = INTEGER_WITHOUT_ZERO
                elif cc == 6:
                    c.number_format = PERCENT_WITHOUT_ZERO
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    last_data_row = cur_r - 1
    tot_r = cur_r
    ws_main.merge_cells(start_row=tot_r, start_column=1, end_row=tot_r, end_column=2)
    ws_main.cell(tot_r, 1, "ИТОГО")
    if last_data_row >= first_data_row:
        set_formula_cell(ws_main, tot_r, 3, f"=SUM(C{first_data_row}:C{last_data_row})")
        set_formula_cell(ws_main, tot_r, 4, f"=SUM(D{first_data_row}:D{last_data_row})")
        set_formula_cell(ws_main, tot_r, 5, f"=SUM(E{first_data_row}:E{last_data_row})")
        set_formula_cell(
            ws_main, tot_r, 6, f"=IF(D{tot_r}>0,MAX(0,(D{tot_r}-E{tot_r})/D{tot_r}),0)"
        )
        set_formula_cell(ws_main, tot_r, 10, f"=SUM(J{first_data_row}:J{last_data_row})")
    else:
        for col in (3, 4, 5, 6, 10):
            ws_main.cell(tot_r, col, 0)
    ws_main.merge_cells(start_row=tot_r, start_column=7, end_row=tot_r, end_column=9)
    summary_parts = []
    if total_units_count:
        summary_parts.append(f"Техники: {total_units_count} ед.")
    if total_combat_units:
        summary_parts.append(f"в боевом расчёте: {total_combat_units}")
    if outgoing_outside_count:
        summary_parts.append(f"передано за пределы отчёта: {outgoing_outside_count}")
    ws_main.cell(tot_r, 7, ", ".join(summary_parts) or None)
    ws_main.merge_cells(start_row=tot_r, start_column=11, end_row=tot_r, end_column=13)

    ws_main.row_dimensions[tot_r].height = 28 if outgoing_outside_count else 22
    for cc in range(1, 14):
        c = ws_main.cell(tot_r, cc)
        c.font = FONT_BOLD
        c.border = BORDER_ALL
        if cc in (3, 4, 5, 10):
            c.number_format = INTEGER_WITHOUT_ZERO
        elif cc == 6:
            c.number_format = PERCENT_WITHOUT_ZERO
        c.alignment = Alignment(
            horizontal="center",
            vertical="center",
            wrap_text=True,
        )

    sig_r = tot_r + 2
    ws_main.merge_cells(start_row=sig_r, start_column=1, end_row=sig_r, end_column=13)
    sig_cell = ws_main.cell(sig_r, 1, "Строевую записку подготовил ____________________________")
    sig_cell.font = FONT_BODY
    sig_cell.alignment = Alignment(horizontal="left", vertical="center")
    ws_main.row_dimensions[sig_r].height = 22

    _autofit_columns(
        ws_main,
        min_widths=[5, 22, 10, 10, 10, 13, 14, 15, 9, 9, 18, 16, 18],
        max_widths=[8, 30, 13, 13, 13, 16, 26, 26, 12, 12, 26, 22, 26],
        skip_rows={1, 2, 3, 4, sig_r},
    )
    ordered_codes = sorted(vt_order.keys(), key=lambda code: (vt_order.get(code, 999), code))
    summary_types = [(code, vt_has_order.get(code, False)) for code in ordered_codes]
    return summary_types, last_data_row


def _countifs_sum(rng_t: str, rng_s: str, patterns: list[str], status_criteria: list[str]) -> str:
    terms = [
        f'COUNTIFS({rng_t},"{pat}",{rng_s},"{crit}")'
        for pat in patterns
        for crit in status_criteria
    ]
    return "=" + "+".join(terms) if terms else "=0"


def _build_summary_sheet(
    ws_sum,
    summary_types: list[tuple[str, bool]],
    last_main_row: int,
) -> None:
    """Лист 3: Сводка по технике — живые формулы COUNTIFS прямо по листу «Строевая записка»."""
    sum_headers = ["Тип техники", "Включено", "Резерв", "Не в боевом расчёте", "Всего"]
    ws_sum.append(sum_headers)
    for col_i in range(1, 6):
        c = ws_sum.cell(1, col_i)
        c.font = FONT_HEADER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = BORDER_ALL
    ws_sum.row_dimensions[1].height = 26

    has_rows = last_main_row >= 6
    rng_t = f"'Строевая записка'!$G$6:$G${last_main_row}"
    rng_s = f"'Строевая записка'!$H$6:$H${last_main_row}"

    s_row = 2
    for code, has_order in summary_types:
        esc_code = code.replace('"', '""')
        patterns = (
            [esc_code, f"{esc_code}-*", f"{esc_code} (*"]
            if has_order
            else [esc_code, f"{esc_code} (*"]
        )
        ws_sum.cell(s_row, 1, code)
        if has_rows:
            set_formula_cell(
                ws_sum, s_row, 2, _countifs_sum(rng_t, rng_s, patterns, [">0", "ВП", "ВКЛЮЧЕНО"])
            )
            set_formula_cell(ws_sum, s_row, 3, _countifs_sum(rng_t, rng_s, patterns, ["РЕЗЕРВ*"]))
            set_formula_cell(
                ws_sum,
                s_row,
                4,
                _countifs_sum(rng_t, rng_s, patterns, ["РЕМОНТ", "ТО-*", "ВЫКЛЮЧЕНА"]),
            )
        else:
            ws_sum.cell(s_row, 2, 0)
            ws_sum.cell(s_row, 3, 0)
            ws_sum.cell(s_row, 4, 0)
        set_formula_cell(ws_sum, s_row, 5, f"=SUM(B{s_row}:D{s_row})")
        for ci in range(1, 6):
            cell = ws_sum.cell(s_row, ci)
            cell.font = FONT_BOLD if ci == 5 else FONT_BODY
            if ci > 1:
                cell.number_format = INTEGER_WITHOUT_ZERO
            cell.border = BORDER_ALL
            cell.alignment = Alignment(
                horizontal="left" if ci == 1 else "center", vertical="center", wrap_text=True
            )
        s_row += 1

    last_s_row = s_row - 1
    ws_sum.cell(s_row, 1, "ИТОГО")
    for ci in range(2, 6):
        col_let = get_column_letter(ci)
        set_formula_cell(
            ws_sum, s_row, ci, f"=SUM({col_let}2:{col_let}{last_s_row})" if last_s_row >= 2 else 0
        )
    for ci in range(1, 6):
        c = ws_sum.cell(s_row, ci)
        c.font = FONT_BOLD
        c.border = BORDER_ALL
        if ci > 1:
            c.number_format = INTEGER_WITHOUT_ZERO
        c.alignment = Alignment(
            horizontal="left" if ci == 1 else "center", vertical="center", wrap_text=True
        )

    _autofit_columns(
        ws_sum,
        min_widths=[18, 13, 13, 22, 13],
        max_widths=[28, 16, 16, 26, 16],
    )


def build_excel_report(
    db: Session, scope: str, target_id: int | None, duty_date: dt.date
) -> tuple[bytes, str]:
    """Собирает книгу Excel ОМиП из трёх листов и возвращает байты и имя файла."""
    submitted_pairs, scope_label = _select_submitted_units(db, scope, target_id, duty_date)
    if scope == "psch" and not submitted_pairs:
        raise ValueError("Строевая записка для этой ПСЧ за выбранные сутки ещё не подана.")

    submitted_pairs.sort(key=_part_order)
    cur_date = get_current_duty_date()
    now_msk = get_now_msk()

    wb = openpyxl.Workbook()
    ws_tech = wb.active
    assert ws_tech is not None
    ws_tech.title = "Техника"
    ws_main = wb.create_sheet("Строевая записка")
    ws_sum = wb.create_sheet("Сводка по технике")

    fleets_cache = _build_tech_sheet(ws_tech, db, submitted_pairs, duty_date)
    summary_types, last_main_row = _build_main_sheet(
        ws_main, submitted_pairs, fleets_cache, duty_date, cur_date, now_msk
    )
    _build_summary_sheet(ws_sum, summary_types, last_main_row)

    buf = io.BytesIO()
    save_workbook(wb, buf)
    filename = f"ОМиП_{scope_label}_{duty_date.strftime('%d.%m.%Y')}.xlsx"
    return buf.getvalue(), filename
