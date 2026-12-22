"""Пакетная загрузка данных из PostgreSQL и сборка итогового документа Word (.docx)."""

from __future__ import annotations

import datetime as dt
import io

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.shared import Pt
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.domain.duty import get_current_duty_date
from app.domain.enums import UnitType
from app.domain.equipment import compute_table3
from app.exports.word.garrison_page import render_garrison_summary_page
from app.exports.word.pso_page import render_pso_or_psch_page
from app.exports.word.styles import (
    MARGIN_BOTTOM,
    MARGIN_LEFT,
    MARGIN_RIGHT,
    MARGIN_TOP,
    PAGE_H_DXA,
    PAGE_W_DXA,
    PschRenderData,
)
from app.models import (
    DailyReport,
    GarrisonSettings,
    PsoDailyMeta,
    Unit,
    VehicleType,
)
from app.services.fleet import get_fleet_from_loaded_report


def _build_psch_render_data(psch: Unit, report: DailyReport | None) -> PschRenderData:
    if not report or not report.is_submitted:
        return PschRenderData(unit=psch, report=report, working=[], outgoing=[], table3=None)
    working, outgoing = get_fleet_from_loaded_report(report)
    t3 = compute_table3(report, working)
    return PschRenderData(unit=psch, report=report, working=working, outgoing=outgoing, table3=t3)


def _load_reports_map(
    db: Session, unit_ids: list[int], duty_date: dt.date
) -> dict[int, DailyReport]:
    if not unit_ids:
        return {}
    rows = (
        db.scalars(
            select(DailyReport)
            .options(joinedload(DailyReport.vehicles))
            .where(
                DailyReport.unit_id.in_(unit_ids),
                DailyReport.duty_date == duty_date,
            )
        )
        .unique()
        .all()
    )
    return {r.unit_id: r for r in rows}


def _load_pso_metas_map(
    db: Session, pso_ids: list[int], duty_date: dt.date
) -> dict[int, PsoDailyMeta]:
    if not pso_ids:
        return {}
    rows = db.scalars(
        select(PsoDailyMeta).where(
            PsoDailyMeta.pso_unit_id.in_(pso_ids),
            PsoDailyMeta.duty_date == duty_date,
        )
    ).all()
    return {m.pso_unit_id: m for m in rows}


def _select_pso_children_for_docx(
    db: Session, pso_id: int, duty_date: dt.date, cur_date: dt.date
) -> list[Unit]:
    if duty_date < cur_date:
        effective_pso = func.coalesce(DailyReport.pso_unit_id, Unit.parent_id)
        return list(
            db.scalars(
                select(Unit)
                .join(DailyReport, DailyReport.unit_id == Unit.id)
                .where(
                    Unit.unit_type == UnitType.PSCH,
                    DailyReport.duty_date == duty_date,
                    effective_pso == pso_id,
                )
                .order_by(Unit.sort_order, Unit.id)
            ).all()
        )
    return list(
        db.scalars(
            select(Unit)
            .where(
                Unit.parent_id == pso_id,
                Unit.is_active.is_(True),
                Unit.participates_in_report.is_(True),
            )
            .order_by(Unit.sort_order, Unit.id)
        ).all()
    )


def build_docx_report(
    db: Session, scope: str, target_id: int | None, duty_date: dt.date
) -> tuple[bytes, str]:
    """Пакетно читает данные из БД и генерирует отчёт Word (.docx) для ПСЧ, ПСО или Гарнизона."""
    cur_date = get_current_duty_date()
    vt_order = {vt.short_code: vt.sort_order for vt in db.scalars(select(VehicleType)).all()}

    # Фаза 1: пакетная загрузка всех нужных данных из БД (без N+1 внутри рендера)
    single_payload: tuple[Unit, list[PschRenderData], PsoDailyMeta | None, bool, str] | None = None
    garrison_payload: (
        tuple[
            GarrisonSettings,
            list[tuple[Unit, list[PschRenderData]]],
            dict[int, PsoDailyMeta],
        ]
        | None
    ) = None

    if scope == "psch":
        psch = db.get(Unit, target_id)
        if not psch or psch.unit_type != UnitType.PSCH:
            raise ValueError("ПСЧ не найдена")
        rep_map = _load_reports_map(db, [psch.id], duty_date)
        pd = _build_psch_render_data(psch, rep_map.get(psch.id))
        if not pd.report or not pd.report.is_submitted:
            raise ValueError("Строевая записка для этой ПСЧ за выбранные сутки ещё не подана.")
        pso_id = pd.report.pso_unit_id or psch.parent_id
        pso = db.get(Unit, pso_id) if pso_id else None
        if not pso:
            raise ValueError("У подразделения не указано родительское ПСО.")
        meta = _load_pso_metas_map(db, [pso.id], duty_date).get(pso.id)
        single_payload = (pso, [pd], meta, True, f"ПСЧ-{psch.code}")

    elif scope == "pso":
        pso = db.get(Unit, target_id)
        if not pso or pso.unit_type != UnitType.PSO:
            raise ValueError("ПСО не найдено")
        children = _select_pso_children_for_docx(db, pso.id, duty_date, cur_date)
        if not children:
            raise ValueError("В выбранном ПСО за эти сутки нет подразделений для выгрузки.")
        rep_map = _load_reports_map(db, [ch.id for ch in children], duty_date)
        psch_datas = [_build_psch_render_data(ch, rep_map.get(ch.id)) for ch in children]
        meta = _load_pso_metas_map(db, [pso.id], duty_date).get(pso.id)
        single_payload = (pso, psch_datas, meta, False, f"ПСО_{pso.code}")

    elif scope == "garrison":
        garrison = db.scalars(select(GarrisonSettings).limit(1)).first() or GarrisonSettings()
        by_pso: dict[int, list[Unit]] = {}
        if duty_date < cur_date:
            effective_pso = func.coalesce(DailyReport.pso_unit_id, Unit.parent_id)
            hist_rows = db.execute(
                select(effective_pso, Unit)
                .join(DailyReport, DailyReport.unit_id == Unit.id)
                .where(
                    Unit.unit_type == UnitType.PSCH,
                    DailyReport.duty_date == duty_date,
                )
                .order_by(Unit.sort_order, Unit.id)
            ).all()
            for p_id, ch_u in hist_rows:
                if p_id is not None:
                    by_pso.setdefault(int(p_id), []).append(ch_u)
            psos = (
                list(
                    db.scalars(
                        select(Unit)
                        .where(Unit.id.in_(list(by_pso.keys())))
                        .order_by(Unit.sort_order, Unit.id)
                    ).all()
                )
                if by_pso
                else []
            )
        else:
            psos = list(
                db.scalars(
                    select(Unit)
                    .where(Unit.unit_type == UnitType.PSO, Unit.is_active.is_(True))
                    .order_by(Unit.sort_order, Unit.id)
                ).all()
            )
            all_active_children = db.scalars(
                select(Unit)
                .where(
                    Unit.unit_type == UnitType.PSCH,
                    Unit.is_active.is_(True),
                    Unit.participates_in_report.is_(True),
                )
                .order_by(Unit.sort_order, Unit.id)
            ).all()
            for ch_u in all_active_children:
                if ch_u.parent_id is not None:
                    by_pso.setdefault(ch_u.parent_id, []).append(ch_u)

        all_child_ids = [ch.id for pso in psos for ch in by_pso.get(pso.id, [])]
        rep_map = _load_reports_map(db, all_child_ids, duty_date)
        metas = _load_pso_metas_map(db, [p.id for p in psos], duty_date)

        pso_sections: list[tuple[Unit, list[PschRenderData]]] = []
        for pso in psos:
            children = by_pso.get(pso.id, [])
            if not children:
                continue
            pds = [_build_psch_render_data(ch, rep_map.get(ch.id)) for ch in children]
            pso_sections.append((pso, pds))

        garrison_payload = (garrison, pso_sections, metas)
    else:
        raise ValueError("Неизвестный уровень выгрузки")

    # Фаза 2: генерация документа целиком в памяти без обращений к БД
    doc = Document()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width = Pt(PAGE_W_DXA / 20.0)
    sec.page_height = Pt(PAGE_H_DXA / 20.0)
    sec.top_margin = Pt(MARGIN_TOP / 20.0)
    sec.bottom_margin = Pt(MARGIN_BOTTOM / 20.0)
    sec.left_margin = Pt(MARGIN_LEFT / 20.0)
    sec.right_margin = Pt(MARGIN_RIGHT / 20.0)

    if single_payload is not None:
        pso, psch_datas, meta, is_single, scope_label = single_payload
        render_pso_or_psch_page(
            doc, vt_order, pso, psch_datas, meta, duty_date, is_single_psch=is_single
        )
    else:
        assert garrison_payload is not None
        garrison, pso_sections, metas = garrison_payload
        render_garrison_summary_page(
            doc,
            garrison,
            pso_sections,
            duty_date,
            {pid: m.pso_short_name for pid, m in metas.items() if m},
        )
        for pso, pds in pso_sections:
            doc.add_page_break()
            render_pso_or_psch_page(
                doc,
                vt_order,
                pso,
                pds,
                metas.get(pso.id),
                duty_date,
                is_single_psch=False,
            )
        scope_label = "Гарнизон"

    buf = io.BytesIO()
    doc.save(buf)
    filename = f"Отрядная_{scope_label}_{duty_date.strftime('%d.%m.%Y')}.docx"
    return buf.getvalue(), filename
