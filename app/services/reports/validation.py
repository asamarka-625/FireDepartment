"""Валидация строк парка и шапки строевой записки ПСЧ."""

import datetime as dt
from typing import Any

from app.domain.enums import (
    CLEAR_COMMENT_TARGET_STATUSES,
    FIRE_CATEGORIES,
    VEHICLE_STATUSES,
    RedeploymentDirection,
    VehicleStatus,
)
from app.domain.personnel import MAX_NK_COUNT
from app.domain.vehicles import crew_blocking_error, normalize_multiline_text
from app.models import DailyReport, Vehicle
from app.schemas.report import (
    REPORT_COMBAT_ROLE_LABELS,
    REPORT_EXT_INT_LABELS,
    SIZOD_EQUIP_FIELDS,
    VEHICLE_EQUIP_LABELS,
    FormValidationError,
)
from app.services.report_form import _parse_date_input, _parse_int


def _add_error(
    errors: list[str], error_vids: set[int], message: str, vid: int | None = None
) -> None:
    if message not in errors:
        errors.append(message)
    if vid is not None:
        error_vids.add(vid)


def validate_vehicle_rows(
    working_fleet: list[Any],
    outgoing_fleet: list[Any],
    vehicles_map: dict[int, Vehicle],
    form_data: dict[str, Any],
    new_ext: bool,
    today_msk: dt.date,
    errors: list[str],
    error_vids: set[int],
) -> list[dict[str, Any]]:
    """Проверяет все строки парка и подготавливает данные для транзакционной записи."""
    # Ключ уникальности хода выезда совпадает с индексом БД (vehicle_type_id, dispatch_order)
    seen_orders: dict[tuple[int, int], str] = {
        (
            r.vehicle_type_id,
            r.dispatch_order,
        ): f"{r.display_code} (передана в ПСЧ-{r.redeployment_peer_code})"
        for r in outgoing_fleet
        if r.has_dispatch_order and r.dispatch_order is not None
    }
    prepared: list[dict[str, Any]] = []

    for row in working_fleet:
        vid = row.vehicle_id
        v = vehicles_map.get(vid)
        if not v:
            continue
        prefix = f"v_{vid}_"

        new_status = str(form_data.get(prefix + "status", v.status)).strip()
        if new_status not in VEHICLE_STATUSES:
            _add_error(errors, error_vids, f"Недопустимый статус: {new_status}", vid)
            continue

        crew_count: int | None = None
        gdzs_count: int | None = None
        try:
            crew_count = _parse_int(
                form_data.get(prefix + "crew_count"),
                f"{row.display_code} Л/С",
                error_vid=vid,
            )
        except FormValidationError as exc:
            _add_error(errors, error_vids, exc.detail, vid)

        if row.category in FIRE_CATEGORIES:
            try:
                gdzs_count = _parse_int(
                    form_data.get(prefix + "gdzs_count"),
                    f"{row.display_code} ГДЗС",
                    error_vid=vid,
                )
            except FormValidationError as exc:
                _add_error(errors, error_vids, exc.detail, vid)
        else:
            gdzs_count = 0

        if crew_count is not None and gdzs_count is not None and gdzs_count > crew_count:
            _add_error(
                errors,
                error_vids,
                f"{row.display_code}: ГДЗС ({gdzs_count}) не может превышать Л/С ({crew_count})",
                vid,
            )

        leader = str(form_data.get(prefix + "crew_leader", row.crew_leader)).strip().upper() or "-"
        if len(leader) > 120:
            _add_error(
                errors,
                error_vids,
                f"{row.display_code}: поле «Старший на машине» не может превышать 120 символов",
                vid,
            )

        raw_vp = str(form_data.get(prefix + "vp_source_vehicle_id", "")).strip()
        vp_id = int(raw_vp) if raw_vp.isdigit() else None

        if crew_count is not None and gdzs_count is not None and gdzs_count <= crew_count:
            problem = crew_blocking_error(
                new_status,
                row.category,
                crew_count,
                gdzs_count,
                leader,
                has_vp_source=(vp_id is not None),
            )
            if problem:
                _add_error(errors, error_vids, f"{row.display_code}: {problem}", vid)

        if new_status == VehicleStatus.VP and vp_id is not None:
            if vp_id == v.id:
                _add_error(
                    errors,
                    error_vids,
                    f"{row.display_code}: нельзя выбрать саму машину донором ВП",
                    vid,
                )
            elif vp_id not in vehicles_map:
                _add_error(
                    errors,
                    error_vids,
                    f"{row.display_code}: выбрана несуществующая машина-донор ВП",
                    vid,
                )
            else:
                donor_status = str(form_data.get(f"v_{vp_id}_status", "")).strip()
                try:
                    donor_crew = _parse_int(
                        form_data.get(f"v_{vp_id}_crew_count"),
                        f"{row.display_code} экипаж источника ВП",
                        error_vid=vid,
                    )
                    if donor_status != VehicleStatus.INCLUDED or donor_crew <= 0:
                        _add_error(
                            errors,
                            error_vids,
                            f"{row.display_code}: источник водителя должен быть включён в расчёт с ненулевым экипажем.",
                            vid,
                        )
                except FormValidationError as exc:
                    _add_error(errors, error_vids, exc.detail, vid)

        order_val: int | None = None
        if row.has_dispatch_order:
            raw_order = str(form_data.get(prefix + "dispatch_order", "")).strip()
            if raw_order:
                try:
                    order_val = _parse_int(
                        raw_order,
                        f"{row.display_code} Ход",
                        minimum=1,
                        error_vid=vid,
                    )
                except FormValidationError as exc:
                    _add_error(errors, error_vids, exc.detail, vid)
        if order_val is not None:
            key = (v.vehicle_type_id, order_val)
            if key in seen_orders:
                _add_error(
                    errors,
                    error_vids,
                    f"Ход выезда {v.short_label}-{order_val} уже занят в части ({seen_orders[key]}).",
                    vid,
                )
            else:
                seen_orders[key] = f"{v.short_label}-{order_val}"

        raw_reason = str(form_data.get(prefix + "comment_reason", "")).strip()
        raw_date: dt.date | None = None
        date_valid = True
        try:
            raw_date = _parse_date_input(form_data.get(prefix + "comment_date"), error_vid=vid)
        except FormValidationError as exc:
            _add_error(errors, error_vids, exc.detail, vid)
            date_valid = False

        raw_expected_end: dt.date | None = None
        expected_end_valid = True
        try:
            raw_expected_end = _parse_date_input(
                form_data.get(prefix + "repair_expected_end_date"), error_vid=vid
            )
        except FormValidationError as exc:
            _add_error(errors, error_vids, exc.detail, vid)
            expected_end_valid = False

        if date_valid and raw_date and raw_date > today_msk:
            _add_error(
                errors,
                error_vids,
                f"{row.display_code}: дата не может быть в будущем.",
                vid,
            )

        if new_status == VehicleStatus.REPAIR:
            if date_valid and not raw_date:
                _add_error(
                    errors,
                    error_vids,
                    f"{row.display_code}: для статуса «Ремонт» укажите дату вывода в ремонт.",
                    vid,
                )
            if raw_reason in ("", "-", "—", "–"):
                _add_error(
                    errors,
                    error_vids,
                    f"{row.display_code}: для статуса «Ремонт» укажите причину.",
                    vid,
                )
            if (
                date_valid
                and expected_end_valid
                and raw_date
                and raw_expected_end
                and raw_expected_end < raw_date
            ):
                _add_error(
                    errors,
                    error_vids,
                    f"{row.display_code}: примерная дата окончания ремонта не может быть раньше даты постановки.",
                    vid,
                )

        old_status = v.status
        if (
            old_status
            in (
                VehicleStatus.REPAIR,
                VehicleStatus.TO_1,
                VehicleStatus.TO_2,
                VehicleStatus.OFF,
                VehicleStatus.VP,
            )
            and new_status in CLEAR_COMMENT_TARGET_STATUSES
        ):
            final_reason = None
            final_date = None
        else:
            final_reason = raw_reason or None
            final_date = raw_date
        final_expected_end = raw_expected_end if new_status == VehicleStatus.REPAIR else None

        equip_values: dict[str, int] = {}
        is_incoming = row.redeployment_direction == RedeploymentDirection.INCOMING
        if new_ext and row.category in FIRE_CATEGORIES:
            for eq_field, eq_label in VEHICLE_EQUIP_LABELS:
                try:
                    parsed_eq = _parse_int(
                        form_data.get(prefix + eq_field, getattr(v, eq_field)),
                        eq_label,
                        error_vid=vid,
                    )
                except FormValidationError as exc:
                    _add_error(errors, error_vids, exc.detail, vid)
                    continue
                if is_incoming and eq_field not in SIZOD_EQUIP_FIELDS:
                    if prefix + eq_field in form_data and parsed_eq != getattr(v, eq_field):
                        _add_error(
                            errors,
                            error_vids,
                            "Оснащение принятой машины (кроме СИЗОД) изменяет штатная часть.",
                            vid,
                        )
                    continue
                equip_values[eq_field] = parsed_eq

        if new_status == VehicleStatus.INCLUDED:
            final_crew = crew_count or 0
            final_gdzs = gdzs_count or 0
            final_leader = leader
        else:
            final_crew = 0
            final_gdzs = 0
            final_leader = "-"

        prepared.append(
            {
                "vid": vid,
                "vehicle": v,
                "is_incoming": is_incoming,
                "has_dispatch_order": row.has_dispatch_order,
                "order_val": order_val,
                "status": new_status,
                "crew_count": final_crew,
                "gdzs_count": final_gdzs,
                "crew_leader": final_leader,
                "vp_source_vehicle_id": vp_id if new_status == VehicleStatus.VP else None,
                "comment_reason": final_reason,
                "comment_date": final_date,
                "repair_expected_end_date": final_expected_end,
                "equip_values": equip_values,
            }
        )

    return prepared


def validate_header_fields(
    report: DailyReport,
    form_data: dict[str, Any],
    new_ext: bool,
    errors: list[str],
    error_vids: set[int],
) -> dict[str, Any]:
    """Проверяет шапку записки и поля личного состава."""
    guard_chief_fio = str(form_data.get("guard_chief_fio", "")).strip().upper()
    dispatcher_fio = str(form_data.get("dispatcher_fio", "")).strip().upper()
    if len(guard_chief_fio) > 150:
        _add_error(
            errors,
            error_vids,
            "Поле «Во главе караула» не может превышать 150 символов",
        )
    if len(dispatcher_fio) > 200:
        _add_error(
            errors,
            error_vids,
            "Поле «Диспетчер(ы)» не может превышать 200 символов",
        )

    parsed: dict[str, Any] = {
        "guard_chief_fio": guard_chief_fio,
        "dispatcher_fio": dispatcher_fio,
        "operational_car_until": str(form_data.get("operational_car_until", "")).strip()[:64],
    }
    for key, label, limit in (
        ("approver_title", "Должность утверждающего", 200),
        ("approver_fio", "ФИО утверждающего", 120),
    ):
        value = str(form_data.get(key, getattr(report, key)) or "").strip()
        if len(value) > limit:
            _add_error(
                errors,
                error_vids,
                f"Поле «{label}» не может превышать {limit} символов",
            )
        if any(ord(char) < 32 for char in value):
            _add_error(errors, error_vids, f"Заполните поле «{label}» одной строкой")
        parsed[key] = value

    resp_raw = form_data.get("responsible_officer", report.responsible_officer)
    resp_val = normalize_multiline_text(resp_raw)
    if len(resp_val) > 1000:
        _add_error(
            errors,
            error_vids,
            "Поле «Ответственный по отряду» не может превышать 1000 символов",
        )
    parsed["responsible_officer"] = resp_val

    for key, label in (
        ("staff_authorized", "По штату"),
        ("staff_listed", "По списку"),
        ("staff_present_regular", "Налицо"),
    ):
        try:
            parsed[key] = _parse_int(form_data.get(key), label)
        except FormValidationError as exc:
            _add_error(errors, error_vids, exc.detail)

    if new_ext:
        nk_status = str(form_data.get("nk_status", report.nk_status)).strip().upper()
        if len(nk_status) > 8:
            _add_error(errors, error_vids, "Поле НК не может превышать 8 символов")
        elif nk_status.isascii() and nk_status.isdigit() and int(nk_status) > MAX_NK_COUNT:
            _add_error(
                errors,
                error_vids,
                f"Поле НК: введите число от 0 до {MAX_NK_COUNT} или буквенный код (например, КОМ, УЧ).",
            )
        else:
            parsed["nk_status"] = nk_status or "0"

        try:
            parsed["report_number"] = _parse_int(
                form_data.get("report_number", report.report_number),
                "Номер записки",
                minimum=1,
            )
        except FormValidationError as exc:
            _add_error(errors, error_vids, exc.detail)

        ext_ints: dict[str, int] = {}
        for rep_field, rep_label in REPORT_EXT_INT_LABELS:
            val = (
                form_data.get(rep_field, getattr(report, rep_field))
                if rep_field == "foam_stock_liters"
                else form_data.get(rep_field)
            )
            try:
                ext_ints[rep_field] = _parse_int(val, rep_label)
            except FormValidationError as exc:
                _add_error(errors, error_vids, exc.detail)
        parsed["ext_ints"] = ext_ints

        if "use_combat_roles_present" in form_data or "use_combat_roles" in form_data:
            use_combat = str(form_data.get("use_combat_roles", "")).strip().lower() in (
                "1",
                "true",
                "on",
            )
        else:
            use_combat = bool(getattr(report, "use_combat_roles", False))
        parsed["use_combat_roles"] = use_combat
        combat_ints: dict[str, int] = {}
        if use_combat:
            for c_field, c_label in REPORT_COMBAT_ROLE_LABELS:
                try:
                    combat_ints[c_field] = _parse_int(form_data.get(c_field), c_label)
                except FormValidationError as exc:
                    _add_error(errors, error_vids, exc.detail)
        parsed["combat_ints"] = combat_ints

    return parsed
