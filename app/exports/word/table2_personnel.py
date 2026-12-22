"""Таблица № 2 Word: личный состав, боевой расчёт и отсутствующие."""

from __future__ import annotations

from typing import Any

from docx.document import Document as DocxDocument
from docx.enum.table import WD_TABLE_ALIGNMENT

from app.domain.enums import VehicleStatus
from app.domain.personnel import parse_nk
from app.domain.vehicles import is_ac_family, sum_combat_crew_and_gdzs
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


def _role_str(base: int, att: int) -> str:
    if base == 0 and att == 0:
        return "-"
    return f"{base}+{att}" if att > 0 else str(base)


def render_table2_staff(
    doc: DocxDocument,
    psch_datas: list[PschRenderData],
    cols: dict[str, Any],
    base_pt: float,
    hdr_pt: float,
) -> None:
    """Рендерит Таблицу № 2 (личный состав)."""
    t2_combat_slots: list[tuple[str, int | None]] = list(cols["main_slots"]) + [
        (c, None) for c in cols["special_slots"]
    ]
    n_t2_slots = len(t2_combat_slots)
    total_t2_cols = 1 + 7 + n_t2_slots + 4 + 4

    t2_weights = (
        [1.1]
        + [0.95, 0.95, 1.15, 1.0, 0.9, 0.9, 0.9]
        + [0.9] * n_t2_slots
        + [0.95, 0.85, 1.0, 1.1]
        + [0.85, 0.85, 0.85, 0.85]
    )
    t2_widths = distribute_widths(t2_weights)
    t2 = doc.add_table(rows=3 + len(psch_datas), cols=total_t2_cols)
    t2.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_fixed(t2, t2_widths)

    for r in range(3):
        set_row_props(
            t2.rows[r],
            cant_split=True,
            is_header=True,
            height_dxa=1220 if r == 2 else None,
        )
    for rr in range(3 + len(psch_datas)):
        for cc in range(total_t2_cols):
            set_cell_width(t2.cell(rr, cc), t2_widths[cc])
            set_cell_borders(t2.cell(rr, cc))

    t2.cell(0, 0).merge(t2.cell(2, 0))
    fill_cell(t2.cell(0, 0), "№\nПСЧ", size_pt=hdr_pt, bold=True)

    t2.cell(0, 1).merge(t2.cell(0, total_t2_cols - 1))
    fill_cell(t2.cell(0, 1), "Личный состав", size_pt=hdr_pt, bold=True)

    left_headers = [
        "По штату",
        "По списку",
        "На лицо",
        "НК",
        "Диспетчер",
        "ГДЗС",
        "Спасатели",
    ]
    for idx_h, h_txt in enumerate(left_headers, start=1):
        t2.cell(1, idx_h).merge(t2.cell(2, idx_h))
        fill_cell(t2.cell(1, idx_h), h_txt, size_pt=hdr_pt, bold=True, vertical=True)

    mid_start = 8
    mid_end = mid_start + n_t2_slots + 4 - 1
    t2.cell(1, mid_start).merge(t2.cell(1, mid_end))
    fill_cell(t2.cell(1, mid_start), "Боевой расчет", size_pt=hdr_pt, bold=True)

    abs_start = mid_end + 1
    t2.cell(1, abs_start).merge(t2.cell(1, total_t2_cols - 1))
    fill_cell(t2.cell(1, abs_start), "Отсутствует", size_pt=hdr_pt, bold=True)

    c_idx = mid_start
    for code, _ord in t2_combat_slots:
        fill_cell(t2.cell(2, c_idx), code, size_pt=hdr_pt, bold=True, vertical=True)
        c_idx += 1
    for role_lbl in ["Всего", "КО", "Водители", "Пожарные\n(стажеры)"]:
        fill_cell(t2.cell(2, c_idx), role_lbl, size_pt=hdr_pt, bold=True, vertical=True)
        c_idx += 1
    for abs_lbl in ["Отпуск", "По болезни", "Командировка", "Прочее"]:
        fill_cell(t2.cell(2, c_idx), abs_lbl, size_pt=hdr_pt, bold=True, vertical=True)
        c_idx += 1

    for idx_r, pd in enumerate(psch_datas):
        rr = 3 + idx_r
        set_row_props(t2.rows[rr], cant_split=True)
        fill_cell(t2.cell(rr, 0), pd_unit_code(pd), size_pt=base_pt, bold=True)
        if not pd.report or not pd.report.is_submitted:
            t2.cell(rr, 1).merge(t2.cell(rr, total_t2_cols - 1))
            fill_cell(t2.cell(rr, 1), "сведения не поданы", size_pt=base_pt)
            continue

        rep = pd.report
        use_ext = bool(rep.use_extended_fields)
        att_tot = rep.attached_total if use_ext else 0
        nalico = (
            f"{rep.staff_present_regular}+{att_tot}"
            if att_tot > 0
            else str(rep.staff_present_regular)
        )

        if not use_ext:
            nk_val = "-"
        else:
            count, label = parse_nk(rep.nk_status)
            if label:
                nk_val = label + (f"+{rep.attached_nk}" if rep.attached_nk else "")
            else:
                nk_val = _role_str(count, rep.attached_nk)

        combat_tot, gdzs_tot = sum_combat_crew_and_gdzs(pd.working)

        vals = [
            str(rep.staff_authorized) if rep.staff_authorized > 0 else "-",
            str(rep.staff_listed) if rep.staff_listed > 0 else "-",
            nalico,
            nk_val,
            _role_str(rep.dispatchers_count, rep.attached_disp) if use_ext else "-",
            str(gdzs_tot) if gdzs_tot > 0 else "-",
            "-",
        ]
        for code, order_num in t2_combat_slots:
            if code == "АЦ" and order_num is not None:
                c_sum = sum(
                    r.crew_count
                    for r in pd.working
                    if is_ac_family(r.family_code, r.short_label)
                    and r.effective_dispatch_order == order_num
                    and r.status == VehicleStatus.INCLUDED
                )
            elif code == "АЦ" and order_num is None:
                c_sum = sum(
                    r.crew_count
                    for r in pd.working
                    if is_ac_family(r.family_code, r.short_label)
                    and r.effective_dispatch_order is None
                    and r.status == VehicleStatus.INCLUDED
                )
            else:
                c_sum = sum(
                    r.crew_count
                    for r in pd.working
                    if r.short_label == code and r.status == VehicleStatus.INCLUDED
                )
            vals.append(str(c_sum) if c_sum > 0 else "-")

        if use_ext:
            use_combat = bool(getattr(rep, "use_combat_roles", False))
            ko_cell = (
                (str(rep.combat_ko_count) if rep.combat_ko_count > 0 else "-")
                if use_combat
                else _role_str(rep.ko_count, rep.attached_ko)
            )
            drv_cell = (
                (str(rep.combat_drivers_count) if rep.combat_drivers_count > 0 else "-")
                if use_combat
                else _role_str(rep.drivers_count, rep.attached_drivers)
            )
            ff_cell = (
                (str(rep.combat_firefighters_count) if rep.combat_firefighters_count > 0 else "-")
                if use_combat
                else _role_str(rep.firefighters_count, rep.attached_firefighters)
            )
            vals.extend(
                [
                    str(combat_tot) if combat_tot > 0 else "-",
                    ko_cell,
                    drv_cell,
                    ff_cell,
                    str(rep.absent_vacation) if rep.absent_vacation > 0 else "-",
                    str(rep.absent_sick) if rep.absent_sick > 0 else "-",
                    str(rep.absent_trip) if rep.absent_trip > 0 else "-",
                    str(rep.absent_other) if rep.absent_other > 0 else "-",
                ]
            )
        else:
            vals.extend(
                [str(combat_tot) if combat_tot > 0 else "-", "-", "-", "-", "-", "-", "-", "-"]
            )
        for ci, val in enumerate(vals, start=1):
            fill_cell(t2.cell(rr, ci), val, size_pt=base_pt)
