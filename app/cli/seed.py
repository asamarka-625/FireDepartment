"""Загрузчик начальных демонстрационных данных и справочника федеральных частей ФПС."""

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import config
from app.core.database import startup_lock
from app.core.security import hash_password
from app.domain.duty import guard_number_for_date
from app.domain.enums import UnitType, UserRole
from app.models import (
    DailyReport,
    ExternalUnit,
    GarrisonSettings,
    PsoDailyMeta,
    Unit,
    User,
    Vehicle,
    VehicleType,
)
from app.services.duty import day_of_year, get_current_duty_date, get_now_msk
from app.services.reports.history import write_report_snapshot


def ensure_external_units_seeded(db: Session) -> None:
    """Добавляет стартовый справочник сторонних частей ФПС (ПСЧ-1..90) под advisory-блокировкой."""
    with startup_lock(db):
        if db.scalars(select(ExternalUnit.id).limit(1)).first() is not None:
            return
        for num in range(1, 91):
            db.add(
                ExternalUnit(
                    code=str(num),
                    name=f"ПСЧ-{num} ФПС",
                    district="",
                    sort_order=num,
                    is_active=True,
                )
            )
        db.commit()


def _d(s: str | None) -> dt.date | None:
    if not s:
        return None
    return dt.datetime.strptime(s, "%d.%m.%Y").date()


def seed_vehicle_types(db: Session) -> dict[str, VehicleType]:
    """Заполняет единый справочник типов техники (без слияния высот)."""
    from app.cli.seed_data import VEHICLE_TYPE_DEFS

    vt_map: dict[str, VehicleType] = {}
    for name, short_code, cat, in_xls, has_ord, _has_foam, is_aer, s_ord in VEHICLE_TYPE_DEFS:
        vt = VehicleType(
            name=name,
            short_code=short_code,
            category=cat,
            show_in_excel_summary=in_xls,
            has_dispatch_order=has_ord,
            family_code=short_code.split("-")[0],
            is_aerial=is_aer,
            sort_order=s_ord,
        )
        db.add(vt)
        vt_map[short_code] = vt
    db.flush()
    return vt_map


def seed_database(db: Session, force_duty_date: dt.date | None = None) -> None:
    """Заполняет пустую БД демонстрационным гарнизоном (7 ПСО, 12 ПСЧ, 99 машин)."""
    if db.scalars(select(Unit.id).limit(1)).first() is not None:
        return

    from app.cli.seed_data import (
        PSCH_DEFS,
        PSO_DEFS,
        PSO_HEAD_PSCH,
        PSO_META_DEFS,
        REPORTS_DATA,
        VEHICLES_DATA,
    )

    duty_date = force_duty_date or get_current_duty_date()
    now_naive = get_now_msk().replace(tzinfo=None)

    db.add(
        GarrisonSettings(
            title="Территориальный пожарно-спасательный гарнизон Санкт-Петербурга",
            approver_title="Начальник дежурной смены ЦУКС",
            approver_fio="Кузнецов П.А.",
        )
    )

    pso_map: dict[str, Unit] = {}
    for code, short_name, name, app_t, app_f, sort_order in PSO_DEFS:
        u = Unit(
            unit_type=UnitType.PSO,
            code=code,
            name=name,
            short_name=short_name,
            approver_title=app_t,
            approver_fio=app_f,
            sort_order=sort_order,
        )
        db.add(u)
        pso_map[code] = u
    db.flush()

    psch_map: dict[str, Unit] = {}
    for (
        pso_code,
        code,
        name,
        short_name,
        app_t,
        app_f,
        ch_t,
        ch_f,
        foam,
        sort_order,
    ) in PSCH_DEFS:
        u = Unit(
            parent_id=pso_map[pso_code].id,
            unit_type=UnitType.PSCH,
            code=code,
            name=name,
            short_name=short_name,
            pps_name=(
                f"{code} ПСЧ СПБ ГКУ «Пожарно-спасательный отряд ППС Санкт-Петербурга "
                f"по {pso_code[:-2]}ому району Санкт-Петербурга»"
            ),
            approver_title=app_t,
            approver_fio=app_f,
            chief_title=ch_t,
            chief_fio=ch_f,
            default_foam_stock_l=foam,
            sort_order=sort_order,
        )
        db.add(u)
        psch_map[code] = u
    db.flush()

    for pso_code, head_code in PSO_HEAD_PSCH.items():
        pso_map[pso_code].head_psch_id = psch_map[head_code].id

    vt_map = seed_vehicle_types(db)

    admin_pw = config.SEED_ADMIN_PASSWORD
    user_pw = config.SEED_USER_PASSWORD
    if not admin_pw or not user_pw:
        raise ValueError("Для демонстрационных данных задайте оба стартовых пароля")
    admin_hash = hash_password(admin_pw)
    user_hash = hash_password(user_pw)

    admin_user = User(
        username="admin",
        password_hash=admin_hash,
        full_name="ОМиП",
        role=UserRole.ADMIN,
        unit_id=None,
    )
    db.add(admin_user)
    db.add(
        User(
            username="pso_vyborg",
            password_hash=user_hash,
            full_name="Диспетчер Выборгского ПСО",
            role=UserRole.PSO_DISPATCHER,
            unit_id=pso_map["Выборгский"].id,
        )
    )
    db.add(
        User(
            username="pso_krasnoselsk",
            password_hash=user_hash,
            full_name="Диспетчер Красносельского ПСО",
            role=UserRole.PSO_DISPATCHER,
            unit_id=pso_map["Красносельский"].id,
        )
    )
    for code, u in psch_map.items():
        db.add(
            User(
                username=f"psch{code}",
                password_hash=user_hash,
                full_name=f"Диспетчер ПСЧ-{code}",
                role=UserRole.PSCH_DISPATCHER,
                unit_id=u.id,
            )
        )
    db.flush()

    ref_vehicles: dict[str, Vehicle] = {}
    pending_vp: list[tuple[Vehicle, str]] = []
    for item in VEHICLES_DATA:
        (
            p_code,
            vt_code,
            full_lbl,
            model,
            plate,
            order,
            status,
            leader,
            crew,
            gdzs,
            reason,
            cdate,
            air,
            air_res,
            ox,
            ox_res,
            gasi,
            moto,
            l1,
            task,
            tok,
            hydro,
            foam,
            vp_ref,
        ) = item
        vt = vt_map[vt_code]
        veh = Vehicle(
            home_unit_id=psch_map[p_code].id,
            vehicle_type_id=vt.id,
            full_type_label=full_lbl,
            short_label=vt.short_code,
            dispatch_order=order,
            model=model,
            plate_number=plate,
            status=status,
            crew_leader=leader,
            crew_count=crew,
            gdzs_count=gdzs,
            comment_reason=reason,
            comment_date=_d(cdate),
            sizod_air_count=air,
            sizod_air_reserve_count=air_res,
            sizod_oxygen_count=ox,
            sizod_oxygen_reserve_count=ox_res,
            gasi_count=gasi,
            motopump_count=moto,
            suit_l1_count=l1,
            suit_task_count=task,
            suit_tok_count=tok,
            suit_hydro_count=hydro,
            foam_liters=foam,
        )
        db.add(veh)
        if vp_ref:
            if vp_ref.startswith("vp:"):
                pending_vp.append((veh, vp_ref[3:]))
            else:
                ref_vehicles[vp_ref] = veh
    db.flush()

    for veh, ref_key in pending_vp:
        src = ref_vehicles.get(ref_key)
        if src:
            veh.vp_source_vehicle_id = src.id
    db.flush()

    for pso_code, resp, od, otg, sign_code in PSO_META_DEFS:
        db.add(
            PsoDailyMeta(
                pso_unit_id=pso_map[pso_code].id,
                duty_date=duty_date,
                responsible_officer=resp,
                od_pus=od,
                otg=otg,
                sign_psch_id=psch_map[sign_code].id,
            )
        )

    num = day_of_year(duty_date)
    for (
        p_code,
        chief,
        disp,
        auth,
        listed,
        reg,
        att_drv,
        nk_st,
        disp_c,
        ko_c,
        mg_c,
        drv_c,
        ff_c,
        vac,
        sick,
        trip,
        oth,
        foam_st,
        op_car,
    ) in REPORTS_DATA:
        unit_obj = psch_map[p_code]
        rep = DailyReport(
            unit_id=unit_obj.id,
            approver_title=unit_obj.approver_title,
            approver_fio=unit_obj.approver_fio,
            pso_unit_id=unit_obj.parent_id,
            duty_date=duty_date,
            is_submitted=True,
            submitted_at=now_naive,
            updated_at=now_naive,
            submitted_by=admin_user.id,
            needs_resubmit=False,
            use_extended_fields=True,
            report_number=num,
            report_time_label="09:00",
            guard_number=guard_number_for_date(duty_date),
            guard_chief_fio=chief,
            dispatcher_fio=disp,
            staff_authorized=auth,
            staff_listed=listed,
            staff_present_regular=reg,
            attached_drivers=att_drv,
            nk_status=nk_st,
            dispatchers_count=disp_c,
            ko_count=ko_c,
            master_gdzs_count=mg_c,
            drivers_count=drv_c,
            firefighters_count=ff_c,
            absent_vacation=vac,
            absent_sick=sick,
            absent_trip=trip,
            absent_other=oth,
            foam_stock_liters=foam_st,
            operational_car_until=op_car,
            unit_code=unit_obj.code,
            unit_full_name=unit_obj.name,
            unit_short_name=unit_obj.short_name,
            unit_pps_name=unit_obj.pps_name,
            chief_title=unit_obj.chief_title,
            chief_fio=unit_obj.chief_fio,
        )
        db.add(rep)
        db.flush()
        write_report_snapshot(db, rep, duty_date)

    db.commit()
    ensure_external_units_seeded(db)
