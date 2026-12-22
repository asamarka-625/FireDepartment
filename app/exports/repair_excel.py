"""Выгрузка обоих отчётов о ремонте в один файл Excel."""

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, PatternFill
from openpyxl.utils import get_column_letter

from app.domain.repairs import (
    AERIAL_HEADERS,
    AERIAL_TITLE,
    DETAIL_HEADERS,
    LOSS_OF_COVERAGE,
    SUMMARY_TITLE,
)
from app.exports.cells import save_workbook, set_formula_cell
from app.exports.report_excel import (
    FONT_BOLD,
    FONT_TITLE,
    TOTAL_FILL,
    append_header_row,
    append_styled_row,
    set_column_widths,
)

WARNING_FILL = PatternFill("solid", fgColor="FFF1CB")
TOTAL_NUMBER_FORMAT = '0;-0;"—"'


def _sheet_preamble(sheet, title, report):
    append_styled_row(sheet, [title])[0].font = FONT_TITLE
    append_styled_row(sheet, ["Дата среза", report["filters"].date])
    formed = report["formed"].replace(tzinfo=None)
    append_styled_row(sheet, ["Сформировано (МСК)", formed])[1].number_format = "dd.mm.yyyy hh:mm"
    append_styled_row(sheet, ["Фильтры", " · ".join(report["filter_labels"])])
    if report["archive_note"]:
        append_styled_row(sheet, [report["archive_note"]])
    if report.get("undated_repairs_excluded"):
        cnt = report["undated_repairs_excluded"]
        append_styled_row(
            sheet,
            [
                f"Примечание: {cnt} ед. техники в ремонте без даты постановки не включены из-за фильтра по длительности."
            ],
        )


def build_repair_excel(report):
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Сводный"
    _sheet_preamble(summary, SUMMARY_TITLE, report)
    types = report["visible_types"]
    n_types = len(types)
    header = append_header_row(
        summary, ["Подразделение", *(t["code"] for t in types), "Всего в ремонте"], height=30
    )
    set_column_widths(summary, [34, *([16] * n_types), 20])
    summary.freeze_panes = f"B{header + 1}"

    last_type_col = get_column_letter(1 + n_types) if n_types > 0 else None
    pso_row_indices: list[int] = []
    cur_pso_row: int | None = None
    cur_pso_data: dict | None = None
    cur_part_rows: list[int] = []

    def _stock_format(stock: int) -> str:
        return f'[>0]0" (из {stock})";;"—"' if stock else TOTAL_NUMBER_FORMAT

    def _flush_pso_formulas():
        if cur_pso_row is None or cur_pso_data is None:
            return
        if cur_part_rows:
            first_p, last_p = cur_part_rows[0], cur_part_rows[-1]
            for ci, counts in enumerate(cur_pso_data["cells"], start=2):
                col_let = get_column_letter(ci)
                c = set_formula_cell(
                    summary, cur_pso_row, ci, f"=SUM({col_let}{first_p}:{col_let}{last_p})"
                )
                c.number_format = _stock_format(counts["stock"])
        tot_cell = set_formula_cell(
            summary,
            cur_pso_row,
            2 + n_types,
            f"=SUM(B{cur_pso_row}:{last_type_col}{cur_pso_row})" if last_type_col else 0,
        )
        tot_cell.number_format = _stock_format(cur_pso_data["stock_total"])

    for row in report["summary"]:
        if row["level"] == "pso":
            _flush_pso_formulas()
            cells = append_styled_row(summary, [row["name"], *([0] * (n_types + 1))])
            for cell in cells:
                cell.font = FONT_BOLD
                cell.fill = TOTAL_FILL
            cur_pso_row = int(summary.max_row)
            cur_pso_data = row
            cur_part_rows = []
            pso_row_indices.append(cur_pso_row)
        elif row["level"] == "part":
            cells = append_styled_row(
                summary, [row["name"], *(c["count"] for c in row["cells"]), 0]
            )
            cells[0].alignment = Alignment(indent=1)
            r_idx = summary.max_row
            summary.row_dimensions[r_idx].outlineLevel = 1
            cur_part_rows.append(r_idx)
            for cell, counts in zip(cells[1:-1], row["cells"], strict=False):
                cell.number_format = _stock_format(counts["stock"])
            tot_cell = set_formula_cell(
                summary,
                r_idx,
                2 + n_types,
                f"=SUM(B{r_idx}:{last_type_col}{r_idx})" if last_type_col else 0,
            )
            tot_cell.number_format = _stock_format(row["stock_total"])
        else:
            _flush_pso_formulas()
            cur_pso_row = None
            cur_pso_data = None
            cur_part_rows = []
            cells = append_styled_row(summary, [row["name"], *([0] * (n_types + 1))])
            tot_r = summary.max_row
            for cell in cells:
                cell.font = FONT_BOLD
                cell.fill = TOTAL_FILL
            for ci, counts in enumerate(row["cells"], start=2):
                col_let = get_column_letter(ci)
                val = (
                    f"=SUM({','.join(f'{col_let}{pr}' for pr in pso_row_indices)})"
                    if pso_row_indices
                    else 0
                )
                c = set_formula_cell(summary, tot_r, ci, val)
                c.number_format = _stock_format(counts["stock"])
            tot_cell = set_formula_cell(
                summary,
                tot_r,
                2 + n_types,
                f"=SUM(B{tot_r}:{last_type_col}{tot_r})" if last_type_col else 0,
            )
            tot_cell.number_format = _stock_format(row["stock_total"])

    aerial = workbook.create_sheet(AERIAL_TITLE)
    _sheet_preamble(aerial, AERIAL_TITLE, report)
    asum = report["aerial_summary"]
    aerial_hdrs = ["Всего высотной", "В боевом расчёте", "В резерве", "ТО / выкл.", "В ремонте"]
    aerial_vals = [
        asum["total"],
        asum["combat"],
        asum["reserve"],
        asum["other_off"],
        asum["repair_all"],
    ]
    if report["filters"].over_days > 0:
        aerial_hdrs.append(f"В ремонте > {report['filters'].over_days} сут.")
        aerial_vals.append(asum["repair"])
    append_header_row(aerial, aerial_hdrs, height=30)
    append_styled_row(aerial, aerial_vals)

    if asum["units_without_combat"] > 0:
        warn_text = (
            f"Без высотной техники в боевом расчёте ({asum['units_without_combat']}): "
            f"{', '.join(asum['units_without_combat_names'])}"
        )
        warn_cells = append_styled_row(aerial, [warn_text, *([""] * (len(aerial_hdrs) - 1))])
        for cell in warn_cells:
            cell.fill = WARNING_FILL
            cell.font = FONT_BOLD

    if len(report["aerial_families"]) > 1:
        aerial.append([])
        append_header_row(
            aerial,
            [
                "Семейство техники",
                "Всего",
                "В боевом расчёте",
                "В резерве",
                "ТО / выкл.",
                "В ремонте",
            ],
            height=30,
        )
        for label, counts in report["aerial_families"]:
            append_styled_row(
                aerial,
                [
                    label,
                    counts["total"],
                    counts["combat"],
                    counts["reserve"],
                    counts["other_off"],
                    counts["repair_all"],
                ],
            )

    aerial.append([])
    header = append_header_row(aerial, AERIAL_HEADERS, height=30)
    aerial.freeze_panes = f"C{header + 1}"
    set_column_widths(aerial, [26, 24, 16, 30, 19, 19, 19, 12, 44, 53])
    for row in report["aerial_repairs"]:
        since_val = row["since"] if row["since"] else "нет данных"
        end_val = row.get("expected_end") if row.get("expected_end") else "—"
        days_val = row["days"] if row["days"] is not None else "—"
        cells = append_styled_row(
            aerial,
            [
                row["pso"],
                row["psch"],
                row["type"],
                row["model"] or "—",
                row["plate"] or "—",
                since_val,
                end_val,
                days_val,
                row["reason"],
                LOSS_OF_COVERAGE if row["coverage_lost"] else "",
            ],
        )
        if row["coverage_lost"]:
            for cell in cells:
                cell.fill = WARNING_FILL
            cells[-1].alignment = Alignment(wrap_text=True)
            aerial.row_dimensions[aerial.max_row].height = 32

    detail = workbook.create_sheet("Детализация")
    _sheet_preamble(detail, f"{SUMMARY_TITLE} — детализация", report)
    header = append_header_row(detail, DETAIL_HEADERS, height=30)
    set_column_widths(detail, [28, 24, 14, 30, 19, 18, 19, 19, 12, 45])
    for row in report["repairs"]:
        since_val = row["since"] if row["since"] else "нет данных"
        end_val = row.get("expected_end") if row.get("expected_end") else "—"
        days_val = row["days"] if row["days"] is not None else "—"
        append_styled_row(
            detail,
            [
                row["pso"],
                row["psch"],
                row["type"],
                row["model"] or "—",
                row["plate"] or "—",
                row["status"],
                since_val,
                end_val,
                days_val,
                row["reason"],
            ],
        )
    detail.auto_filter.ref = f"A{header}:J{detail.max_row}"
    detail.freeze_panes = f"C{header + 1}"
    stream = io.BytesIO()
    save_workbook(workbook, stream)
    return stream.getvalue(), f"Ремонт_техники_{report['filters'].date:%d.%m.%Y}.xlsx"
