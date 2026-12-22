"""Перенос FireDepartment в чистую базу новой версии. Адрес источника задаёт V1_DATABASE_URL."""

import argparse
import datetime as dt
import hashlib
import json
import os
import re
from dataclasses import replace
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, delete, select, text

from app.cli.seed import seed_vehicle_types
from app.core.database import SessionLocal, write_lock
from app.models import (
    DailyReport,
    DailyReportRevision,
    DailyReportVehicle,
    GarrisonSettings,
    Redeployment,
    Unit,
    User,
    Vehicle,
)
from app.models.org import LegacyMap
from app.schemas.report import FleetVehicleRow
from app.services.duty import MSK, build_empty_psch_report
from app.services.fleet import _vehicle_to_row
from app.services.reports.history import _build_snapshot_entity, record_report_revision

TABLES = (
    "departments",
    "sections",
    "users",
    "machineries",
    "maintenance",
    "relocations",
    "reports",
)
STATUS = dict(
    ON="Включено",
    RESERVE="Резерв",
    RESERVE_LSO="Резерв (ЛСО)",
    RESERVE_LSB="Резерв (ЛСБ)",
    REPAIR="Ремонт",
    TO1="ТО-1",
    TO2="ТО-2",
    VP="ВП",
    OFF="Выключена",
)


def status(value):
    for code, label in STATUS.items():
        if str(value).casefold() in (code.casefold(), label.casefold()):
            return label
    raise ValueError(f"Неизвестный статус: {value!r}")


def type_for(row, types):
    code = (row["short_title"] or "").strip().upper()
    if code == "АЛ" or not code:
        heights = re.findall(
            r"(?<![А-Я])АЛ[ -]?(30|32|34|50|52|55)(?!\d)",
            " ".join(str(row.get(key) or "").upper() for key in ("short_title", "title", "model")),
        )
        if len(set(heights)) == 1:
            code = "АЛ-" + heights[0]
    matches = [
        t
        for t in types.values()
        if t.short_code.upper() == code or t.name.casefold() == row["title"].casefold()
    ]
    if len(matches) != 1 or matches[0].kind != row["kind"]:
        raise ValueError(f"Требуется сверка типа машины № {row['id']}")
    return matches[0]


def local_time(value, source_zone):
    return value.replace(tzinfo=value.tzinfo or source_zone).astimezone(MSK).replace(tzinfo=None)


def digest(row):
    raw = json.dumps(row, default=str, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def load_source(url):
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            return {
                table: [
                    dict(row)
                    for row in conn.execute(text(f'SELECT * FROM "{table}" ORDER BY id')).mappings()
                ]
                for table in TABLES
            }
    finally:
        engine.dispose()


def transfer(rows, db, cutoff, zone, admins):
    known = {(r.source_table, r.source_id): r for r in db.scalars(select(LegacyMap))}
    fingerprints = {(table, r["id"]): digest(r) for table in TABLES for r in rows[table]}
    if known:
        if {key: obj.digest for key, obj in known.items()} != fingerprints:
            raise ValueError(
                "Источник изменился после переноса. Для новой репетиции нужна чистая база."
            )
        for row in rows["reports"]:
            rev = db.get(DailyReportRevision, known["reports", row["id"]].target_id)
            if not rev or rev.snapshot_json.get("source") != json.loads(
                json.dumps(row, default=str)
            ):
                raise ValueError(f"Не прошла сверка истории № {row['id']}")
        return
    if db.scalar(select(Unit.id).limit(1)) or db.scalar(select(User.id).limit(1)):
        raise ValueError("В целевой базе уже есть подразделения или пользователи")
    types = seed_vehicle_types(db)
    db.add(GarrisonSettings(approver_fio="", approver_title=""))
    linked = {}

    def add(table, row, obj):
        db.add(obj)
        db.flush()
        db.add(
            LegacyMap(
                source_table=table,
                source_id=row["id"],
                target_id=obj.id,
                digest=fingerprints[table, row["id"]],
            )
        )
        linked[table, row["id"]] = obj
        return obj

    for r in rows["departments"]:
        add(
            "departments",
            r,
            Unit(unit_type="PSO", name=r["title"], short_name=r["title"], code=r["title"]),
        )
    for r in rows["sections"]:
        match = re.search(r"(\d+[А-Яа-я]?)\s*$", r["title"])
        if not match:
            raise ValueError(f"Требуется сверка номера части № {r['id']}")
        add(
            "sections",
            r,
            Unit(
                unit_type="PSCH",
                name=r["title"],
                short_name=r["title"],
                code=match[1],
                parent_id=linked["departments", r["department_id"]].id,
            ),
        )
    for r in rows["users"]:
        dept_id = r.get("department_id")
        unit = linked.get(("departments", dept_id)) if dept_id is not None else None
        role = "PSO_DISPATCHER"
        if r.get("section_id"):
            section = linked["sections", r["section_id"]]
            if not unit or section.parent_id != unit.id:
                raise ValueError(f"Расходятся часть и отряд пользователя № {r['id']}")
            unit, role = section, "PSCH_DISPATCHER"
        if r["admin"]:
            if r["id"] not in admins:
                raise ValueError(f"Требуется подтверждение администратора № {r['id']}")
            role = "ADMIN"
        elif unit is None:
            raise ValueError(f"У пользователя № {r['id']} не указано подразделение")
        email = (r.get("email") or "").strip().lower()
        if not email:
            raise ValueError(f"У пользователя № {r['id']} не указан логин/email")
        add(
            "users",
            r,
            User(
                username=email,
                password_hash=r["password_hash"],
                full_name=(r.get("email") or email).strip(),
                role=role,
                unit_id=None if role == "ADMIN" or unit is None else unit.id,
            ),
        )
    for r in rows["machineries"]:
        typ = type_for(r, types)
        raw_dep = r.get("departure_order")
        dep_order = raw_dep if (isinstance(raw_dep, int) and raw_dep >= 1) else None
        add(
            "machineries",
            r,
            Vehicle(
                home_unit_id=linked["sections", r["section_id"]].id,
                vehicle_type=typ,
                full_type_label=r["title"],
                short_label=typ.short_code,
                model=r["model"] or "",
                plate_number=r["number"] or "",
                dispatch_order=dep_order,
                status=status(r["status"]),
                crew_count=r["current_personnel"],
                gdzs_count=r["gdzs"],
                crew_leader=r["supervisor"] or "-",
            ),
        )
    for r in rows["maintenance"]:
        veh = linked["machineries", r["machinery_id"]]
        if veh.status in ("Ремонт", "ТО-1", "ТО-2", "Выключена"):
            if veh.comment_date is None or (r.get("date") and r["date"] >= veh.comment_date):
                veh.comment_reason, veh.comment_date = r["note"], r["date"]
        add("maintenance", r, veh)
    for r in rows["relocations"]:
        start, end = r["date_from"], r["date_to"]
        if end and end < start or start > cutoff:
            raise ValueError(f"Проверьте даты передачи № {r['id']}")
        active = r.get("closed_by_id") is None and (
            start <= cutoff < (end or start + dt.timedelta(days=1))
        )
        veh = linked["machineries", r["machinery_id"]]
        author = linked.get(("users", r["created_by_id"]))
        closer = linked.get(("users", r["closed_by_id"]))
        add(
            "relocations",
            r,
            Redeployment(
                vehicle_id=veh.id,
                from_unit_id=linked["sections", r["from_section_id"]].id,
                to_unit_id=linked["sections", r["to_section_id"]].id,
                start_duty_date=start,
                end_duty_date=end - dt.timedelta(days=1) if end and end > start else end,
                status="ACTIVE" if active else "CLOSED",
                created_by=author.id if author else None,
                closed_by=closer.id if closer else None,
                created_at=local_time(r["created_at"], zone),
            ),
        )
        if active and r["received_status"]:
            veh.status = status(r["received_status"])
    for r in rows["reports"]:
        part = linked["sections", r["section_id"]]
        report = db.scalar(
            select(DailyReport).where(
                DailyReport.unit_id == part.id, DailyReport.duty_date == r["date"]
            )
        )
        if report is None:
            report = build_empty_psch_report(part, r["date"])
            db.add(report)
        stamp = local_time(r["created_at"], zone)
        report.unit_full_name = part.name
        report.is_submitted = True
        report.submitted_at = report.submitted_at or stamp
        report.updated_at = stamp
        report.guard_chief_fio = (r.get("leadership") or "").strip()[:150]
        report.staff_authorized, report.staff_listed, report.staff_present_regular = (
            int(r.get(k) or 0) for k in ("total_personnel", "personnel", "current_personnel")
        )
        report.operational_car_until = "Да" if r.get("operational_machinery") else ""
        db.flush()
        db.execute(
            delete(DailyReportVehicle).where(DailyReportVehicle.daily_report_id == report.id)
        )
        working: list[FleetVehicleRow] = []
        outgoing: list[FleetVehicleRow] = []
        for idx, item in enumerate(r["data"] or [], 1):
            veh = linked.get(("machineries", item.get("id")))
            if veh is None:
                raise ValueError(
                    f"В отчёте № {r['id']} указана отсутствующая машина № {item.get('id')}"
                )
            home = linked.get(("sections", item["section_id"])) if item.get("section_id") else None
            relocation = item.get("relocation") or {}
            raw_dir = str(relocation.get("direction") or "").strip().lower() or None
            if raw_dir not in ("in", "out", None):
                raise ValueError(f"Неизвестное направление передислокации в отчёте № {r['id']}")
            direction = {"in": "INCOMING", "out": "OUTGOING", None: "NONE"}[raw_dir]
            peer = (
                linked.get(("sections", relocation["partner_id"]))
                if relocation.get("partner_id") is not None
                else None
            )
            peer_code = peer.code if peer else ""
            if not peer_code and relocation.get("partner"):
                peer_code = re.sub(
                    r"^ПСЧ[-\s№]*",
                    "",
                    str(relocation["partner"]).strip(),
                    flags=re.IGNORECASE,
                )[:64]
            source = home or (peer if (direction == "INCOMING" and peer) else part)
            effective = peer if (direction == "OUTGOING" and peer) else part
            maint = item.get("maintenance") or {}
            raw_dep = item.get("departure_order")
            dep_order = raw_dep if (isinstance(raw_dep, int) and raw_dep >= 1) else None
            row = replace(
                _vehicle_to_row(veh, "NONE", "", None),
                home_unit_id=source.id,
                effective_unit_id=effective.id,
                redeployment_direction=direction,
                redeployment_peer_code=peer_code,
                redeployment_start_date=dt.date.fromisoformat(relocation["date_from"])
                if relocation.get("date_from")
                else None,
                full_type_label=(item.get("title") or veh.full_type_label)[:120],
                short_label=veh.short_label,
                model=(item.get("model") or "")[:120],
                plate_number=(item.get("number") or "")[:64],
                status=status(item["status"]),
                crew_leader=(item.get("supervisor") or "-")[:120],
                crew_count=int(item.get("current_personnel") or 0),
                gdzs_count=int(item.get("gdzs") or 0),
                dispatch_order=veh.dispatch_order if direction == "INCOMING" else dep_order,
                assigned_dispatch_order=dep_order if direction == "INCOMING" else None,
                comment_reason=maint.get("note"),
                comment_date=dt.date.fromisoformat(maint["date"]) if maint.get("date") else None,
            )
            db.add(_build_snapshot_entity(report.id, row, idx))
            (outgoing if direction == "OUTGOING" else working).append(row)
        rev = record_report_revision(db, report, working, outgoing, None, stamp, "V1_IMPORT")
        rev.source_v1_report_id = r["id"]
        rev.snapshot_json = {
            **rev.snapshot_json,
            "source": json.loads(json.dumps(r, default=str)),
        }
        add("reports", r, rev)
    db.flush()
    if len(linked) != len(fingerprints):
        raise ValueError("Не все исходные строки перенесены")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=dt.date.fromisoformat, required=True)
    parser.add_argument("--timezone", type=ZoneInfo, required=True)
    parser.add_argument("--admin-id", type=int, action="append", default=[])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    rows = load_source(os.environ["V1_DATABASE_URL"])
    with SessionLocal() as db, write_lock(db):
        transfer(rows, db, args.date, args.timezone, set(args.admin_id))
        if args.dry_run:
            db.rollback()
        else:
            db.commit()
    print("Сверены строки:", {key: len(value) for key, value in rows.items()})
