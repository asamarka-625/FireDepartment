"""Интеграционный тест конкурентной подачи записки ПСЧ из двух независимых соединений PostgreSQL."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.cli.seed import seed_database
from app.core.database import Base
from app.models import DailyReportRevision, Unit, User
from app.schemas.report import FormConflictError
from app.services.duty import get_current_duty_date
from app.services.reports import submit_psch_report
from tests.conftest import (
    build_submit_payload,
    drop_isolated_schema,
    make_isolated_schema_engine,
)


def test_concurrent_submission_two_connections_preserves_one_revision():
    """Две параллельные подачи с одинаковым orig_hash: ровно один 200, один 409 и одна ревизия."""
    eng, schema = make_isolated_schema_engine()
    local_session = sessionmaker(
        bind=eng, autoflush=False, autocommit=False, expire_on_commit=False
    )
    try:
        Base.metadata.create_all(eng)
        day = get_current_duty_date()
        with local_session() as db:
            seed_database(db, force_duty_date=day)
            db.commit()
            part = db.scalar(select(Unit).where(Unit.code == "60"))
            assert part is not None
            ident = part.id
            uid = db.scalar(select(User.id).where(User.username == "admin"))
            assert uid is not None
            payload = build_submit_payload(db, ident, day, "")
            revisions_q = (
                select(func.count())
                .select_from(DailyReportRevision)
                .where(DailyReportRevision.unit_id == ident)
            )
            before = db.scalar(revisions_q) or 0

        barrier = Barrier(2)

        def send(label: str) -> int:
            with local_session() as db:
                user = db.get(User, uid)
                assert user is not None
                barrier.wait(timeout=10)
                try:
                    submit_psch_report(db, ident, day, {**payload, "guard_chief_fio": label}, user)
                except FormConflictError:
                    return 409
                return 200

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = sorted(pool.map(send, ("Первый диспетчер", "Второй диспетчер")))
        assert results == [200, 409]

        with local_session() as db:
            after = db.scalar(revisions_q) or 0
            assert after == before + 1
    finally:
        drop_isolated_schema(eng, schema)
