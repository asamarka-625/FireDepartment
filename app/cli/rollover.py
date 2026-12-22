"""Инициализация текущих дежурных суток по московскому времени."""

from app.core.database import SessionLocal
from app.services.duty import ensure_duty_day_initialized

if __name__ == "__main__":
    with SessionLocal() as db:
        print(ensure_duty_day_initialized(db))
