"""Чистые правила дежурных суток (09:00–08:59 МСК), 4-сменного графика и длительности ремонта."""

import datetime as dt
import os
from zoneinfo import ZoneInfo

MSK = ZoneInfo(os.environ.get("TZ", "Europe/Moscow"))

MONTHS_GENITIVE: dict[int, str] = {
    1: "января",
    2: "февраля",
    3: "марта",
    4: "апреля",
    5: "мая",
    6: "июня",
    7: "июля",
    8: "августа",
    9: "сентября",
    10: "октября",
    11: "ноября",
    12: "декабря",
}

# Опорная дата единого 4-сменного графика гарнизона: 14.12.2026 — 1-й караул.
GUARD_EPOCH_DATE = dt.date(2026, 12, 14)


def get_now_msk(now: dt.datetime | None = None) -> dt.datetime:
    """Возвращает текущее или переданное время в часовом поясе МСК."""
    if now is None:
        return dt.datetime.now(MSK)
    if now.tzinfo is None:
        return now.replace(tzinfo=MSK)
    return now.astimezone(MSK)


def get_duty_date_for_dt(dt_msk: dt.datetime) -> dt.date:
    """Определяет дату дежурных суток для момента времени (смена в 09:00 МСК)."""
    d = get_now_msk(dt_msk)
    if d.hour < 9:
        return (d - dt.timedelta(days=1)).date()
    return d.date()


def get_current_duty_date(now: dt.datetime | None = None) -> dt.date:
    """Возвращает дату текущих дежурных суток по МСК."""
    return get_duty_date_for_dt(get_now_msk(now))


def day_of_year(d: dt.date) -> int:
    """Возвращает порядковый номер дня в году (используется как номер записки по умолчанию)."""
    return d.timetuple().tm_yday


def guard_number_for_date(duty_date: dt.date) -> int:
    """Вычисляет номер караула (1–4) на указанные дежурные сутки."""
    return ((duty_date - GUARD_EPOCH_DATE).days % 4) + 1


def format_date_ru(d: dt.date | None) -> str:
    """Форматирует дату в виде ДД.ММ.ГГГГ."""
    if not d:
        return ""
    return d.strftime("%d.%m.%Y")


def format_date_genitive_ru(d: dt.date) -> str:
    """Форматирует дату в родительном падеже («18 декабря 2026»)."""
    return f"{d.day} {MONTHS_GENITIVE[d.month]} {d.year}"


def repair_days(
    start: dt.date | None,
    duty_date: dt.date,
    now: dt.datetime | None = None,
) -> int | None:
    """Вычисляет число суток в ремонте с учётом пограничного окна 00:00–08:59 МСК.

    Если поломка произошла после полуночи в рамках текущих дежурных суток
    (comment_date == duty_date + 1 день), длительность считается равной 1 суткам.
    """
    if start is None:
        return None
    max_start = min(get_now_msk(now).date(), duty_date + dt.timedelta(days=1))
    if start > max_start:
        return None
    if start > duty_date:
        return 1
    return (duty_date - start).days + 1
