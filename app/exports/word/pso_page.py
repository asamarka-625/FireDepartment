"""Рендер страницы ПСО или отдельной ПСЧ (шапка, Раздел № 1 с тремя таблицами, Раздел № 2 и подписи)."""

from __future__ import annotations

import datetime as dt

from docx.document import Document as DocxDocument
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

from app.domain.duty import day_of_year, format_date_genitive_ru
from app.exports.word.styles import (
    CONTENT_W_DXA,
    PschRenderData,
    add_paragraph_styled,
    set_cell_borders,
    set_cell_margins,
    set_table_fixed,
)
from app.exports.word.table1_vehicles import (
    collect_columns_for_section,
    render_table1_vehicles,
)
from app.exports.word.table2_personnel import render_table2_staff
from app.exports.word.table3_equipment import render_table3_equipment
from app.models import PsoDailyMeta, Unit


def _render_approver_and_title(
    doc: DocxDocument,
    pso: Unit,
    psch_datas: list[PschRenderData],
    pso_meta: PsoDailyMeta | None,
    duty_date: dt.date,
    is_single_psch: bool,
) -> str:
    approver_tbl = doc.add_table(rows=1, cols=2)
    approver_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_fixed(approver_tbl, [9200, CONTENT_W_DXA - 9200])
    c_left = approver_tbl.cell(0, 0)
    c_right = approver_tbl.cell(0, 1)
    set_cell_borders(c_left, none=True)
    set_cell_borders(c_right, none=True)
    set_cell_margins(c_left, 0, 0, 0, 0)
    set_cell_margins(c_right, 0, 0, 0, 0)

    pso_short = pso_meta.pso_short_name if pso_meta and pso_meta.pso_short_name else pso.short_name
    if is_single_psch:
        pd0 = psch_datas[0]
        r0 = pd0.report
        app_title = r0.approver_title if r0 else pd0.unit.approver_title
        app_fio = r0.approver_fio if r0 else pd0.unit.approver_fio
        lines = [
            "УТВЕРЖДАЮ",
            app_title,
            pso_short,
            app_fio,
            f"«___»________________ {duty_date.year} г.",
        ]
    else:
        pso_app_title = (
            pso_meta.pso_approver_title
            if pso_meta and pso_meta.pso_approver_title
            else pso.approver_title
        )
        pso_app_fio = (
            pso_meta.pso_approver_fio
            if pso_meta and pso_meta.pso_approver_fio
            else pso.approver_fio
        )
        lines = [
            "УТВЕРЖДАЮ",
            pso_app_title,
            pso_app_fio,
            f"«___»________________ {duty_date.year} г.",
        ]

    p_r = c_right.paragraphs[0]
    p_r.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_r.paragraph_format.space_before = Pt(0)
    p_r.paragraph_format.space_after = Pt(0)
    p_r.paragraph_format.line_spacing = 1.05
    for idx_l, txt in enumerate(lines):
        if idx_l > 0:
            p_r.add_run("\n")
        run = p_r.add_run(txt)
        run.font.name = "Calibri"
        run.font.size = Pt(9.5)
        run.bold = idx_l == 0

    submitted_pds = [pd for pd in psch_datas if pd.report is not None and pd.report.is_submitted]
    submitted_reports = [pd.report for pd in submitted_pds if pd.report is not None]
    head_report = None
    if not is_single_psch:
        sign_psch_id = (pso_meta.sign_psch_id if pso_meta else None) or pso.head_psch_id
        if sign_psch_id is not None:
            head_pd = next((pd for pd in submitted_pds if pd.unit.id == sign_psch_id), None)
            if head_pd is not None:
                head_report = head_pd.report
    rep_ref = (
        head_report
        or next((r for r in submitted_reports if r.use_extended_fields), None)
        or next(iter(submitted_reports), None)
        or next(
            (
                pd.report
                for pd in psch_datas
                if pd.report is not None and pd.report.use_extended_fields
            ),
            None,
        )
    )
    time_lbl = rep_ref.report_time_label if rep_ref else "09:00"
    rep_num = rep_ref.report_number if rep_ref else day_of_year(duty_date)

    add_paragraph_styled(
        doc,
        "СТРОЕВАЯ ЗАПИСКА",
        size_pt=10.5,
        bold=True,
        align=WD_ALIGN_PARAGRAPH.CENTER,
        space_before=1,
        space_after=0,
    )
    add_paragraph_styled(
        doc,
        f"{pso_short} на {time_lbl} часов {format_date_genitive_ru(duty_date)} года № {rep_num}",
        size_pt=10.0,
        bold=True,
        align=WD_ALIGN_PARAGRAPH.CENTER,
        space_before=0,
        space_after=1,
    )
    add_paragraph_styled(
        doc,
        "Раздел №1. Наличие личного состава, пожарной и аварийно-спасательной техники и огнетушащих веществ:",
        size_pt=9.0,
        bold=True,
        align=WD_ALIGN_PARAGRAPH.LEFT,
        space_before=1,
        space_after=2,
    )
    return pso_short


def _format_guard_chief_signature(unit_short: str, c_fio: str) -> str:
    """Форматирует должность и фамилию руководителя караула без дублирования НК/КО."""
    upper_c = c_fio.upper()
    if upper_c.startswith("КО "):
        return f"КО {unit_short} {c_fio[3:].strip()}"
    if upper_c.startswith("НК "):
        return f"НК {unit_short} {c_fio[3:].strip()}"
    return f"НК {unit_short} {c_fio}"


def _render_section2_and_signatures(
    doc: DocxDocument,
    pso: Unit,
    psch_datas: list[PschRenderData],
    pso_meta: PsoDailyMeta | None,
    is_single_psch: bool,
) -> None:
    pso_app_title = (
        pso_meta.pso_approver_title
        if pso_meta and pso_meta.pso_approver_title
        else pso.approver_title
    )
    pso_app_fio = (
        pso_meta.pso_approver_fio if pso_meta and pso_meta.pso_approver_fio else pso.approver_fio
    )
    resp_officer = (
        pso_meta.responsible_officer if pso_meta else f"{pso_app_title} {pso_app_fio}".strip()
    )
    resp_officer_fmt = ", ".join(
        line.strip() for line in (resp_officer or "").splitlines() if line.strip()
    )

    if is_single_psch:
        pd0 = psch_datas[0]
        r0 = pd0.report
        if r0 and r0.responsible_officer is not None:
            resp_officer_fmt = ", ".join(
                line.strip() for line in r0.responsible_officer.splitlines() if line.strip()
            )
        u0_short = r0.unit_short_name if r0 and r0.unit_short_name else pd0.unit.short_name
        g_lbl = f"{r0.guard_number} караула " if (r0 and r0.use_extended_fields) else ""
        d_fio = (r0.dispatcher_fio if r0 else "") or "-"
        c_fio = (r0.guard_chief_fio if r0 else "") or "-"
        disp_parts = [d.strip() for d in d_fio.split("/") if d.strip()] or ["-"]
        disp_sigs = "  ".join(f"{dp} _______________" for dp in disp_parts)
        chief_role = _format_guard_chief_signature(u0_short, c_fio)
        add_paragraph_styled(
            doc,
            f"Раздел №2. Сведения об ответственных дежурных по отряду: {resp_officer_fmt}",
            size_pt=9.0,
            bold=True,
            space_before=3,
            space_after=2,
        )
        add_paragraph_styled(
            doc,
            f"Диспетчер {g_lbl}{u0_short} {disp_sigs}   {chief_role} __________________",
            size_pt=9.0,
            bold=True,
            space_before=0,
            space_after=0,
        )
        return

    od_pus = pso_meta.od_pus if pso_meta else "ОД ПУС"
    add_paragraph_styled(
        doc,
        f"Раздел №2. Сведения об ответственных дежурных по отряду: {resp_officer_fmt}      {od_pus}",
        size_pt=9.0,
        bold=True,
        space_before=3,
        space_after=2,
    )
    sign_psch_id = (pso_meta.sign_psch_id if pso_meta else None) or pso.head_psch_id
    submitted_pds = [pd for pd in psch_datas if pd.report is not None and pd.report.is_submitted]
    head_pd = (
        next((pd for pd in submitted_pds if pd.unit.id == sign_psch_id), None)
        if sign_psch_id is not None
        else (submitted_pds[0] if submitted_pds else None)
    )
    if head_pd is None:
        head_unit = next((pd.unit for pd in psch_datas if pd.unit.id == sign_psch_id), None)
        h_label = head_unit.short_name if head_unit else "головная ПСЧ"
        add_paragraph_styled(
            doc,
            f"Подписи: сведения {h_label} не поданы   ______________________",
            size_pt=8.8,
            bold=True,
            space_before=0,
            space_after=0,
        )
        return

    hr = head_pd.report
    h_short = hr.unit_short_name if hr and hr.unit_short_name else head_pd.unit.short_name
    g_lbl = f"{hr.guard_number} караула " if (hr and hr.use_extended_fields) else ""
    d_fio = (hr.dispatcher_fio if hr else "") or "-"
    c_fio = (hr.guard_chief_fio if hr else "") or "-"
    ch_title = (
        hr.chief_title if hr and hr.chief_title else head_pd.unit.chief_title
    ) or f"НЧ {h_short}"
    ch_fio = (hr.chief_fio if hr and hr.chief_fio else head_pd.unit.chief_fio) or "-"
    disp_parts = [d.strip() for d in d_fio.split("/") if d.strip()] or ["-"]
    disp_sigs = "  ".join(f"{dp} ___________" for dp in disp_parts)
    chief_role = _format_guard_chief_signature(h_short, c_fio)
    add_paragraph_styled(
        doc,
        f"Диспетчер {g_lbl}{h_short} {disp_sigs}   {chief_role} ___________   {ch_title} {ch_fio}",
        size_pt=8.8,
        bold=True,
        space_before=0,
        space_after=0,
    )


def render_pso_or_psch_page(
    doc: DocxDocument,
    vt_order: dict[str, int],
    pso: Unit,
    psch_datas: list[PschRenderData],
    pso_meta: PsoDailyMeta | None,
    duty_date: dt.date,
    is_single_psch: bool,
) -> None:
    """Рендерит полный альбомный лист строевой записки ПСО или одной ПСЧ."""
    if not psch_datas:
        raise ValueError("В выбранном ПСО нет ПСЧ для формирования документа.")
    cols = collect_columns_for_section(vt_order, psch_datas)
    total_t1_cols = (
        1
        + len(cols["main_slots"])
        + len(cols["special_slots"])
        + len(cols["aux_slots"])
        + len(cols["reserve_codes"])
        + 3
    )
    total_t2_cols = 1 + 7 + len(cols["main_slots"]) + len(cols["special_slots"]) + 8
    base_pt = 8.5 if is_single_psch else (7.5 if max(total_t1_cols, total_t2_cols) <= 25 else 7.0)
    hdr_pt = base_pt - 0.5

    _render_approver_and_title(doc, pso, psch_datas, pso_meta, duty_date, is_single_psch)
    render_table1_vehicles(doc, psch_datas, cols, base_pt, hdr_pt)
    add_paragraph_styled(doc, "", size_pt=3.0, space_before=0, space_after=1)
    render_table2_staff(doc, psch_datas, cols, base_pt, hdr_pt)
    add_paragraph_styled(doc, "", size_pt=3.0, space_before=0, space_after=1)
    render_table3_equipment(doc, psch_datas, cols, base_pt, hdr_pt, is_single_psch)
    _render_section2_and_signatures(doc, pso, psch_datas, pso_meta, is_single_psch)
