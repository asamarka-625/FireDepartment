"""Рендер сводного первого листа гарнизона в Word (.docx)."""

from __future__ import annotations

import datetime as dt
from typing import Any

from docx.document import Document as DocxDocument
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH

from app.domain.duty import day_of_year, format_date_genitive_ru
from app.domain.enums import ACTIVE_COMBAT_STATUSES, FIRE_CATEGORIES, RESERVE_STATUSES
from app.domain.equipment import compute_equipment_totals
from app.domain.personnel import effective_staff_present
from app.domain.vehicles import sum_combat_crew_and_gdzs
from app.exports.word.styles import (
    PschRenderData,
    add_paragraph_styled,
    distribute_widths,
    fill_cell,
    set_cell_borders,
    set_cell_width,
    set_row_props,
    set_table_fixed,
)
from app.models import GarrisonSettings, Unit


def render_garrison_summary_page(
    doc: DocxDocument,
    garrison: GarrisonSettings,
    pso_sections: list[tuple[Unit, list[PschRenderData]]],
    duty_date: dt.date,
    pso_names: dict[int, str],
) -> None:
    """Рендерит титульный сводный лист гарнизона (таблица ЛС/техники + таблица оснащения)."""
    add_paragraph_styled(
        doc,
        "УТВЕРЖДАЮ",
        size_pt=9.5,
        bold=True,
        align=WD_ALIGN_PARAGRAPH.RIGHT,
        space_before=0,
        space_after=0,
    )
    add_paragraph_styled(
        doc,
        f"{garrison.approver_title}   {garrison.approver_fio}",
        size_pt=9.5,
        align=WD_ALIGN_PARAGRAPH.RIGHT,
        space_before=0,
        space_after=1,
    )
    add_paragraph_styled(
        doc,
        f"СВОДНАЯ СТРОЕВАЯ ЗАПИСКА ГАРНИЗОНА № {day_of_year(duty_date)}",
        size_pt=11.0,
        bold=True,
        align=WD_ALIGN_PARAGRAPH.CENTER,
        space_before=1,
        space_after=1,
    )
    add_paragraph_styled(
        doc,
        f"{garrison.title} на 09:00 часов {format_date_genitive_ru(duty_date)} года",
        size_pt=9.5,
        bold=True,
        align=WD_ALIGN_PARAGRAPH.CENTER,
        space_before=0,
        space_after=4,
    )

    headers = [
        "Пожарно-спасательный отряд",
        "ПСЧ (подано / всего)",
        "По штату",
        "По списку",
        "На лицо (факт)",
        "В боевом расчёте",
        "ГДЗС",
        "Техника в расчёте",
        "Техника в резерве",
        "Не в расчёте (ТО/Рем)",
    ]
    widths = distribute_widths([3.2, 1.4, 1.0, 1.0, 1.1, 1.1, 0.9, 1.2, 1.2, 1.4])
    tbl = doc.add_table(rows=2 + len(pso_sections), cols=len(headers))
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_fixed(tbl, widths)

    cell_margins = (12, 12, 18, 18)
    set_row_props(tbl.rows[0], cant_split=True, is_header=True)
    for ci, h in enumerate(headers):
        set_cell_width(tbl.cell(0, ci), widths[ci])
        set_cell_borders(tbl.cell(0, ci))
        fill_cell(tbl.cell(0, ci), h, size_pt=8.0, bold=True, margins=cell_margins)

    totals = [0] * 10
    for idx_s, (pso, pds) in enumerate(pso_sections, start=1):
        set_row_props(tbl.rows[idx_s], cant_split=True)
        for ci in range(len(headers)):
            set_cell_width(tbl.cell(idx_s, ci), widths[ci])
            set_cell_borders(tbl.cell(idx_s, ci))

        sub_pds = [pd for pd in pds if pd.report and pd.report.is_submitted]
        sub_c = len(sub_pds)
        tot_c = len(pds)
        auth = sum(pd.report.staff_authorized for pd in sub_pds if pd.report)
        listed = sum(pd.report.staff_listed for pd in sub_pds if pd.report)
        fact = sum(effective_staff_present(pd.report) for pd in sub_pds if pd.report)
        combat = sum(sum_combat_crew_and_gdzs(pd.working)[0] for pd in sub_pds)
        gdzs = sum(sum_combat_crew_and_gdzs(pd.working)[1] for pd in sub_pds)
        v_on = sum(
            1
            for pd in sub_pds
            for r in pd.working
            if r.status in ACTIVE_COMBAT_STATUSES and r.category in FIRE_CATEGORIES
        )
        v_res = sum(
            1
            for pd in sub_pds
            for r in pd.working
            if r.status in RESERVE_STATUSES and r.category in FIRE_CATEGORIES
        )
        v_off = sum(
            1
            for pd in sub_pds
            for r in pd.working
            if r.status not in RESERVE_STATUSES
            and r.status not in ACTIVE_COMBAT_STATUSES
            and r.category in FIRE_CATEGORIES
        )

        row_vals = [
            pso_names.get(pso.id) or pso.short_name,
            f"{sub_c} / {tot_c}",
            str(auth),
            str(listed),
            str(fact),
            str(combat),
            str(gdzs),
            str(v_on),
            str(v_res),
            str(v_off),
        ]
        for ci, val in enumerate(row_vals):
            fill_cell(
                tbl.cell(idx_s, ci),
                val,
                size_pt=8.0,
                align=WD_ALIGN_PARAGRAPH.LEFT if ci == 0 else WD_ALIGN_PARAGRAPH.CENTER,
                margins=cell_margins,
            )

        for k, v in enumerate([sub_c, tot_c, auth, listed, fact, combat, gdzs, v_on, v_res, v_off]):
            totals[k] += v

    tot_row_idx = 1 + len(pso_sections)
    set_row_props(tbl.rows[tot_row_idx], cant_split=True)
    for ci in range(len(headers)):
        set_cell_width(tbl.cell(tot_row_idx, ci), widths[ci])
        set_cell_borders(tbl.cell(tot_row_idx, ci))
    tot_vals = [
        "ИТОГО ПО ГАРНИЗОНУ",
        f"{totals[0]} / {totals[1]}",
        str(totals[2]),
        str(totals[3]),
        str(totals[4]),
        str(totals[5]),
        str(totals[6]),
        str(totals[7]),
        str(totals[8]),
        str(totals[9]),
    ]
    for ci, val in enumerate(tot_vals):
        fill_cell(
            tbl.cell(tot_row_idx, ci),
            val,
            size_pt=8.0,
            bold=True,
            align=WD_ALIGN_PARAGRAPH.LEFT if ci == 0 else WD_ALIGN_PARAGRAPH.CENTER,
            margins=cell_margins,
        )
    add_paragraph_styled(
        doc,
        "Примечание: в графах техники указаны основная и специальная техника (без вспомогательной — АШ и ОМ).",
        size_pt=7.5,
        align=WD_ALIGN_PARAGRAPH.LEFT,
        space_before=2,
        space_after=4,
    )

    # Таблица 2 — Сводка оснащения, пены и защитных костюмов
    stat_keys = (
        "foam_br",
        "foam_res",
        "foam_stock",
        "foam_total",
        "sizod_air_br",
        "sizod_air_res",
        "sizod_ox_br",
        "sizod_ox_res",
        "gasi_br",
        "gasi_res",
        "moto_br",
        "moto_res",
        "l1",
        "task",
        "tok",
        "hydro",
    )
    equip_rows = []
    gar_tot: dict[str, Any] = {
        "name": "ИТОГО ПО ГАРНИЗОНУ",
        "sub": 0,
        "ext_sub": 0,
        **{k: 0 for k in stat_keys},
    }
    for pso, pds in pso_sections:
        sub_pds = [pd for pd in pds if pd.report and pd.report.is_submitted]
        ext_pds = [pd for pd in sub_pds if pd.report and pd.report.use_extended_fields]
        st: dict[str, Any] = {
            "name": pso_names.get(pso.id) or pso.short_name,
            "ext_sub": len(ext_pds),
            **{k: 0 for k in stat_keys},
        }
        for pd in ext_pds:
            eq = compute_equipment_totals(pd.report, pd.working)
            st["foam_br"] += eq.foam_calc
            st["foam_res"] += eq.foam_res
            st["foam_stock"] += eq.foam_stock
            st["sizod_air_br"] += eq.sizod_air_calc
            st["sizod_air_res"] += eq.sizod_air_res
            st["sizod_ox_br"] += eq.sizod_ox_calc
            st["sizod_ox_res"] += eq.sizod_ox_res
            st["gasi_br"] += eq.gasi_calc
            st["gasi_res"] += eq.gasi_res
            st["moto_br"] += eq.motopump_calc
            st["moto_res"] += eq.motopump_res
            st["l1"] += eq.l1_calc
            st["task"] += eq.task_calc
            st["tok"] += eq.tok_calc
            st["hydro"] += eq.hydro_calc
        st["foam_total"] = st["foam_br"] + st["foam_res"] + st["foam_stock"]
        equip_rows.append(st)
        gar_tot["sub"] += len(sub_pds)
        gar_tot["ext_sub"] += st["ext_sub"]
        for stat_key in stat_keys:
            gar_tot[stat_key] += st[stat_key]

    show_ox = (gar_tot["sizod_ox_br"] + gar_tot["sizod_ox_res"]) > 0
    show_moto = (gar_tot["moto_br"] + gar_tot["moto_res"]) > 0
    show_task = gar_tot["task"] > 0
    show_hydro = gar_tot["hydro"] > 0

    add_paragraph_styled(
        doc,
        f"Оснащение, пенообразователь и защитные костюмы (доп. сведения заполнены: {gar_tot['ext_sub']} из {gar_tot['sub']} подавших ПСЧ)",
        size_pt=9.0,
        bold=True,
        align=WD_ALIGN_PARAGRAPH.LEFT,
        space_before=3,
        space_after=2,
    )

    t2_cols: list[tuple[str, float]] = [
        ("Пожарно-спасательный отряд", 3.2),
        ("Пена в БР (л)", 1.05),
        ("Пена резерв (л)", 1.05),
        ("Пена на складе (л)", 1.1),
        ("Пена всего (л)", 1.1),
        ("СИЗОД возд. (БР / рез.)", 1.15),
    ]
    if show_ox:
        t2_cols.append(("СИЗОД кисл. (БР / рез.)", 1.15))
    t2_cols.append(("ГАСИ (БР / рез.)", 1.05))
    if show_moto:
        t2_cols.append(("Мотопомпы (БР / рез.)", 1.15))
    t2_cols.append(("Л-1", 0.75))
    if show_task:
        t2_cols.append(("ТАСК", 0.75))
    t2_cols.append(("ТОК", 0.75))
    if show_hydro:
        t2_cols.append(("Гидрокост.", 0.85))

    t2_widths = distribute_widths([w for _, w in t2_cols])
    tbl2 = doc.add_table(rows=2 + len(equip_rows), cols=len(t2_cols))
    tbl2.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_fixed(tbl2, t2_widths)

    set_row_props(tbl2.rows[0], cant_split=True, is_header=True)
    for ci, (hdr_txt, _) in enumerate(t2_cols):
        set_cell_width(tbl2.cell(0, ci), t2_widths[ci])
        set_cell_borders(tbl2.cell(0, ci))
        fill_cell(tbl2.cell(0, ci), hdr_txt, size_pt=8.0, bold=True, margins=cell_margins)

    def _fmt_liters(val: int, is_total: bool) -> str:
        if not is_total and val <= 0:
            return ""
        return f"{val:,}".replace(",", " ")

    def _fmt_pair(br: int, res: int, is_total: bool) -> str:
        if not is_total and (br + res) <= 0:
            return ""
        return f"{br} / {res}"

    def _fmt_single(val: int, is_total: bool) -> str:
        if not is_total and val <= 0:
            return ""
        return str(val)

    def _format_equip_row(st: dict[str, Any], is_total: bool) -> list[str]:
        if not is_total and st["ext_sub"] == 0:
            return [st["name"], *([""] * (len(t2_cols) - 1))]
        vals = [
            st["name"],
            _fmt_liters(st["foam_br"], is_total),
            _fmt_liters(st["foam_res"], is_total),
            _fmt_liters(st["foam_stock"], is_total),
            _fmt_liters(st["foam_total"], is_total),
            _fmt_pair(st["sizod_air_br"], st["sizod_air_res"], is_total),
        ]
        if show_ox:
            vals.append(_fmt_pair(st["sizod_ox_br"], st["sizod_ox_res"], is_total))
        vals.append(_fmt_pair(st["gasi_br"], st["gasi_res"], is_total))
        if show_moto:
            vals.append(_fmt_pair(st["moto_br"], st["moto_res"], is_total))
        vals.append(_fmt_single(st["l1"], is_total))
        if show_task:
            vals.append(_fmt_single(st["task"], is_total))
        vals.append(_fmt_single(st["tok"], is_total))
        if show_hydro:
            vals.append(_fmt_single(st["hydro"], is_total))
        return vals

    for idx_e, st in enumerate(equip_rows, start=1):
        set_row_props(tbl2.rows[idx_e], cant_split=True)
        for ci, val in enumerate(_format_equip_row(st, is_total=False)):
            set_cell_width(tbl2.cell(idx_e, ci), t2_widths[ci])
            set_cell_borders(tbl2.cell(idx_e, ci))
            fill_cell(
                tbl2.cell(idx_e, ci),
                val,
                size_pt=8.0,
                align=WD_ALIGN_PARAGRAPH.LEFT if ci == 0 else WD_ALIGN_PARAGRAPH.CENTER,
                margins=cell_margins,
            )

    tot2_idx = 1 + len(equip_rows)
    set_row_props(tbl2.rows[tot2_idx], cant_split=True)
    for ci, val in enumerate(_format_equip_row(gar_tot, is_total=True)):
        set_cell_width(tbl2.cell(tot2_idx, ci), t2_widths[ci])
        set_cell_borders(tbl2.cell(tot2_idx, ci))
        fill_cell(
            tbl2.cell(tot2_idx, ci),
            val,
            size_pt=8.0,
            bold=True,
            align=WD_ALIGN_PARAGRAPH.LEFT if ci == 0 else WD_ALIGN_PARAGRAPH.CENTER,
            margins=cell_margins,
        )

    add_paragraph_styled(
        doc,
        "Примечание: «Пена резерв» включает технику в резерве и на ТО-1; СИЗОД (расчёт и резерв) и защитные костюмы учтены по технике в боевом расчёте.",
        size_pt=7.5,
        align=WD_ALIGN_PARAGRAPH.LEFT,
        space_before=3,
        space_after=0,
    )
