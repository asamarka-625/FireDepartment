"""Общие константы, структуры и стили ячеек/таблиц для генерации Word (.docx)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from docx.document import Document as DocxDocument
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt

from app.domain.enums import RedeploymentDirection, VehicleStatus
from app.domain.equipment import Table3Summary
from app.models import DailyReport, Unit
from app.schemas.report import FleetVehicleRow

# Альбомный лист A4: 16838 x 11906 dxa, узкие поля -> ширина контента 15960 dxa
PAGE_W_DXA = 16838
PAGE_H_DXA = 11906
MARGIN_TOP = 320
MARGIN_BOTTOM = 280
MARGIN_LEFT = 420
MARGIN_RIGHT = 420
CONTENT_W_DXA = 15960


@dataclass
class PschRenderData:
    """Подготовленные данные одной ПСЧ для рендера страниц Word без обращений к БД."""

    unit: Unit
    report: DailyReport | None
    working: list[FleetVehicleRow]
    outgoing: list[FleetVehicleRow]
    table3: Table3Summary | None


def set_cell_width(cell: Any, width_dxa: int) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    for el in tcPr.findall(qn("w:tcW")):
        tcPr.remove(el)
    tcW = OxmlElement("w:tcW")
    tcW.set(qn("w:w"), str(width_dxa))
    tcW.set(qn("w:type"), "dxa")
    tcPr.append(tcW)


def set_cell_margins(
    cell: Any, top: int = 18, bottom: int = 18, left: int = 26, right: int = 26
) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    for el in tcPr.findall(qn("w:tcMar")):
        tcPr.remove(el)
    tcMar = parse_xml(
        f"<w:tcMar {nsdecls('w')}>"
        f'<w:top w:w="{top}" w:type="dxa"/>'
        f'<w:left w:w="{left}" w:type="dxa"/>'
        f'<w:bottom w:w="{bottom}" w:type="dxa"/>'
        f'<w:right w:w="{right}" w:type="dxa"/>'
        f"</w:tcMar>"
    )
    tcPr.append(tcMar)


def set_cell_borders(
    cell: Any, border_sz: str = "4", color: str = "000000", none: bool = False
) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    for el in tcPr.findall(qn("w:tcBorders")):
        tcPr.remove(el)
    if none:
        xml = (
            f"<w:tcBorders {nsdecls('w')}>"
            '<w:top w:val="none"/><w:left w:val="none"/><w:bottom w:val="none"/><w:right w:val="none"/>'
            "</w:tcBorders>"
        )
    else:
        xml = (
            f"<w:tcBorders {nsdecls('w')}>"
            f'<w:top w:val="single" w:sz="{border_sz}" w:space="0" w:color="{color}"/>'
            f'<w:left w:val="single" w:sz="{border_sz}" w:space="0" w:color="{color}"/>'
            f'<w:bottom w:val="single" w:sz="{border_sz}" w:space="0" w:color="{color}"/>'
            f'<w:right w:val="single" w:sz="{border_sz}" w:space="0" w:color="{color}"/>'
            "</w:tcBorders>"
        )
    tcPr.append(parse_xml(xml))


def set_cell_vertical_text(cell: Any) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    for el in tcPr.findall(qn("w:textDirection")):
        tcPr.remove(el)
    td = OxmlElement("w:textDirection")
    td.set(qn("w:val"), "btLr")
    tcPr.append(td)


def set_table_fixed(table: Any, col_widths: list[int]) -> None:
    tblPr = table._tbl.tblPr
    for el in tblPr.findall(qn("w:tblW")):
        tblPr.remove(el)
    tblW = OxmlElement("w:tblW")
    tblW.set(qn("w:w"), str(sum(col_widths)))
    tblW.set(qn("w:type"), "dxa")
    tblPr.append(tblW)

    for el in tblPr.findall(qn("w:tblLayout")):
        tblPr.remove(el)
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tblPr.append(layout)

    tblGrid = table._tbl.tblGrid
    for gc in list(tblGrid.findall(qn("w:gridCol"))):
        tblGrid.remove(gc)
    for w in col_widths:
        gc = OxmlElement("w:gridCol")
        gc.set(qn("w:w"), str(w))
        tblGrid.append(gc)


def set_row_props(
    row: Any,
    cant_split: bool = True,
    is_header: bool = False,
    height_dxa: int | None = None,
) -> None:
    trPr = row._tr.get_or_add_trPr()
    if cant_split:
        trPr.append(OxmlElement("w:cantSplit"))
    if is_header:
        trPr.append(OxmlElement("w:tblHeader"))
    if height_dxa is not None:
        trH = OxmlElement("w:trHeight")
        trH.set(qn("w:val"), str(height_dxa))
        trH.set(qn("w:hRule"), "atLeast")
        trPr.append(trH)


def fill_cell(
    cell: Any,
    text: str,
    size_pt: float = 8.0,
    bold: bool = False,
    align: Any = WD_ALIGN_PARAGRAPH.CENTER,
    valign: Any = WD_ALIGN_VERTICAL.CENTER,
    vertical: bool = False,
    margins: tuple[int, int, int, int] = (16, 16, 22, 22),
) -> None:
    cell.vertical_alignment = valign
    set_cell_margins(cell, *margins)
    if vertical:
        set_cell_vertical_text(cell)
    p = cell.paragraphs[0]
    p.alignment = align
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    run = p.add_run(str(text))
    run.font.name = "Calibri"
    run.font.size = Pt(size_pt)
    run.bold = bold


def add_paragraph_styled(
    doc: DocxDocument,
    text: str,
    size_pt: float = 10.0,
    bold: bool = False,
    align: Any = WD_ALIGN_PARAGRAPH.LEFT,
    space_before: float = 1,
    space_after: float = 1,
) -> Any:
    p = doc.add_paragraph()
    p.alignment = align
    p.paragraph_format.space_before = Pt(space_before)
    p.paragraph_format.space_after = Pt(space_after)
    p.paragraph_format.line_spacing = 1.05
    r = p.add_run(text)
    r.font.name = "Calibri"
    r.font.size = Pt(size_pt)
    r.bold = bold
    return p


def distribute_widths(weights: list[float], total_w: int = CONTENT_W_DXA) -> list[int]:
    s = sum(weights)
    widths = [max(220, int(round(total_w * w / s))) for w in weights]
    diff = total_w - sum(widths)
    if widths:
        widths[-1] += diff
    return widths


def status_code_for_word(row: FleetVehicleRow) -> str:
    if row.redeployment_direction == RedeploymentDirection.OUTGOING:
        return f"пер. в ПСЧ-{row.redeployment_peer_code}"
    mapping = {
        VehicleStatus.RESERVE_LSB.value: "ЛСБ",
        VehicleStatus.RESERVE_LSO.value: "ЛСО",
        VehicleStatus.RESERVE.value: "-",
        VehicleStatus.REPAIR.value: "РЕМ",
        VehicleStatus.TO_1.value: "ТО-1",
        VehicleStatus.TO_2.value: "ТО-2",
        VehicleStatus.OFF.value: "ВЫКЛ",
    }
    if row.status == VehicleStatus.VP:
        return f"пер. с {row.vp_source_short_label}" if row.vp_source_short_label else "ВП"
    return mapping.get(row.status, row.status)


def format_combat_cell(rows: list[FleetVehicleRow]) -> str:
    on_rows = [
        r
        for r in rows
        if r.status == VehicleStatus.INCLUDED
        and r.redeployment_direction != RedeploymentDirection.OUTGOING
    ]
    out_rows = [r for r in rows if r.redeployment_direction == RedeploymentDirection.OUTGOING]
    if on_rows or out_rows:
        parts = []
        for r in on_rows:
            s = f"{r.crew_count}/{r.gdzs_count}"
            if r.redeployment_direction == RedeploymentDirection.INCOMING:
                s += f"\n(из ПСЧ-{r.redeployment_peer_code})"
            parts.append(s)
        for r in out_rows:
            parts.append(status_code_for_word(r))
        return "\n".join(parts)
    if rows:
        priority = (
            VehicleStatus.RESERVE_LSB.value,
            VehicleStatus.RESERVE_LSO.value,
            VehicleStatus.VP.value,
            VehicleStatus.TO_1.value,
            VehicleStatus.TO_2.value,
            VehicleStatus.REPAIR.value,
            VehicleStatus.OFF.value,
            VehicleStatus.RESERVE.value,
        )
        for st in priority:
            for r in rows:
                if r.status == st:
                    return status_code_for_word(r)
        return status_code_for_word(rows[0])
    return "-"
