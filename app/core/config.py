"""Конфигурация приложения из переменных окружения."""

import os

SECRET_KEY = os.environ.get("SECRET_KEY", "").strip()
_FORBIDDEN_SECRET_KEYS = frozenset({"", "changeme", "secret", "dev", "default"})


def validate_secret_key() -> str:
    """Проверяет, что SECRET_KEY задан безопасным значением (вызывается при старте веб-сервера)."""
    key = (SECRET_KEY or os.environ.get("SECRET_KEY", "")).strip()
    if key in _FORBIDDEN_SECRET_KEYS:
        raise RuntimeError(
            "Переменная SECRET_KEY должна быть задана безопасным значением в окружении/.env"
        )
    return key


SECURE_COOKIES = os.environ.get("SECURE_COOKIES", "true").lower() in (
    "1",
    "true",
    "yes",
)
SEED_ON_EMPTY = os.environ.get("SEED_ON_EMPTY", "true").lower() in ("1", "true", "yes")
ENABLE_SCHEDULER = os.environ.get("ENABLE_SCHEDULER", "true").lower() in (
    "1",
    "true",
    "yes",
)
SEED_ADMIN_PASSWORD = os.environ.get("SEED_ADMIN_PASSWORD", "")
SEED_USER_PASSWORD = os.environ.get("SEED_USER_PASSWORD", "")

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
