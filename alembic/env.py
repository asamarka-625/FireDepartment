"""Миграции Alembic используют то же подключение к PostgreSQL, что и приложение."""

from alembic import context

import app.models  # noqa: F401
from app.core.database import Base, engine

with engine.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()
