"""Общие фильтры, шаблоны и права навигации."""

import datetime as dt
import logging
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import get_user_scope
from app.models import (
    DailyReport,
    Unit,
    User,
)
from app.schemas.report import MAX_FORM_BODY_BYTES, parse_date_optional
from app.services.duty import (
    ensure_duty_day_initialized,
    format_date_ru,
    get_current_duty_date,
)

logger = logging.getLogger("stroyevaya")
BASE_DIR = Path(__file__).resolve().parents[1]
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.filters["ru_date"] = format_date_ru
STATIC_VERSION = str(
    int(max((p.stat().st_mtime for p in (BASE_DIR / "static").glob("*")), default=1))
)
templates.env.globals["static_v"] = STATIC_VERSION

OK_MESSAGES = {
    "1": "Сохранено.",
    "redeploy": "Техника передана.",
    "returned": "Техника возвращена.",
    "pso": "Сведения ПСО сохранены.",
    "pso_fleet": "Сведения по технике ПСО сохранены.",
    "fps_created": "Запись добавлена.",
    "fps_updated": "Запись обновлена.",
    "fps_deleted": "Запись удалена.",
}


def check_form_body_size(request: Request) -> None:
    """Отклоняет слишком крупные POST-формы по заголовку Content-Length."""
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > MAX_FORM_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Слишком большой запрос")


def _parse_query_date(
    raw: str | None, fallback: dt.date, clamp_max: dt.date | None = None
) -> dt.date:
    parsed = fallback
    if raw:
        try:
            parsed = parse_date_optional(raw) or fallback
        except ValueError:
            parsed = fallback
    if clamp_max is not None and parsed > clamp_max:
        return clamp_max
    return parsed


def _parse_date_strict(raw: str) -> dt.date:
    try:
        parsed = parse_date_optional(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Некорректный формат даты возврата") from exc
    if parsed is None:
        raise HTTPException(status_code=400, detail="Некорректный формат даты возврата")
    return parsed


def _build_sidebar_context(
    db: Session,
    user: User,
    selected_date: dt.date,
    active_unit_id: int | None = None,
    active_section: str = "",
    skip_init: bool = False,
):
    cur_date = get_current_duty_date()
    if not skip_init:
        ensure_duty_day_initialized(db, cur_date)

    psos = db.scalars(
        select(Unit)
        .where(Unit.unit_type == "PSO", Unit.is_active.is_(True))
        .order_by(Unit.sort_order, Unit.id)
    ).all()
    pschs = db.scalars(
        select(Unit)
        .where(
            Unit.unit_type == "PSCH",
            Unit.is_active.is_(True),
            Unit.participates_in_report.is_(True),
        )
        .order_by(Unit.sort_order, Unit.id)
    ).all()

    reports_map = {
        r.unit_id: r
        for r in db.scalars(select(DailyReport).where(DailyReport.duty_date == selected_date)).all()
    }

    user_scope, scope_uid = get_user_scope(user)
    tree = []
    for pso in psos:
        if user_scope == "psch":
            children = [c for c in pschs if c.parent_id == pso.id and c.id == scope_uid]
            if not children:
                continue
        elif user_scope == "pso":
            if pso.id != scope_uid:
                continue
            children = [c for c in pschs if c.parent_id == pso.id]
        elif user_scope == "garrison":
            children = [c for c in pschs if c.parent_id == pso.id]
        else:
            continue

        ch_items = []
        for ch in children:
            rep = reports_map.get(ch.id)
            if rep and rep.is_submitted:
                t_src = rep.updated_at or rep.submitted_at
                t_hhmm = t_src.strftime("%H:%M") if t_src else ""
                if rep.needs_resubmit:
                    badge_cls = "badge-warn"
                    badge_text = f"Обновить {t_hhmm}".strip()
                else:
                    badge_cls = "badge-ok"
                    badge_text = f"Подано {t_hhmm}".strip()
            else:
                badge_cls, badge_text = "badge-none", "Не подано"
            ch_items.append(
                {
                    "unit": ch,
                    "badge_cls": badge_cls,
                    "badge_text": badge_text,
                    "is_submitted": bool(rep and rep.is_submitted),
                }
            )
        has_active_child = active_section not in (
            "pso",
            "repairs",
            "aerial",
            "tech_history",
            "fps",
            "dashboard",
        ) and any(ch.id == active_unit_id for ch in children)
        is_active_pso = active_section == "pso" and active_unit_id == pso.id
        tree.append(
            {
                "pso": pso,
                "children": ch_items,
                "_auto_open": is_active_pso or has_active_child,
            }
        )

    single_group = len(tree) == 1
    for grp in tree:
        grp["is_open"] = single_group or grp.pop("_auto_open")

    # Формирование уровней экспорта для кнопки «Экспорт строевой записки ▾» в боковой панели
    psos_by_id = {u.id: u for u in psos}
    pschs_by_id = {u.id: u for u in pschs}
    date_q = selected_date.isoformat()
    export_groups: list[dict[str, Any]] = []

    psch_u: Unit | None = None
    if (
        active_section not in ("pso", "repairs", "aerial", "tech_history", "fps", "dashboard")
        and active_unit_id
    ):
        cand = pschs_by_id.get(active_unit_id) or db.get(Unit, active_unit_id)
        if cand and cand.unit_type == "PSCH":
            psch_u = cand
    elif user_scope == "psch" and scope_uid:
        cand = pschs_by_id.get(scope_uid) or db.get(Unit, scope_uid)
        if cand and cand.unit_type == "PSCH":
            psch_u = cand

    if psch_u is not None:
        rep_p = reports_map.get(psch_u.id)
        is_sub = bool(rep_p and rep_p.is_submitted)
        pps_label = (
            (rep_p.unit_pps_name if rep_p and rep_p.unit_pps_name else "") or psch_u.pps_name or ""
        ).strip()
        export_groups.append(
            {
                "label": f"Часть ({psch_u.short_name})",
                "excel_url": f"/export/excel/psch/{psch_u.id}?date={date_q}",
                "docx_url": f"/export/docx/psch/{psch_u.id}?date={date_q}",
                "pps": bool(psch_u.participates_in_report and pps_label),
                "disabled": not is_sub,
                "disabled_title": "За эти сутки сведений нет"
                if selected_date < cur_date
                else "Сначала подайте записку",
            }
        )

    pso_u: Unit | None = None
    if user_scope in ("pso", "garrison"):
        if active_section == "pso" and active_unit_id:
            cand_p = psos_by_id.get(active_unit_id) or db.get(Unit, active_unit_id)
            if cand_p and cand_p.unit_type == "PSO":
                pso_u = cand_p
        elif psch_u is not None:
            rep_p = reports_map.get(psch_u.id)
            eff_pso_id = rep_p.pso_unit_id if rep_p and rep_p.pso_unit_id else psch_u.parent_id
            if eff_pso_id:
                pso_u = psos_by_id.get(eff_pso_id) or db.get(Unit, eff_pso_id)
        elif user_scope == "pso" and scope_uid:
            pso_u = psos_by_id.get(scope_uid) or db.get(Unit, scope_uid)

        if pso_u is not None:
            pso_children = [ch for ch in pschs if ch.parent_id == pso_u.id]
            if selected_date < cur_date:
                pso_has_pps = any(
                    rep.is_submitted
                    and rep.pso_unit_id == pso_u.id
                    and bool(
                        (
                            rep.unit_pps_name
                            or (
                                pschs_by_id[rep.unit_id].pps_name
                                if rep.unit_id in pschs_by_id
                                else ""
                            )
                        ).strip()
                    )
                    for rep in reports_map.values()
                )
                pps_empty = not pso_has_pps
            else:
                pso_has_pps = any(
                    ch.participates_in_report and bool((ch.pps_name or "").strip())
                    for ch in pso_children
                )
                pps_empty = not any(
                    ch.participates_in_report
                    and bool((ch.pps_name or "").strip())
                    and ch.id in reports_map
                    and reports_map[ch.id].is_submitted
                    for ch in pso_children
                )
            export_groups.append(
                {
                    "label": f"Отряд ({pso_u.short_name})",
                    "excel_url": f"/export/excel/pso/{pso_u.id}?date={date_q}",
                    "docx_url": f"/export/docx/pso/{pso_u.id}?date={date_q}",
                    "pps": pso_has_pps,
                    "pps_empty": pps_empty,
                    "disabled": False,
                    "disabled_title": "",
                }
            )

    if user_scope == "garrison":
        export_groups.append(
            {
                "label": "Гарнизон",
                "excel_url": f"/export/excel/garrison/0?date={date_q}",
                "docx_url": f"/export/docx/garrison/0?date={date_q}",
                "disabled": False,
                "disabled_title": "",
            }
        )

    return {
        "user": user,
        "user_scope": user_scope,
        "current_duty_date": cur_date,
        "selected_date": selected_date,
        "is_archive": selected_date != cur_date,
        "tree": tree,
        "export_groups": export_groups,
        "active_unit_id": active_unit_id,
        "active_section": active_section,
        "date_iso": date_q,
        "cur_date_iso": cur_date.isoformat(),
    }


def _content_disposition(filename: str) -> str:
    ext = Path(filename).suffix or ""
    ascii_fallback = f"report{ext}"
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename)}"


# ---------------------------------------------------------------------------
# Служебные и аутентификация
# ---------------------------------------------------------------------------


def _parse_nonneg_int_query(raw: str | None) -> int:
    s = (raw or "").strip()
    if not s:
        return 0
    try:
        val = int(s)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="Количество суток должно быть целым неотрицательным числом",
        ) from exc
    if val < 0:
        raise HTTPException(status_code=400, detail="Количество суток не может быть меньше 0")
    if val > 2_147_483_647:
        raise HTTPException(status_code=400, detail="Число выходит за допустимые пределы")
    return val
