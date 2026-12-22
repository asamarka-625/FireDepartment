"""Интеграционные тесты: подача ПСЧ, смена хода, конфликты 409 (ПСЧ и ПСО), переход суток 09:00."""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.exceptions import ValidationError
from app.models import DailyReport, DailyReportRevision, PsoDailyMeta, Unit, Vehicle
from app.services.duty import (
    _build_psch_draft,
    ensure_duty_day_initialized,
    get_current_duty_date,
)
from tests.conftest import build_submit_payload, extract_csrf, login


def test_psch_two_phase_dispatch_order_swap_and_type_uniqueness(
    client: TestClient, isolated_db: Session
):
    cur_date = get_current_duty_date()
    psch60 = isolated_db.scalars(select(Unit).where(Unit.code == "60")).one()
    ac_vehs = isolated_db.scalars(
        select(Vehicle)
        .where(
            Vehicle.home_unit_id == psch60.id,
            Vehicle.short_label == "АЦ",
            Vehicle.dispatch_order.is_not(None),
        )
        .order_by(Vehicle.dispatch_order)
    ).all()
    assert len(ac_vehs) >= 2
    v1, v2 = ac_vehs[0], ac_vehs[1]
    ord1, ord2 = v1.dispatch_order, v2.dispatch_order

    login(client, "psch60", "TestUser123")
    csrf = extract_csrf(client.get(f"/psch/{psch60.id}").text)
    payload = build_submit_payload(isolated_db, psch60.id, cur_date, csrf)

    # Дубликат хода выезда у одного типа техники отклоняется валидацией (400, не 500)
    dup_payload = dict(payload)
    dup_payload[f"v_{v2.id}_dispatch_order"] = str(ord1)
    r_dup = client.post(f"/psch/{psch60.id}/submit", data=dup_payload)
    assert r_dup.status_code == 400
    assert "уже занят" in r_dup.text

    # Двухфазная перестановка АЦ-1 <-> АЦ-2 проходит без конфликта уникальности
    swap_payload = dict(payload)
    swap_payload[f"v_{v1.id}_dispatch_order"] = str(ord2)
    swap_payload[f"v_{v2.id}_dispatch_order"] = str(ord1)
    r_swap = client.post(f"/psch/{psch60.id}/submit", data=swap_payload, follow_redirects=False)
    assert r_swap.status_code == 303
    isolated_db.expire_all()
    assert isolated_db.get(Vehicle, v1.id).dispatch_order == ord2
    assert isolated_db.get(Vehicle, v2.id).dispatch_order == ord1

    # Проверяем, что ревизия заморозила реквизиты части
    rev = isolated_db.scalars(
        select(DailyReportRevision)
        .where(DailyReportRevision.unit_id == psch60.id)
        .order_by(DailyReportRevision.id.desc())
    ).first()
    assert rev is not None
    assert rev.snapshot_json["report"]["unit_code"] == "60"
    assert rev.snapshot_json["report"]["unit_short_name"] == psch60.short_name


def test_nk_status_invalid_number_rejected(client: TestClient, isolated_db: Session):
    cur_date = get_current_duty_date()
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    login(client, "psch21", "TestUser123")
    csrf = extract_csrf(client.get(f"/psch/{psch21.id}").text)
    payload = build_submit_payload(isolated_db, psch21.id, cur_date, csrf)
    payload["nk_status"] = "99"
    resp = client.post(f"/psch/{psch21.id}/submit", data=payload)
    assert resp.status_code == 400
    assert "Поле НК" in resp.text


def test_responsible_officer_409_when_saved_and_no_409_when_inherited(
    client: TestClient, isolated_db: Session
):
    cur_date = get_current_duty_date()
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    pso_vyb = isolated_db.scalars(select(Unit).where(Unit.code == "Выборгский")).one()

    # 1. Пока report.responsible_officer is None — правка ПСО НЕ вызывает ложный 409 у ПСЧ
    rep = isolated_db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == psch21.id, DailyReport.duty_date == cur_date
        )
    ).one()
    rep.responsible_officer = None
    isolated_db.commit()

    login(client, "psch21", "TestUser123")
    csrf = extract_csrf(client.get(f"/psch/{psch21.id}").text)
    payload = build_submit_payload(isolated_db, psch21.id, cur_date, csrf)

    meta = isolated_db.scalars(
        select(PsoDailyMeta).where(
            PsoDailyMeta.pso_unit_id == pso_vyb.id,
            PsoDailyMeta.duty_date == cur_date,
        )
    ).one()
    meta.responsible_officer = "НОВЫЙ ОТВЕТСТВЕННЫЙ ПСО"
    isolated_db.commit()

    payload["responsible_officer"] = "ОТВЕТСТВЕННЫЙ ПСЧ-21"
    r_ok = client.post(f"/psch/{psch21.id}/submit", data=payload, follow_redirects=False)
    assert r_ok.status_code == 303

    # 2. После того как часть зафиксировала responsible_officer (is not None),
    # его изменение в БД должно вызывать конфликт 409
    csrf2 = extract_csrf(client.get(f"/psch/{psch21.id}").text)
    payload2 = build_submit_payload(isolated_db, psch21.id, cur_date, csrf2)

    isolated_db.expire_all()
    rep2 = isolated_db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == psch21.id, DailyReport.duty_date == cur_date
        )
    ).one()
    rep2.responsible_officer = "ИЗМЕНЕНО ДРУГИМ ДИСПЕТЧЕРОМ"
    isolated_db.commit()

    payload2["responsible_officer"] = "МОЯ ВЕРСИЯ"
    r_409 = client.post(f"/psch/{psch21.id}/submit", data=payload2)
    assert r_409.status_code == 409


def test_pso_meta_concurrent_edit_409(client: TestClient, isolated_db: Session):
    cur_date = get_current_duty_date()
    pso_vyb = isolated_db.scalars(select(Unit).where(Unit.code == "Выборгский")).one()

    login(client, "pso_vyborg", "TestUser123")
    html = client.get(f"/pso/{pso_vyb.id}").text
    csrf = extract_csrf(html)
    import re

    m_hash = re.search(r'name="meta_orig_hash"\s+value="([^"]+)"', html)
    assert m_hash
    orig_hash = m_hash.group(1)

    # Фоновое изменение реквизитов ПСО в базе
    meta = isolated_db.scalars(
        select(PsoDailyMeta).where(
            PsoDailyMeta.pso_unit_id == pso_vyb.id,
            PsoDailyMeta.duty_date == cur_date,
        )
    ).one()
    meta.od_pus = "ДРУГОЙ ОД ПУС"
    isolated_db.commit()

    r_409 = client.post(
        f"/pso/{pso_vyb.id}/meta",
        data={
            "csrf_token": csrf,
            "duty_date": cur_date.isoformat(),
            "meta_orig_hash": orig_hash,
            "responsible_officer": "ИВАНОВ И.И.",
            "od_pus": "МОЙ ОД ПУС",
            "sign_psch_id": str(pso_vyb.head_psch_id),
        },
    )
    assert r_409.status_code == 409
    assert "изменились в базе" in r_409.text

    # Пустой meta_orig_hash="" не должен обходить защиту 409
    r_empty_hash = client.post(
        f"/pso/{pso_vyb.id}/meta",
        data={
            "csrf_token": csrf,
            "duty_date": cur_date.isoformat(),
            "meta_orig_hash": "",
            "responsible_officer": "ИВАНОВ И.И.",
            "od_pus": "МОЙ ОД ПУС",
            "sign_psch_id": str(pso_vyb.head_psch_id),
        },
    )
    assert r_empty_hash.status_code == 409


def test_rollover_guard_future_date_and_unsubmitted_day_ignored(isolated_db: Session):
    cur_date = get_current_duty_date()
    future_date = cur_date + dt.timedelta(days=1)

    # Защита от случайного вызова с будущей датой
    with pytest.raises(ValidationError):
        ensure_duty_day_initialized(isolated_db, future_date)

    # Пустой неподанный день не затирает состав караула через 4 дня
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()
    rep_today = isolated_db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == psch21.id, DailyReport.duty_date == cur_date
        )
    ).one()
    orig_chief = rep_today.guard_chief_fio
    orig_listed = rep_today.staff_listed

    # Создаём неподанный пустой день спустя 4 дня того же караула
    d_plus4 = cur_date + dt.timedelta(days=4)
    isolated_db.add(
        DailyReport(
            unit_id=psch21.id,
            pso_unit_id=psch21.parent_id,
            duty_date=d_plus4,
            is_submitted=False,
            guard_number=rep_today.guard_number,
            guard_chief_fio="",
            staff_listed=0,
        )
    )
    isolated_db.commit()

    d_plus8 = cur_date + dt.timedelta(days=8)
    draft = _build_psch_draft(isolated_db, psch21, d_plus8)
    assert draft.guard_chief_fio == orig_chief
    assert draft.staff_listed == orig_listed


def test_rollover_carries_only_user_changed_fields(client: TestClient, isolated_db: Session):
    cur_date = get_current_duty_date()
    yesterday = cur_date - dt.timedelta(days=1)
    psch21 = isolated_db.scalars(select(Unit).where(Unit.code == "21")).one()

    # Создаём вчерашнюю поданную записку с другим НК
    y_rep = DailyReport(
        unit_id=psch21.id,
        pso_unit_id=psch21.parent_id,
        duty_date=yesterday,
        is_submitted=True,
        guard_number=4,
        guard_chief_fio="ВЧЕРАШНИЙ НК",
        dispatcher_fio="ВЧЕРАШНИЙ ДИСП",
        staff_authorized=32,
        staff_listed=30,
        staff_present_regular=20,
        use_extended_fields=True,
        unit_code=psch21.code,
        unit_full_name=psch21.name,
        unit_short_name=psch21.short_name,
        unit_pps_name=psch21.pps_name,
    )
    isolated_db.add(y_rep)
    isolated_db.commit()

    today_rep = isolated_db.scalars(
        select(DailyReport).where(
            DailyReport.unit_id == psch21.id, DailyReport.duty_date == cur_date
        )
    ).one()
    today_chief = today_rep.guard_chief_fio

    login(client, "psch21", "TestUser123")
    csrf = extract_csrf(client.get(f"/psch/{psch21.id}").text)
    # Отправляем форму за yesterday: пользователь изменил ТОЛЬКО operational_car_until,
    # а guard_chief_fio остался вчерашним ("ВЧЕРАШНИЙ НК") — заступивший караул не должен затереться!
    resp = client.post(
        f"/psch/{psch21.id}/submit",
        data={
            "csrf_token": csrf,
            "duty_date": yesterday.isoformat(),
            "guard_chief_fio": "ВЧЕРАШНИЙ НК",
            "dispatcher_fio": "ВЧЕРАШНИЙ ДИСП",
            "operational_car_until": "22:00",
            "staff_authorized": "32",
            "staff_listed": "30",
            "staff_present_regular": "20",
        },
    )
    assert resp.status_code == 409
    assert today_chief in resp.text
    assert 'value="22:00"' in resp.text
    assert "ВЧЕРАШНИЙ НК" not in resp.text
