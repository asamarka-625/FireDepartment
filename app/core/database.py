"""Подключение SQLAlchemy к PostgreSQL 16 и транзакционные advisory-блокировки."""

from collections.abc import Generator, Iterable
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core import config

ROLLOVER_LOCK_KEY = 19600900
UNIT_LOCK_NAMESPACE = 19600901
STARTUP_SEED_LOCK_KEY = 19600902


@contextmanager
def write_lock(db: Session, unit_ids: Iterable[int] = ()) -> Generator[None, None, None]:
    """Блокирует связанные подразделения по возрастанию ID; переход суток — эксклюзивно."""
    ids = sorted(set(unit_ids))
    if ids:
        db.execute(text("SELECT pg_advisory_xact_lock_shared(:k)"), {"k": ROLLOVER_LOCK_KEY})
        for unit_id in ids:
            db.execute(
                text("SELECT pg_advisory_xact_lock(:ns, :unit)"),
                {"ns": UNIT_LOCK_NAMESPACE, "unit": unit_id},
            )
    else:
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": ROLLOVER_LOCK_KEY})
    # Пока запрос ждал блокировку, другая транзакция могла изменить парк или записку.
    # Повторное чтение должно получить эти изменения. Сами блокировки живут до конца транзакции.
    db.expire_all()
    yield


@contextmanager
def startup_lock(db: Session) -> Generator[None, None, None]:
    """Сессионная advisory-блокировка для безопасной стартовой инициализации воркеров."""
    db.execute(text("SELECT pg_advisory_lock(:k)"), {"k": STARTUP_SEED_LOCK_KEY})
    try:
        yield
    except Exception:
        db.rollback()
        raise
    finally:
        db.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": STARTUP_SEED_LOCK_KEY})


class Base(DeclarativeBase):
    """Базовый класс ORM-моделей."""


def _build_engine():
    if not config.DATABASE_URL:
        raise RuntimeError("Переменная DATABASE_URL должна указывать на базу данных PostgreSQL.")
    return create_engine(
        config.DATABASE_URL,
        pool_size=10,
        max_overflow=10,
        pool_pre_ping=True,
        pool_recycle=1800,
    )


engine = _build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """Зависимость FastAPI, выдающая сессию БД на время обработки запроса."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
