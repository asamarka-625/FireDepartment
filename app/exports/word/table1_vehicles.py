"""Таблица № 1 Word: пожарная техника (боевой расчёт, вспомогательная, резерв, ТО и ремонт)."""

from __future__ import annotations

from typing import Any

from docx.document import Document as DocxDocument
from docx.enum.table import WD_TABLE_ALIGNMENT

from app.domain.enums import (
    ACTIVE_COMBAT_STATUSES,
    RESERVE_STATUSES,
    VehicleCategory,
    VehicleStatus,
)
from app.domain.vehicles import is_ac_family
from app.exports.word.styles import (
    PschRenderData,
    distribute_widths,
    fill_cell,
    format_combat_cell,
    set_cell_borders,
    set_cell_width,
    set_row_props,
    set_table_fixed,
)


def pd_unit_code(pd: PschRenderData) -> str:
    """Возвращает замороженный код ПСЧ из записки или текущий код из справочника."""
    return pd.report.unit_code if (pd.report and pd.report.unit_code) else pd.unit.code


def collect_columns_for_section(
    vt_order: dict[str, int], psch_datas: list[PschRenderData]
) -> dict[str, Any]:
    """Собирает динамические колонки техники строго по short_label без слияния."""
    has_ac = False
    max_ac_order = 0
    has_ac_unnumbered = False
    has_anr = False
    other_main_codes: set[str] = set()
    special_codes: set[str] = set()
    aux_codes: set[str] = set()

    for pd in psch_datas:
        for r in pd.working:
            if (
                r.category == VehicleCategory.MAIN
                and is_ac_family(r.family_code, r.short_label)
                and r.effective_dispatch_order is None
                and r.status in ACTIVE_COMBAT_STATUSES
            ):
                has_ac_unnumbered = True
        for r in pd.working + pd.outgoing:
            if r.category == VehicleCategory.MAIN:
                if is_ac_family(r.family_code, r.short_label):
                    has_ac = True
                    if r.effective_dispatch_order and r.effective_dispatch_order > max_ac_order:
                        max_ac_order = r.effective_dispatch_order
                elif r.short_label == "АНР":
                    has_anr = True
                else:
                    other_main_codes.add(r.short_label)
            elif r.category == VehicleCategory.SPECIAL:
                special_codes.add(r.short_label)
            elif r.category == VehicleCategory.AUXILIARY:
                aux_codes.add(r.short_label)

    ac_cols_count = max(2, max_ac_order) if has_ac else 0
    main_slots: list[tuple[str, int | None]] = [("АЦ", i) for i in range(1, ac_cols_count + 1)]
    if has_ac_unnumbered:
        main_slots.append(("АЦ", None))
    if has_anr:
        main_slots.append(("АНР", None))
    other_main_slots = sorted(other_main_codes, key=lambda c: (vt_order.get(c, 999), c))
    for code in other_main_slots:
        main_slots.append((code, None))

    special_slots = sorted(special_codes, key=lambda c: (vt_order.get(c, 999), c))
    aux_slots = sorted(aux_codes, key=lambda c: (vt_order.get(c, 999), c))

    reserve_codes: list[str] = []
    if has_ac:
        reserve_codes.append("АЦ")
    if has_anr:
        reserve_codes.append("АНР")
    reserve_codes.extend(other_main_slots)
    reserve_codes.extend(special_slots)
    reserve_codes.extend(aux_slots)

    show_moto = any(
        pd.table3 and (pd.table3.motopump_calc + pd.table3.motopump_res) > 0 for pd in psch_datas
    )
    show_task = any(pd.table3 and pd.table3.task_calc > 0 for pd in psch_datas)
    show_hydro = any(pd.table3 and pd.table3.hydro_calc > 0 for pd in psch_datas)

    return {
        "main_slots": main_slots,
        "special_slots": special_slots,
        "aux_slots": aux_slots,
        "reserve_codes": reserve_codes,
        "show_moto": show_moto,
        "show_task": show_task,
        "show_hydro": show_hydro,
    }


def render_table1_vehicles(
    doc: DocxDocument,
    psch_datas: list[PschRenderData],
    cols: dict[str, Any],
    base_pt: float,
    hdr_pt: float,
) -> None:
    """Рендерит Таблицу № 1 (пожарная техника)."""
    n_main = len(cols["main_slots"])
    n_spec = len(cols["special_slots"])
    n_aux = len(cols["aux_slots"])
    n_res = len(cols["reserve_codes"])
    n_combat = n_main + n_spec
    total_t1_cols = 1 + n_combat + n_aux + n_res + 3

    t1_weights = [1.1] + [1.2] * n_combat + [1.15] * n_aux + [0.85] * n_res + [0.85, 0.85, 2.3]
    t1_widths = distribute_widths(t1_weights)
    t1 = doc.add_table(rows=5 + len(psch_datas), cols=total_t1_cols)
    t1.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_fixed(t1, t1_widths)

    for r in range(5):
        set_row_props(t1.rows[r], cant_split=True, is_header=True)
    for rr in range(5 + len(psch_datas)):
        for cc in range(total_t1_cols):
            set_cell_width(t1.cell(rr, cc), t1_widths[cc])
            set_cell_borders(t1.cell(rr, cc))

    col_aux_start = 1 + n_combat
    col_res_start = col_aux_start + n_aux
    col_off_start = col_res_start + n_res

    t1.cell(0, 0).merge(t1.cell(4, 0))
    fill_cell(t1.cell(0, 0), "№\nПСЧ", size_pt=hdr_pt, bold=True)

    t1.cell(0, 1).merge(t1.cell(0, total_t1_cols - 1))
    fill_cell(t1.cell(0, 1), "Пожарная техника", size_pt=hdr_pt, bold=True)

    if n_combat > 0:
        t1.cell(1, 1).merge(t1.cell(1, 1 + n_combat - 1))
        fill_cell(t1.cell(1, 1), "Боевой расчет", size_pt=hdr_pt, bold=True)
    if n_aux > 0:
        t1.cell(1, col_aux_start).merge(t1.cell(2, col_res_start - 1))
        fill_cell(t1.cell(1, col_aux_start), "Вспом.", size_pt=hdr_pt, bold=True)
    if n_res > 0:
        t1.cell(1, col_res_start).merge(t1.cell(2, col_off_start - 1))
        fill_cell(t1.cell(1, col_res_start), "Резерв", size_pt=hdr_pt, bold=True)

    t1.cell(1, col_off_start).merge(t1.cell(2, total_t1_cols - 1))
    fill_cell(t1.cell(1, col_off_start), "Не в расчете", size_pt=hdr_pt, bold=True)

    if n_main > 0:
        t1.cell(2, 1).merge(t1.cell(2, n_main))
        fill_cell(t1.cell(2, 1), "Основная", size_pt=hdr_pt, bold=True)
    if n_spec > 0:
        t1.cell(2, 1 + n_main).merge(t1.cell(2, 1 + n_combat - 1))
        fill_cell(t1.cell(2, 1 + n_main), "Специальная", size_pt=hdr_pt, bold=True)

    c_idx = 1
    for code, _ord in cols["main_slots"]:
        t1.cell(3, c_idx).merge(t1.cell(4, c_idx))
        fill_cell(t1.cell(3, c_idx), code, size_pt=hdr_pt, bold=True)
        c_idx += 1
    for code in cols["special_slots"]:
        t1.cell(3, c_idx).merge(t1.cell(4, c_idx))
        fill_cell(t1.cell(3, c_idx), code, size_pt=hdr_pt, bold=True)
        c_idx += 1
    for code in cols["aux_slots"]:
        t1.cell(3, c_idx).merge(t1.cell(4, c_idx))
        fill_cell(t1.cell(3, c_idx), code, size_pt=hdr_pt, bold=True)
        c_idx += 1
    for code in cols["reserve_codes"]:
        t1.cell(3, c_idx).merge(t1.cell(4, c_idx))
        fill_cell(t1.cell(3, c_idx), code, size_pt=hdr_pt, bold=True)
        c_idx += 1

    t1.cell(3, col_off_start).merge(t1.cell(3, col_off_start + 1))
    fill_cell(t1.cell(3, col_off_start), "ТО", size_pt=hdr_pt, bold=True)
    fill_cell(t1.cell(4, col_off_start), "1", size_pt=hdr_pt, bold=True)
    fill_cell(t1.cell(4, col_off_start + 1), "2", size_pt=hdr_pt, bold=True)
    t1.cell(3, col_off_start + 2).merge(t1.cell(4, col_off_start + 2))
    fill_cell(t1.cell(3, col_off_start + 2), "Ремонт", size_pt=hdr_pt, bold=True)

    for idx_r, pd in enumerate(psch_datas):
        rr = 5 + idx_r
        set_row_props(t1.rows[rr], cant_split=True)
        fill_cell(t1.cell(rr, 0), pd_unit_code(pd), size_pt=base_pt, bold=True)
        if not pd.report or not pd.report.is_submitted:
            t1.cell(rr, 1).merge(t1.cell(rr, total_t1_cols - 1))
            fill_cell(t1.cell(rr, 1), "сведения не поданы", size_pt=base_pt)
            continue

        ci = 1
        for code, order_num in cols["main_slots"]:
            if code == "АЦ" and order_num is not None:
                matched = [
                    r
                    for r in pd.working
                    if is_ac_family(r.family_code, r.short_label)
                    and r.effective_dispatch_order == order_num
                ] + [
                    r
                    for r in pd.outgoing
                    if is_ac_family(r.family_code, r.short_label) and r.dispatch_order == order_num
                ]
            elif code == "АЦ" and order_num is None:
                matched = [
                    r
                    for r in pd.working
                    if is_ac_family(r.family_code, r.short_label)
                    and r.effective_dispatch_order is None
                    and r.status in ACTIVE_COMBAT_STATUSES
                ]
            else:
                matched = [r for r in pd.working if r.short_label == code] + [
                    r for r in pd.outgoing if r.short_label == code
                ]
            fill_cell(t1.cell(rr, ci), format_combat_cell(matched), size_pt=base_pt)
            ci += 1

        for code in cols["special_slots"]:
            matched = [r for r in pd.working if r.short_label == code] + [
                r for r in pd.outgoing if r.short_label == code
            ]
            fill_cell(t1.cell(rr, ci), format_combat_cell(matched), size_pt=base_pt)
            ci += 1

        for code in cols["aux_slots"]:
            cnt = sum(
                1
                for r in pd.working
                if r.short_label == code and r.status in ACTIVE_COMBAT_STATUSES
            )
            fill_cell(t1.cell(rr, ci), str(cnt) if cnt > 0 else "-", size_pt=base_pt)
            ci += 1

        for code in cols["reserve_codes"]:
            if code == "АЦ":
                cnt = sum(
                    1
                    for r in pd.working
                    if is_ac_family(r.family_code, r.short_label) and r.status in RESERVE_STATUSES
                )
            else:
                cnt = sum(
                    1 for r in pd.working if r.short_label == code and r.status in RESERVE_STATUSES
                )
            fill_cell(t1.cell(rr, ci), str(cnt) if cnt > 0 else "-", size_pt=base_pt)
            ci += 1

        to1_list = [
            r.short_label
            for r in pd.working
            if r.status == VehicleStatus.TO_1 and r.category != VehicleCategory.OTHER
        ]
        to2_list = [
            r.short_label
            for r in pd.working
            if r.status == VehicleStatus.TO_2 and r.category != VehicleCategory.OTHER
        ]
        rem_list = [
            r.short_label
            for r in pd.working
            if r.status == VehicleStatus.REPAIR and r.category != VehicleCategory.OTHER
        ]
        fill_cell(
            t1.cell(rr, col_off_start),
            ", ".join(to1_list) if to1_list else "-",
            size_pt=base_pt,
        )
        fill_cell(
            t1.cell(rr, col_off_start + 1),
            ", ".join(to2_list) if to2_list else "-",
            size_pt=base_pt,
        )
        fill_cell(
            t1.cell(rr, col_off_start + 2),
            ", ".join(rem_list) if rem_list else "-",
            size_pt=base_pt,
        )
