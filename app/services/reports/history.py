"""Запись снимков парка в daily_report_vehicles и журнал ревизий daily_report_revisions."""

import datetime as dt
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, joinedload

from app.core.security import author_label
from app.domain.enums import ACTIVE_COMBAT_STATUSES, FIRE_CATEGORIES, VehicleStatus
from app.models import (
    DailyReport,
    DailyReportRevision,
    DailyReportVehicle,
    Unit,
    User,
)
from app.schemas.report import (
    REPORT_COMBAT_ROLE_FIELDS,
    REPORT_EXT_INT_FIELDS,
    SNAPSHOT_VEHICLE_FIELDS,
    VEHICLE_EQUIP_FIELDS,
    FleetVehicleRow,
)
from app.services.fleet import _rows_from_snapshot, get_unit_fleet


def _build_snapshot_entity(
    report_id: int, r: FleetVehicleRow, sort_order: int
) -> DailyReportVehicle:
    fields = {f: getattr(r, f) for f in SNAPSHOT_VEHICLE_FIELDS}
    return DailyReportVehicle(
        daily_report_id=report_id,
        vehicle_id=r.vehicle_id,
        sort_order=sort_order,
        **fields,
    )


def _upsert_snapshot_vehicle(db: Session, report: DailyReport, row: FleetVehicleRow) -> None:
    """Точечно обновляет или добавляет строку конкретной машины в сохранённый снимок."""
    snap = db.scalars(
        select(DailyReportVehicle).where(
            DailyReportVehicle.daily_report_id == report.id,
            DailyReportVehicle.vehicle_id == row.vehicle_id,
        )
    ).first()
    if snap is None:
        max_sort = (
            db.scalar(
                select(func.coalesce(func.max(DailyReportVehicle.sort_order), 0)).where(
                    DailyReportVehicle.daily_report_id == report.id
                )
            )
            or 0
        )
        db.add(_build_snapshot_entity(report.id, row, int(max_sort) + 1))
        return

    for f in SNAPSHOT_VEHICLE_FIELDS:
        setattr(snap, f, getattr(row, f))


def write_report_snapshot(
    db: Session, report: DailyReport, duty_date: dt.date
) -> tuple[list[FleetVehicleRow], list[FleetVehicleRow]]:
    """Записывает актуальный снапшот рабочего парка + отданных машин в daily_report_vehicles."""
    if (
        not report.unit_full_name
        or not report.unit_short_name
        or not report.unit_code
        or not report.unit_pps_name
    ):
        unit = db.get(Unit, report.unit_id)
        if unit is not None:
            report.unit_code = report.unit_code or unit.code
            report.unit_full_name = report.unit_full_name or unit.name
            report.unit_short_name = report.unit_short_name or unit.short_name
            report.unit_pps_name = report.unit_pps_name or unit.pps_name
    db.execute(delete(DailyReportVehicle).where(DailyReportVehicle.daily_report_id == report.id))
    working, outgoing = get_unit_fleet(
        db,
        report.unit_id,
        duty_date,
        current_duty_date=duty_date,
        prefer_snapshot=False,
    )
    all_rows = working + outgoing
    for idx, r in enumerate(all_rows, start=1):
        db.add(_build_snapshot_entity(report.id, r, idx))
    db.flush()
    db.expire(report, ["vehicles"])
    return working, outgoing


def _serialize_fleet_row(r: FleetVehicleRow) -> dict[str, Any]:
    return {
        "vehicle_id": r.vehicle_id,
        "full_type_label": r.full_type_label,
        "short_label": r.short_label,
        "category": r.category,
        "has_dispatch_order": r.has_dispatch_order,
        "effective_dispatch_order": r.effective_dispatch_order,
        "display_code": r.display_code,
        "model": r.model,
        "plate_number": r.plate_number,
        "status": r.status,
        "crew_leader": r.crew_leader,
        "crew_count": r.crew_count,
        "gdzs_count": r.gdzs_count,
        "redeployment_direction": r.redeployment_direction,
        "redeployment_peer_code": r.redeployment_peer_code,
        "redeployment_start_date_ru": r.redeployment_start_date.strftime("%d.%m.%Y")
        if r.redeployment_start_date
        else "",
        "redeployment_end_date_ru": r.redeployment_end_date.strftime("%d.%m.%Y")
        if r.redeployment_end_date
        else "",
        "vp_source_short_label": r.vp_source_short_label,
        "comment_reason": r.comment_reason or "",
        "comment_date_ru": r.comment_date.strftime("%d.%m.%Y") if r.comment_date else "",
        "repair_expected_end_date_ru": r.repair_expected_end_date.strftime("%d.%m.%Y")
        if r.repair_expected_end_date
        else "",
        **{f: getattr(r, f) for f in VEHICLE_EQUIP_FIELDS},
    }


def build_revision_snapshot(
    report: DailyReport,
    working: list[FleetVehicleRow],
    outgoing: list[FleetVehicleRow],
) -> dict[str, Any]:
    """Сериализует состояние записки и парка в момент подачи для журнала истории."""
    use_ext = bool(report.use_extended_fields)
    rep_dict = {
        "unit_code": report.unit_code,
        "unit_short_name": report.unit_short_name,
        "chief_title": report.chief_title,
        "chief_fio": report.chief_fio,
        "guard_number": report.guard_number,
        "report_number": report.report_number,
        "report_time_label": report.report_time_label,
        "approver_title": report.approver_title,
        "approver_fio": report.approver_fio,
        "responsible_officer": report.responsible_officer,
        "guard_chief_fio": report.guard_chief_fio,
        "dispatcher_fio": report.dispatcher_fio,
        "operational_car_until": report.operational_car_until,
        "staff_authorized": report.staff_authorized,
        "staff_listed": report.staff_listed,
        "staff_present_regular": report.staff_present_regular,
        "use_extended_fields": use_ext,
        "use_combat_roles": bool(getattr(report, "use_combat_roles", False)),
        "attached_total": report.attached_total if use_ext else 0,
        "nk_status": report.nk_status,
        **{f: getattr(report, f) for f in REPORT_EXT_INT_FIELDS},
        **{f: int(getattr(report, f, 0) or 0) for f in REPORT_COMBAT_ROLE_FIELDS},
    }
    return {
        "report": rep_dict,
        "working": [_serialize_fleet_row(r) for r in working],
        "outgoing": [_serialize_fleet_row(r) for r in outgoing],
    }


def record_report_revision(
    db: Session,
    report: DailyReport,
    working: list[FleetVehicleRow],
    outgoing: list[FleetVehicleRow],
    user: User | None,
    submitted_at: dt.datetime,
    revision_kind: str = "MANUAL_SUBMIT",
) -> DailyReportRevision:
    """Сохраняет неизменяемую запись о подаче в daily_report_revisions."""
    combat_rows = [
        r for r in working if r.status == VehicleStatus.INCLUDED and r.category in FIRE_CATEGORIES
    ]
    rev = DailyReportRevision(
        unit_id=report.unit_id,
        duty_date=report.duty_date,
        submitted_at=submitted_at,
        submitted_by=user.id if user else None,
        use_extended_fields=bool(report.use_extended_fields),
        combat_vehicles_count=sum(
            r.status in ACTIVE_COMBAT_STATUSES and r.category in FIRE_CATEGORIES for r in working
        ),
        combat_crew_total=sum(r.crew_count for r in combat_rows),
        combat_gdzs_total=sum(r.gdzs_count for r in combat_rows),
        revision_kind=revision_kind,
        snapshot_json=build_revision_snapshot(report, working, outgoing),
    )
    db.add(rev)
    return rev


def count_psch_revisions(db: Session, unit_id: int) -> int:
    """Возвращает общее число подач ПСЧ (ревизии + более ранние сутки без записей в журнале)."""
    rev_count = int(
        db.scalar(
            select(func.count(DailyReportRevision.id)).where(DailyReportRevision.unit_id == unit_id)
        )
        or 0
    )
    rev_dates_subq = (
        select(DailyReportRevision.duty_date)
        .where(DailyReportRevision.unit_id == unit_id)
        .distinct()
    )
    q_legacy = select(func.count(DailyReport.id)).where(
        DailyReport.unit_id == unit_id,
        DailyReport.is_submitted.is_(True),
        DailyReport.duty_date.notin_(rev_dates_subq),
    )
    legacy_count = int(db.scalar(q_legacy) or 0)
    return rev_count + legacy_count


def get_psch_revisions(
    db: Session,
    unit_id: int,
    filter_date: dt.date | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Возвращает список подач ПСЧ (новые сначала) с fallback для старых поданных суток."""
    q_rev = (
        select(DailyReportRevision)
        .options(joinedload(DailyReportRevision.author))
        .where(DailyReportRevision.unit_id == unit_id)
    )
    if filter_date is not None:
        q_rev = q_rev.where(DailyReportRevision.duty_date == filter_date)
    rev_rows = db.scalars(
        q_rev.order_by(
            DailyReportRevision.duty_date.desc(),
            DailyReportRevision.submitted_at.desc(),
            DailyReportRevision.id.desc(),
        ).limit(limit)
    ).all()

    items: list[dict[str, Any]] = []
    for r in rev_rows:
        snap = r.snapshot_json or {}
        items.append(
            {
                "id": r.id,
                "revision_kind": r.revision_kind,
                "duty_date": r.duty_date,
                "submitted_at": r.submitted_at,
                "author_name": author_label(r.author),
                "use_extended_fields": r.use_extended_fields,
                "combat_vehicles_count": r.combat_vehicles_count,
                "combat_crew_total": r.combat_crew_total,
                "combat_gdzs_total": r.combat_gdzs_total,
                "report": snap.get("report", {}),
                "working": snap.get("working", []),
                "outgoing": snap.get("outgoing", []),
            }
        )

    rev_dates_subq = (
        select(DailyReportRevision.duty_date)
        .where(DailyReportRevision.unit_id == unit_id)
        .distinct()
    )
    q_rep = (
        select(DailyReport)
        .options(joinedload(DailyReport.vehicles))
        .where(
            DailyReport.unit_id == unit_id,
            DailyReport.is_submitted.is_(True),
            DailyReport.duty_date.notin_(rev_dates_subq),
        )
    )
    if filter_date is not None:
        q_rep = q_rep.where(DailyReport.duty_date == filter_date)
    legacy_reps = (
        db.scalars(q_rep.order_by(DailyReport.duty_date.desc()).limit(limit)).unique().all()
    )

    if legacy_reps:
        author_ids = {rep.submitted_by for rep in legacy_reps if rep.submitted_by}
        authors_map = (
            {
                u.id: author_label(u)
                for u in db.scalars(select(User).where(User.id.in_(author_ids))).all()
            }
            if author_ids
            else {}
        )
        for rep in legacy_reps:
            w_fb, o_fb = _rows_from_snapshot(rep)
            snap = build_revision_snapshot(rep, w_fb, o_fb)
            combat_rows = [
                row
                for row in w_fb
                if row.status == VehicleStatus.INCLUDED and row.category in FIRE_CATEGORIES
            ]
            sub_ts = (
                rep.updated_at
                or rep.submitted_at
                or dt.datetime.combine(rep.duty_date, dt.time(9, 0))
            )
            items.append(
                {
                    "id": -rep.id,
                    "revision_kind": "LEGACY_SNAPSHOT",
                    "duty_date": rep.duty_date,
                    "submitted_at": sub_ts,
                    "author_name": authors_map.get(rep.submitted_by, "—")
                    if rep.submitted_by
                    else "—",
                    "use_extended_fields": bool(rep.use_extended_fields),
                    "combat_vehicles_count": sum(
                        r.status in ACTIVE_COMBAT_STATUSES and r.category in FIRE_CATEGORIES
                        for r in w_fb
                    ),
                    "combat_crew_total": sum(row.crew_count for row in combat_rows),
                    "combat_gdzs_total": sum(row.gdzs_count for row in combat_rows),
                    "report": snap["report"],
                    "working": snap["working"],
                    "outgoing": snap["outgoing"],
                }
            )

    items.sort(key=lambda x: (x["duty_date"], x["submitted_at"], x["id"]), reverse=True)
    return items[:limit]
