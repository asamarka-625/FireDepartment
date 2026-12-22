"""Выборка парка техники ПСЧ (живые данные и снимки) и вычисление хэшей состояния форм."""

import datetime as dt
import hashlib
import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.domain.enums import (
    RedeploymentDirection,
    RedeploymentStatus,
    VehicleCategory,
    VehicleKind,
)
from app.models import (
    DailyReport,
    PsoDailyMeta,
    Redeployment,
    Vehicle,
)
from app.schemas.report import (
    REPORT_COMBAT_ROLE_FIELDS,
    REPORT_EXT_INT_FIELDS,
    VEHICLE_EQUIP_FIELDS,
    FleetVehicleRow,
)
from app.services.duty import (
    get_current_duty_date,
    psch_responsible_officer,
)


def _sort_key_fleet_row(r: FleetVehicleRow) -> tuple[int, int, int]:
    order_val = r.effective_dispatch_order if r.effective_dispatch_order is not None else 999
    return (r.type_sort_order, order_val, r.vehicle_id)


def _sha256_short(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _rows_from_snapshot(
    report: DailyReport,
) -> tuple[list[FleetVehicleRow], list[FleetVehicleRow]]:
    working: list[FleetVehicleRow] = []
    outgoing: list[FleetVehicleRow] = []
    for v in report.vehicles:
        row = FleetVehicleRow(
            vehicle_id=v.vehicle_id,
            home_unit_id=v.home_unit_id,
            effective_unit_id=v.effective_unit_id,
            redeployment_id=None,
            redeployment_direction=v.redeployment_direction,
            redeployment_peer_code=v.redeployment_peer_code,
            redeployment_start_date=v.redeployment_start_date,
            redeployment_end_date=None,
            vehicle_type_id=v.vehicle_type_id,
            full_type_label=v.full_type_label,
            short_label=v.short_label,
            category=v.category,
            show_in_excel_summary=v.show_in_excel_summary,
            has_dispatch_order=v.has_dispatch_order,
            type_sort_order=v.type_sort_order,
            dispatch_order=v.dispatch_order,
            assigned_dispatch_order=v.assigned_dispatch_order,
            model=v.model,
            plate_number=v.plate_number,
            status=v.status,
            crew_leader=v.crew_leader,
            crew_count=v.crew_count,
            gdzs_count=v.gdzs_count,
            vp_source_vehicle_id=None,
            vp_source_short_label=v.vp_source_short_label,
            comment_reason=v.comment_reason,
            comment_date=v.comment_date,
            repair_expected_end_date=v.repair_expected_end_date,
            sizod_air_count=v.sizod_air_count,
            sizod_air_reserve_count=v.sizod_air_reserve_count,
            sizod_oxygen_count=v.sizod_oxygen_count,
            sizod_oxygen_reserve_count=v.sizod_oxygen_reserve_count,
            gasi_count=v.gasi_count,
            motopump_count=v.motopump_count,
            suit_l1_count=v.suit_l1_count,
            suit_task_count=v.suit_task_count,
            suit_tok_count=v.suit_tok_count,
            suit_hydro_count=v.suit_hydro_count,
            foam_liters=v.foam_liters,
            family_code=v.family_code or v.short_label.split("-")[0],
            kind=v.kind
            or (
                VehicleKind.SPECIAL.value
                if v.category in (VehicleCategory.MAIN, VehicleCategory.SPECIAL)
                else VehicleKind.OTHER.value
            ),
            is_aerial=bool(v.is_aerial),
        )
        if v.redeployment_direction == RedeploymentDirection.OUTGOING:
            outgoing.append(row)
        else:
            working.append(row)
    working.sort(key=_sort_key_fleet_row)
    outgoing.sort(key=_sort_key_fleet_row)
    return working, outgoing


def _vehicle_to_row(
    v: Vehicle, direction: str, peer_code: str, red: Redeployment | None
) -> FleetVehicleRow:
    vp_label = ""
    if v.vp_source_vehicle is not None:
        vp_v = v.vp_source_vehicle
        if vp_v.vehicle_type and vp_v.vehicle_type.has_dispatch_order and vp_v.dispatch_order:
            vp_label = f"{vp_v.short_label}-{vp_v.dispatch_order}"
        else:
            vp_label = vp_v.short_label
    eff_unit = (
        red.to_unit_id if (red and direction != RedeploymentDirection.NONE) else v.home_unit_id
    )
    return FleetVehicleRow(
        vehicle_id=v.id,
        home_unit_id=v.home_unit_id,
        effective_unit_id=eff_unit,
        redeployment_id=red.id if red else None,
        redeployment_direction=direction,
        redeployment_peer_code=peer_code,
        redeployment_start_date=red.start_duty_date if red else None,
        redeployment_end_date=red.end_duty_date if red else None,
        vehicle_type_id=v.vehicle_type_id,
        full_type_label=v.full_type_label,
        short_label=v.short_label,
        category=v.vehicle_type.category,
        show_in_excel_summary=v.vehicle_type.show_in_excel_summary,
        has_dispatch_order=v.vehicle_type.has_dispatch_order,
        type_sort_order=v.vehicle_type.sort_order,
        dispatch_order=v.dispatch_order,
        assigned_dispatch_order=red.assigned_dispatch_order if red else None,
        model=v.model,
        plate_number=v.plate_number,
        status=v.status,
        crew_leader=v.crew_leader,
        crew_count=v.crew_count,
        gdzs_count=v.gdzs_count,
        vp_source_vehicle_id=v.vp_source_vehicle_id,
        vp_source_short_label=vp_label,
        comment_reason=v.comment_reason,
        comment_date=v.comment_date,
        repair_expected_end_date=v.repair_expected_end_date,
        sizod_air_count=v.sizod_air_count,
        sizod_air_reserve_count=v.sizod_air_reserve_count,
        sizod_oxygen_count=v.sizod_oxygen_count,
        sizod_oxygen_reserve_count=v.sizod_oxygen_reserve_count,
        gasi_count=v.gasi_count,
        motopump_count=v.motopump_count,
        suit_l1_count=v.suit_l1_count,
        suit_task_count=v.suit_task_count,
        suit_tok_count=v.suit_tok_count,
        suit_hydro_count=v.suit_hydro_count,
        foam_liters=v.foam_liters,
        family_code=v.vehicle_type.family_code,
        kind=v.vehicle_type.kind,
        is_aerial=v.vehicle_type.is_aerial,
    )


def get_fleet_from_loaded_report(
    report: DailyReport | None,
) -> tuple[list[FleetVehicleRow], list[FleetVehicleRow]]:
    """Извлекает списки рабочего и отданного парка из уже загруженного снимка записки."""
    if not report or not report.is_submitted:
        return [], []
    return _rows_from_snapshot(report)


def get_unit_fleet(
    db: Session,
    unit_id: int,
    duty_date: dt.date,
    current_duty_date: dt.date | None = None,
    prefer_snapshot: bool = False,
) -> tuple[list[FleetVehicleRow], list[FleetVehicleRow]]:
    """Централизованная выборка рабочего парка и отданных машин для ПСЧ на указанные сутки."""
    cur_date = current_duty_date or get_current_duty_date()

    # Архивные даты (< cur_date) и выгрузки (prefer_snapshot=True) читают строго снимок
    if duty_date < cur_date or prefer_snapshot:
        report = (
            db.scalars(
                select(DailyReport)
                .options(joinedload(DailyReport.vehicles))
                .where(DailyReport.unit_id == unit_id, DailyReport.duty_date == duty_date)
            )
            .unique()
            .first()
        )
        return get_fleet_from_loaded_report(report)

    active_redeploys = db.scalars(
        select(Redeployment)
        .options(joinedload(Redeployment.from_unit), joinedload(Redeployment.to_unit))
        .where(Redeployment.status == RedeploymentStatus.ACTIVE)
    ).all()
    outgoing_by_veh = {
        r.vehicle_id: r
        for r in active_redeploys
        if r.from_unit_id == unit_id and r.start_duty_date <= duty_date
    }
    incoming_list = [
        r for r in active_redeploys if r.to_unit_id == unit_id and r.start_duty_date <= duty_date
    ]

    own_vehicles = db.scalars(
        select(Vehicle)
        .options(
            joinedload(Vehicle.vehicle_type),
            joinedload(Vehicle.vp_source_vehicle).joinedload(Vehicle.vehicle_type),
        )
        .where(Vehicle.home_unit_id == unit_id, Vehicle.is_active.is_(True))
    ).all()

    working: list[FleetVehicleRow] = []
    outgoing: list[FleetVehicleRow] = []
    for v in own_vehicles:
        red = outgoing_by_veh.get(v.id)
        if red is not None:
            outgoing.append(
                _vehicle_to_row(v, RedeploymentDirection.OUTGOING, red.to_unit.code, red)
            )
        else:
            working.append(_vehicle_to_row(v, RedeploymentDirection.NONE, "", None))

    if incoming_list:
        inc_ids = [r.vehicle_id for r in incoming_list]
        inc_vehicles = {
            v.id: v
            for v in db.scalars(
                select(Vehicle)
                .options(
                    joinedload(Vehicle.vehicle_type),
                    joinedload(Vehicle.vp_source_vehicle).joinedload(Vehicle.vehicle_type),
                )
                .where(Vehicle.id.in_(inc_ids), Vehicle.is_active.is_(True))
            ).all()
        }
        for red in incoming_list:
            inc_v = inc_vehicles.get(red.vehicle_id)
            if inc_v is not None:
                working.append(
                    _vehicle_to_row(inc_v, RedeploymentDirection.INCOMING, red.from_unit.code, red)
                )

    working_by_id = {r.vehicle_id: r for r in working}
    for r in working:
        if r.vp_source_vehicle_id and r.vp_source_vehicle_id in working_by_id:
            r.vp_source_short_label = working_by_id[r.vp_source_vehicle_id].display_code

    working.sort(key=_sort_key_fleet_row)
    outgoing.sort(key=_sort_key_fleet_row)
    return working, outgoing


def compute_psch_state_hashes(
    db: Session,
    report: DailyReport,
    working: list[FleetVehicleRow],
    outgoing: list[FleetVehicleRow],
) -> dict[str, Any]:
    """Считает отпечаток версии формы и каждой строки (включая историю переводов/возвратов)."""
    vids = sorted({r.vehicle_id for r in working + outgoing})
    red_seq: dict[int, tuple[int, int]] = {}
    if vids:
        seq_rows = db.execute(
            select(
                Redeployment.vehicle_id,
                func.max(Redeployment.id),
                func.count(Redeployment.id),
            )
            .where(Redeployment.vehicle_id.in_(vids))
            .group_by(Redeployment.vehicle_id)
        ).all()
        red_seq = {int(vid): (int(max_id or 0), int(cnt or 0)) for vid, max_id, cnt in seq_rows}

    officer = psch_responsible_officer(db, report)
    # Если часть уже зафиксировала своё значение responsible_officer (is not None),
    # включаем его в хэш для защиты от тихой перезаписи; если наследуется от ПСО (None),
    # фоновая правка ПСО не вызывает ложный конфликт 409.
    saved_officer = report.responsible_officer if report.responsible_officer is not None else None
    report_payload = [
        report.guard_number,
        report.report_number,
        report.report_time_label,
        report.approver_title,
        report.approver_fio,
        saved_officer,
        (report.guard_chief_fio or "").upper(),
        (report.dispatcher_fio or "").upper(),
        report.operational_car_until,
        report.staff_authorized,
        report.staff_listed,
        report.staff_present_regular,
        *(getattr(report, f) for f in REPORT_EXT_INT_FIELDS),
        bool(getattr(report, "use_combat_roles", False)),
        *(getattr(report, f, 0) for f in REPORT_COMBAT_ROLE_FIELDS),
        report.nk_status,
        bool(report.is_submitted),
        bool(report.use_extended_fields),
    ]
    report_hash = _sha256_short(report_payload)

    row_hashes: dict[int, str] = {}
    for r in working:
        row_payload = [
            r.vehicle_id,
            r.redeployment_id,
            r.redeployment_direction,
            r.redeployment_peer_code,
            r.effective_dispatch_order,
            r.status,
            r.crew_leader,
            r.crew_count,
            r.gdzs_count,
            r.vp_source_vehicle_id,
            r.comment_reason or "",
            r.comment_date.isoformat() if r.comment_date else "",
            r.repair_expected_end_date.isoformat() if r.repair_expected_end_date else "",
            *(getattr(r, f) for f in VEHICLE_EQUIP_FIELDS),
            list(red_seq.get(r.vehicle_id, (0, 0))),
        ]
        row_hashes[r.vehicle_id] = _sha256_short(row_payload)

    outgoing_sig = [
        [
            r.vehicle_id,
            r.redeployment_id,
            r.redeployment_peer_code,
            list(red_seq.get(r.vehicle_id, (0, 0))),
        ]
        for r in outgoing
    ]
    state_hash = _sha256_short(
        [
            report_hash,
            [[vid, row_hashes[vid]] for vid in sorted(row_hashes)],
            outgoing_sig,
            bool(report.needs_resubmit),
        ]
    )
    return {
        "state_hash": state_hash,
        "report_hash": report_hash,
        "responsible_officer": officer,
        "row_hashes": row_hashes,
        "fleet_ids": sorted(r.vehicle_id for r in working),
    }


def compute_pso_meta_hash(meta: PsoDailyMeta) -> str:
    """Считает отпечаток реквизитов ПСО для проверки конкурентного редактирования (HTTP 409)."""
    payload = [
        meta.responsible_officer or "",
        meta.od_pus or "",
        meta.pso_approver_title or "",
        meta.pso_approver_fio or "",
        meta.sign_psch_id,
    ]
    return _sha256_short(payload)
