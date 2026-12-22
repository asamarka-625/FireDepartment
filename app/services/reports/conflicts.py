"""Проверка конфликтов конкурентного редактирования формы ПСЧ (HTTP 409)."""

import re
from typing import Any

from sqlalchemy.orm import Session

from app.models import Vehicle
from app.schemas.report import FleetVehicleRow, FormConflictError


def check_psch_form_conflicts(
    db: Session,
    working_fleet: list[FleetVehicleRow],
    outgoing_fleet: list[FleetVehicleRow],
    cur_hashes: dict[str, Any],
    form_data: dict[str, Any],
) -> None:
    """Выбрасывает FormConflictError (409), если данные части изменились пока форма была открыта."""
    sent_state_hash = str(form_data.get("state_hash", "")).strip()
    sent_fleet_raw = str(form_data.get("fleet_vehicle_ids", "")).strip()
    if sent_fleet_raw:
        sent_vids = {int(x) for x in sent_fleet_raw.split(",") if x.strip().isdigit()}
    else:
        sent_vids = {
            int(m.group(1)) for k in form_data for m in [re.match(r"^v_(\d+)_status$", k)] if m
        }

    missing_vehicle_fields = [
        r.vehicle_id
        for r in working_fleet
        if (
            f"v_{r.vehicle_id}_status" not in form_data
            or f"v_{r.vehicle_id}_crew_count" not in form_data
        )
    ]
    cur_vid_set = set(cur_hashes["fleet_ids"])
    has_conflict = (
        (sent_state_hash != cur_hashes["state_hash"])
        or (bool(sent_fleet_raw) and sent_vids != cur_vid_set)
        or bool(missing_vehicle_fields)
    )
    if not has_conflict:
        return

    arrived_vids = cur_vid_set - sent_vids
    departed_vids = sent_vids - cur_vid_set
    changed_vids: set[int] = set()
    working_by_id = {r.vehicle_id: r for r in working_fleet}
    outgoing_by_id = {r.vehicle_id: r for r in outgoing_fleet}

    for vid in sorted(cur_vid_set & sent_vids):
        sent_rh = str(form_data.get(f"v_{vid}_orig_hash", "")).strip()
        if sent_rh and sent_rh != cur_hashes["row_hashes"][vid]:
            changed_vids.add(vid)

    sent_rep_h = str(form_data.get("report_orig_hash", "")).strip()
    report_changed = bool(sent_rep_h and sent_rep_h != cur_hashes["report_hash"])

    conflict_details: list[str] = []
    for vid in sorted(arrived_vids):
        r = working_by_id[vid]
        conflict_details.append(
            f"Прибыла машина {r.display_code} ({r.plate_number or r.model}) — проверьте статус и экипаж."
        )
    for vid in sorted(departed_vids):
        r_out = outgoing_by_id.get(vid)
        if r_out:
            conflict_details.append(
                f"Машина {r_out.display_code} ({r_out.plate_number or r_out.model}) передана в ПСЧ-{r_out.redeployment_peer_code}."
            )
        else:
            v_db = db.get(Vehicle, vid)
            label = (
                f"{v_db.short_label} ({v_db.plate_number or v_db.model})" if v_db else f"ID {vid}"
            )
            conflict_details.append(f"Машина {label} выбыла из парка части.")
    for vid in sorted(changed_vids):
        r = working_by_id[vid]
        u_st = form_data.get(f"v_{vid}_status", "—")
        u_cr = form_data.get(f"v_{vid}_crew_count", "0")
        u_gd = form_data.get(f"v_{vid}_gdzs_count", "0")
        conflict_details.append(
            f"Строка {r.display_code} ({r.plate_number or r.model}) уже изменилась в базе "
            f"(сейчас: «{r.status}», {r.crew_count}/{r.gdzs_count}; вы отправляли: «{u_st}», {u_cr}/{u_gd})."
        )
    if report_changed:
        conflict_details.append(
            "Другой пользователь изменил реквизиты записки или личный состав — показаны данные из базы."
        )
    if not conflict_details:
        conflict_details.append("Данные части обновились, пока форма была открыта.")

    raise FormConflictError(
        detail="Данные части изменились, пока форма была открыта. Проверьте изменения и нажмите «Обновить записку».",
        conflict_details=conflict_details,
        arrived_vids=arrived_vids,
        changed_vids=changed_vids,
        report_changed=report_changed,
        status_code=409,
    )
