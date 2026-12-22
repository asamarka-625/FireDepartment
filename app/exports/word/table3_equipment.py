"""Таблица № 3 Word: СИЗОД, мотопомпы, ГАСИ, защитные костюмы, ПО и фамилии караула."""

from __future__ import annotations

from typing import Any

from docx.document import Document as DocxDocument
from docx.enum.table import WD_TABLE_ALIGNMENT

from app.exports.word.styles import (
    PschRenderData,
    distribute_widths,
    fill_cell,
    set_cell_borders,
    set_cell_width,
    set_row_props,
    set_table_fixed,
)
from app.exports.word.table1_vehicles import pd_unit_code


def render_table3_equipment(
    doc: DocxDocument,
    psch_datas: list[PschRenderData],
    cols: dict[str, Any],
    base_pt: float,
    hdr_pt: float,
    is_single_psch: bool,
) -> None:
    """Рендерит Таблицу № 3 (ПТВ, СИЗОД, пенообразователь, фамилии НК и диспетчера)."""
    suit_cols = ["Л-1"]
    if cols["show_task"]:
        suit_cols.append("ТАСК")
    suit_cols.append("ТОК")
    if cols["show_hydro"]:
        suit_cols.append("Гидрокост.")

    t3_weights = [1.0, 1.1, 1.1]
    if cols["show_moto"]:
        t3_weights.extend([1.0, 1.0])
    t3_weights.extend([1.0, 1.0])
    t3_weights.extend([1.0] * len(suit_cols))
    t3_weights.extend([1.6, 2.2, 2.5, 2.9])
    total_t3_cols = len(t3_weights)
    t3_widths = distribute_widths(t3_weights)

    t3 = doc.add_table(rows=2 + len(psch_datas), cols=total_t3_cols)
    t3.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_fixed(t3, t3_widths)

    for r in range(2):
        set_row_props(t3.rows[r], cant_split=True, is_header=True)
    for rr in range(2 + len(psch_datas)):
        for cc in range(total_t3_cols):
            set_cell_width(t3.cell(rr, cc), t3_widths[cc])
            set_cell_borders(t3.cell(rr, cc))

    t3.cell(0, 0).merge(t3.cell(1, 0))
    fill_cell(t3.cell(0, 0), "№\nПСЧ", size_pt=hdr_pt, bold=True)

    c_idx = 1
    t3.cell(0, c_idx).merge(t3.cell(0, c_idx + 1))
    fill_cell(t3.cell(0, c_idx), "СИЗОД", size_pt=hdr_pt, bold=True)
    fill_cell(t3.cell(1, c_idx), "Расчет", size_pt=hdr_pt, bold=True)
    fill_cell(t3.cell(1, c_idx + 1), "Резерв", size_pt=hdr_pt, bold=True)
    c_idx += 2

    if cols["show_moto"]:
        t3.cell(0, c_idx).merge(t3.cell(0, c_idx + 1))
        fill_cell(t3.cell(0, c_idx), "Мотопомпа", size_pt=hdr_pt, bold=True)
        fill_cell(t3.cell(1, c_idx), "Расчет", size_pt=hdr_pt, bold=True)
        fill_cell(t3.cell(1, c_idx + 1), "Резерв", size_pt=hdr_pt, bold=True)
        c_idx += 2

    t3.cell(0, c_idx).merge(t3.cell(0, c_idx + 1))
    fill_cell(t3.cell(0, c_idx), "ГАСИ", size_pt=hdr_pt, bold=True)
    fill_cell(t3.cell(1, c_idx), "Расчет", size_pt=hdr_pt, bold=True)
    fill_cell(t3.cell(1, c_idx + 1), "Резерв", size_pt=hdr_pt, bold=True)
    c_idx += 2

    t3.cell(0, c_idx).merge(t3.cell(0, c_idx + len(suit_cols) - 1))
    fill_cell(t3.cell(0, c_idx), "Защитные костюмы", size_pt=hdr_pt, bold=True)
    for sc in suit_cols:
        fill_cell(t3.cell(1, c_idx), sc, size_pt=hdr_pt, bold=True)
        c_idx += 1

    t3.cell(0, c_idx).merge(t3.cell(0, c_idx + 1))
    fill_cell(t3.cell(0, c_idx), "Количество пенообразователя", size_pt=hdr_pt, bold=True)
    fill_cell(t3.cell(1, c_idx), "Расчет", size_pt=hdr_pt, bold=True)
    fill_cell(t3.cell(1, c_idx + 1), "Резерв", size_pt=hdr_pt, bold=True)
    c_idx += 2

    t3.cell(0, c_idx).merge(t3.cell(0, c_idx + 1))
    fill_cell(t3.cell(0, c_idx), "Фамилия И.О.", size_pt=hdr_pt, bold=True)
    fill_cell(t3.cell(1, c_idx), "Начальник караула", size_pt=hdr_pt, bold=True)
    fill_cell(
        t3.cell(1, c_idx + 1),
        "Диспетчер" if not is_single_psch else "Радиотелефонист",
        size_pt=hdr_pt,
        bold=True,
    )

    for idx_r, pd in enumerate(psch_datas):
        rr = 2 + idx_r
        set_row_props(t3.rows[rr], cant_split=True)
        fill_cell(t3.cell(rr, 0), pd_unit_code(pd), size_pt=base_pt, bold=True)
        if not pd.report or not pd.report.is_submitted or not pd.table3:
            t3.cell(rr, 1).merge(t3.cell(rr, total_t3_cols - 1))
            fill_cell(t3.cell(rr, 1), "сведения не поданы", size_pt=base_pt)
            continue

        t3d = pd.table3
        row_vals = [t3d.sizod_calc_str, t3d.sizod_res_str]
        if cols["show_moto"]:
            row_vals.extend([t3d.motopump_calc_str, t3d.motopump_res_str])
        row_vals.extend([t3d.gasi_calc_str, t3d.gasi_res_str])
        row_vals.append(t3d.l1_str)
        if cols["show_task"]:
            row_vals.append(t3d.task_str)
        row_vals.append(t3d.tok_str)
        if cols["show_hydro"]:
            row_vals.append(t3d.hydro_str)
        row_vals.extend([t3d.foam_calc_str, t3d.foam_res_str])
        row_vals.extend([pd.report.guard_chief_fio or "-", pd.report.dispatcher_fio or "-"])
        for ci, val in enumerate(row_vals, start=1):
            fill_cell(t3.cell(rr, ci), val, size_pt=base_pt)
