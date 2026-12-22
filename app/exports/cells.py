"""Явное разделение текста диспетчера и формул, созданных программой."""


def set_formula_cell(sheet, row, column, formula):
    cell = sheet.cell(row, column, formula)
    if isinstance(formula, str):
        sheet.__dict__.setdefault("_report_formulas", set()).add(cell.coordinate)
    return cell


def save_workbook(workbook, buffer):
    for sheet in workbook:
        formulas: set[str] = getattr(sheet, "_report_formulas", set())
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.coordinate not in formulas:
                    cell.data_type = "s"
    workbook.save(buffer)
